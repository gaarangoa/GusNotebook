/* A notebook's cells, from output rendering to the markup of the cell itself.
 *
 * Also the env picker and the text-tab editor, which live here rather than in
 * their own files because both are per-tab state that render() reads. */

// ---------- A cell's type, from the ⌥ in its gutter ----------

let typeMenuCell = null;      // which cell the shared menu is open for

function closeTypeMenu() {
  const menu = document.getElementById('type-menu');
  const focused = menu.contains(document.activeElement);
  menu.classList.remove('on');
  if (focused) menu._opener?.focus();
  typeMenuCell = null;
}

function toggleTypeMenu(ev, id) {
  if (ev) ev.stopPropagation();
  const menu = document.getElementById('type-menu');
  if (typeMenuCell === id) { closeTypeMenu(); return; }
  // Anchored to the button, and pulled back inside the window: the gutter is at
  // the left edge, so only the bottom needs guarding against.
  const r = ev.currentTarget.getBoundingClientRect();
  menu._opener = ev.currentTarget;
  menu.style.top = Math.min(r.bottom + 4, window.innerHeight - 130) + 'px';
  menu.style.left = r.left + 'px';
  menu.classList.add('on');
  typeMenuCell = id;
  selectCell(id);       // acting on a cell parks you on it, as clicking it does
  menu.querySelector('[role="menuitem"]')?.focus();
}

function typeFromMenu(type) {
  const id = typeMenuCell;
  closeTypeMenu();
  if (!id) return;
  const c = getCell(id);
  if (!c || c.cell_type === type) return;    // no round-trip to change nothing
  changeType(id, type);
}

document.addEventListener('click', (e) => {
  if (!e.target.closest('#type-menu')) closeTypeMenu();
});

// ---------- Visual HTML / SVG editor ----------

const MARKUP_EDITOR_CHANNEL = 'gusnotebook-markup-editor';
function markupTarget(t) {
  // An opaque sandbox has no addressable target origin. Incoming messages
  // must match the frame, its null origin and the per-render nonce below.
  return t.portablePreview ? '*' : t.previewOrigin;
}

function currentMarkupFrame(t, frame) {
  if (!t.previewUrl) return false;
  return t.portablePreview ? frame.dataset.previewNonce === t.previewNonce :
    !frame.hasAttribute('srcdoc') && frame.src === t.previewUrl;
}

function syncMarkupAvailability(t) {
  const readOnly = !!t?.previewOnly;
  document.getElementById('text-save').disabled = readOnly;
  if (readOnly) document.getElementById('text-status').textContent = 'Preview only · restart server to edit';
}

function markupCommand(command, extra = {}) {
  const t = activeTab();
  if (!isMarkupTab(t) || !t.previewOrigin || !t.previewNonce) return;
  document.getElementById('html-preview-frame').contentWindow?.postMessage({
    channel: MARKUP_EDITOR_CHANNEL, nonce: t.previewNonce, command, ...extra,
  }, markupTarget(t));
}

function syncMarkupAppearance() {
  markupCommand('tools-appearance', {dark: AppAppearance.isDark(), fontSize: AppAppearance.get().fontSize});
}
document.addEventListener('appearance-change', syncMarkupAppearance);

async function uploadMarkupImages(t, files) {
  if (!Array.isArray(files) || !files.length || t.language === 'svg') throw new Error('No images to paste');
  const types = {'image/png':'png', 'image/jpeg':'jpg', 'image/webp':'webp', 'image/gif':'gif'};
  const form = new FormData();
  form.append('directory', t.path.slice(0, t.path.lastIndexOf('/')) || '/');
  for (const file of files) {
    if (!(file instanceof Blob) || !types[file.type]) throw new Error('Unsupported image type');
    const id = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2,'0')).join('');
    form.append('files', file, 'pasted-image-' + id + '.' + types[file.type]);
  }
  const response = await fetch(BASE + '/api/files/upload', {
    method:'POST', headers:{'X-Client-Id':CLIENT_ID,
      ...(currentSession ? {'X-Session-Id':currentSession} : {})}, body:form,
  });
  if (!response.ok) throw new Error(errText(await response.text()));
  const data = await response.json();
  return data.uploaded.map((file, index) => ({url:encodeURIComponent(file.name), name:files[index].name || 'Pasted image'}));
}
let markupFocusTimer = null;
let reportedMarkupPath = null;
let markupDiskPollBusy = false;

function isMarkupTab(t) {
  return !!t && t.kind === 'text' &&
    (t.language === 'html' || t.language === 'htm' || t.language === 'svg');
}

function markTextExternalConflict(t) {
  if (!t || t.kind !== 'text') return;
  if (!t.dirty) {
    reloadTextFromDisk(t, true).then(ok => {
      if (ok) flash(`${t.name} reloaded after an external change`);
    });
    return;
  }
  t.externalConflict = true;
  clearTimeout(markupFocusTimer);
  reportedMarkupPath = null;
  if (active === t.path) {
    setMarkupSelectionBadge(false);
    document.getElementById('text-status').textContent = 'changed on disk · reload';
  }
  flash(`${t.name} changed on disk — reload before editing or saving`);
}

function setMarkupSelectionBadge(selected) {
  const badge = document.getElementById('html-live');
  badge.textContent = selected
    ? 'selection ready for agent'
    : 'edit directly · select a region for the agent';
}

function publishMarkupFocus(t, selection, region) {
  clearTimeout(markupFocusTimer);
  reportedMarkupPath = selection ? t.path : null;
  setMarkupSelectionBadge(!!selection);
  markupFocusTimer = setTimeout(() => {
    api('/api/markup-focus', {method: 'POST',
      body: JSON.stringify({path: t.path, source: t.text || '',
                            disk_version: t.diskVersion,
                            selection: selection})}).then(result => {
      if (region) region.selectionId = result.selection_id;
    }).catch(err => {
      if (errCode(err) === 'external_change') markTextExternalConflict(t);
    });
  }, 80);
}

function clearMarkupFocus() {
  clearTimeout(markupFocusTimer);
  const path = reportedMarkupPath;
  reportedMarkupPath = null;
  setMarkupSelectionBadge(false);
  if (!path) return;
  api('/api/markup-focus', {method: 'POST',
    body: JSON.stringify({path: path, selection: null})}).catch(() => {});
}

async function renderMarkupEditor() {
  const t = activeTab();
  if (!isMarkupTab(t)) return;
  clearMarkupFocus();
  t.previewNonce = Array.from(crypto.getRandomValues(new Uint8Array(16)), n => n.toString(16).padStart(2, '0')).join('');
  const nonce = t.previewNonce;
  const frame = document.getElementById('html-preview-frame');
  // HTTPS proxies forward the app port only. An HTTP iframe is mixed content.
  const portable = phoneView.matches || location.protocol === 'https:' || !!t.portablePreview;
  try {
    const data = await api('/api/preview', {method: 'POST', body: JSON.stringify({
      path: t.path, source: t.text || '', nonce: nonce,
      parent_origin: window.location.origin, portable,
    })});
    if (active !== t.path || t.previewNonce !== nonce) return;
    t.previewOrigin = data.origin;
    t.previewVersion = data.preview_version;
    // Static files can update while an older server is still running. Allow
    // viewing self-contained pages immediately without risking a partial save.
    t.portablePreview = portable;
    t.previewOnly = portable && typeof data.document !== 'string';
    syncMarkupAvailability(t);
    t.previewUrl = t.portablePreview ? 'about:srcdoc' : data.url;
    frame.dataset.previewNonce = nonce;
    if (t.portablePreview) {
      frame.setAttribute('sandbox', 'allow-scripts');
      frame.removeAttribute('src');
      frame.srcdoc = t.previewOnly ? t.text : data.document;
    } else {
      frame.removeAttribute('srcdoc');
      frame.setAttribute('sandbox', 'allow-scripts allow-same-origin allow-forms allow-modals');
      frame.src = data.url;
    }
  } catch (err) {
    if (active === t.path) {
      document.getElementById('text-status').textContent = 'preview failed';
      flash('Preview failed: ' + errText(err));
    }
  }
}

function acceptMarkupEdit(t, text) {
  if (typeof text !== 'string' || text === t.text) return;
  if (reportedMarkupPath === t.path) clearMarkupFocus();
  t.text = text;
  t.editRevision = (t.editRevision || 0) + 1;
  if (active === t.path) {
    document.getElementById('text-editor').value = text;
    document.getElementById('text-status').textContent = 'unsaved';
  }
  if (!t.dirty) { t.dirty = true; renderTabs(); }
}

function markMarkupDirty(t) {
  t.editRevision = (t.editRevision || 0) + 1;
  if (active === t.path) document.getElementById('text-status').textContent = 'unsaved';
  if (!t.dirty) { t.dirty = true; renderTabs(); }
}

function requestMarkupViewState(t) {
  rememberMarkupCanvas(t);
  if (!isMarkupTab(t) || !t.previewNonce || !t.previewOrigin) return;
  const frame = document.getElementById('html-preview-frame');
  if (!frame || !frame.contentWindow || !currentMarkupFrame(t, frame)) return;
  try {
    frame.contentWindow.postMessage({
      channel: MARKUP_EDITOR_CHANNEL,
      nonce: t.previewNonce,
      command: 'report-view',
    }, markupTarget(t));
  } catch (err) {}
}

window.addEventListener('message', event => {
  const frame = document.getElementById('html-preview-frame');
  const data = event.data || {};
  const t = tabs.find(item => isMarkupTab(item) && item.previewNonce === data.nonce);
  if (!t || event.origin !== (t.portablePreview ? 'null' : t.previewOrigin) ||
      data.channel !== MARKUP_EDITOR_CHANNEL || data.nonce !== t.previewNonce) return;
  // A final coalesced snapshot can arrive while its iframe is being replaced
  // during a tab switch. Its unguessable nonce and private preview origin still
  // identify the old tab; the active iframe additionally gets a source check.
  if ((t.portablePreview || active === t.path) && event.source !== frame?.contentWindow) return;
  if (t.portablePreview && data.kind === 'chart-data' && typeof data.relative === 'string' && event.ports[0]) {
    // Return data only to the requesting document, even if the frame navigates.
    const port = event.ports[0];
    api('/api/preview-data', {method: 'POST', body: JSON.stringify({path: t.path, relative: data.relative})})
      .then(result => port.postMessage(result), () => port.postMessage({error: true}))
      .finally(() => port.close());
    return;
  }
  if (data.kind === 'view-state') {
    if (data.view && typeof data.view.y === 'number') t.markupView = data.view;
    return;
  }
  if (data.kind === 'ready') {
    syncMarkupAppearance();
    if (active === t.path) {
      window.SelectionComments?.watchMarkup();
      syncMarkupViewControls();
      if (phoneView.matches && !t.markupZoom) {
        t.markupFitMode = 'phone';
        t.markupFitRequest = ++markupFitSerial;
        markupCommand('measure-view', {request: t.markupFitRequest});
      }
    }
    if (active === t.path && t.markupView && frame) {
      event.source.postMessage({
        channel: MARKUP_EDITOR_CHANNEL, nonce: t.previewNonce,
        command: 'restore-view', view: t.markupView,
      }, markupTarget(t));
    }
    return;
  }
  if (data.kind === 'view-size') {
    if (active === t.path) acceptMarkupViewSize(t, data);
    return;
  }
  if (data.kind === 'tools-error') {
    flash('HTML editing controls could not load. Reload the document to try again.');
    return;
  }
  if (data.kind === 'tools-notice') {
    flash(String(data.message || ''));
    return;
  }
  if (data.kind === 'notebook-source') {
    (async () => {
      // HTML cannot authorize opening arbitrary host files. Resolve only a
      // known notebook, then verify the snapshot against its saved receipt.
      const known = await api('/api/tabs');
      if (!(known.all_tabs || known.tabs).some(tab => tab.kind === 'notebook' && tab.path === data.notebook)) {
        throw new Error('Open the linked notebook first to inspect this saved output.');
      }
      const history = await api(`/api/cells/${encodeURIComponent(data.cell)}/history?${new URLSearchParams({notebook:data.notebook})}`);
      if (!history.events.some(e => e.kind === 'copy' && e.snapshot_id === data.snapshot)) {
        throw new Error('This output has no matching receipt in the notebook.');
      }
      await openFile(data.notebook);
      selectCell(data.cell);
      document.querySelector(`.cell[data-id="${CSS.escape(data.cell)}"]`)?.scrollIntoView({block:'center'});
    })().catch(error => flash(errText(error)));
    return;
  }
  if (data.kind === 'upload-images') {
    const reply = {channel:MARKUP_EDITOR_CHANNEL, nonce:t.previewNonce,
      command:'images-uploaded', id:data.id};
    uploadMarkupImages(t, data.files).then(images => {
      event.source.postMessage({...reply, images}, markupTarget(t));
      if (fileState.path) browse(fileState.path);
    }).catch(error => {
      flash('Image paste failed: ' + errText(error));
      event.source.postMessage({...reply, error:errText(error)}, markupTarget(t));
    });
    return;
  }
  if (data.kind === 'dirty') {
    markMarkupDirty(t);
    return;
  }
  if (data.kind === 'comment-layout' || data.kind === 'comment-hide') {
    if (active === t.path) window.SelectionComments?.markup(t, data);
    return;
  }
  if (data.kind === 'selection') {
    // Selecting text alone mustn't replace authored source with serialized DOM.
    if (data.changed !== false && data.selection && typeof data.selection.document === 'string') {
      acceptMarkupEdit(t, data.selection.document);
    }
    if (active === t.path) {
      publishMarkupFocus(t, data.selection || null, data.region);
      window.SelectionComments?.markup(t, data);
    }
    return;
  }
  if (typeof data.text === 'string') acceptMarkupEdit(t, data.text);
  if (data.kind === 'save') {
    clearTimeout(t.markupSaveTimer);
    t.markupSaveTimer = null;
    t.markupSavePending = false;
    persistText(t, t.text || '');
  }
});

async function reloadTextFromDisk(target, force) {
  const t = target || activeTab();
  if (t?.kind === 'table') return reloadTableFile(t);
  if (!t || t.kind !== 'text' || t.reloadInFlight) return false;
  t.reloadInFlight = true;
  try {
    if (t.dirty && !force) {
      const discard = await askConfirm(
        `${t.name} has unsaved changes and also changed on disk.`,
        'Reloading keeps the external file and discards this browser buffer.',
        'Reload and discard');
      if (!discard) return false;
    }
    const data = await api('/api/open', {
      method: 'POST', body: JSON.stringify({path: t.path})});
    t.tableController?.abort();
    t.tableController = null;
    t.tableLoading = false;
    t.tableRequestKey = null;
    t.text = data.text || '';
    t.tablePreview = data.table_preview;
    t.tablePreviewText = t.text;
    t.tablePreviewDelimiter = 'auto';
    t.diskVersion = data.disk_version;
    t.previewOrigin = data.preview_origin || t.previewOrigin;
    t.previewVersion = data.preview_version;
    t.previewUrl = null;
    t.dirty = false;
    t.externalConflict = false;
    t.editRevision = (t.editRevision || 0) + 1;
    if (active === t.path) {
      document.getElementById('text-editor').value = t.text;
      showActive();
      document.getElementById('text-status').textContent = 'reloaded from disk';
    }
    renderTabs();
    return true;
  } catch (err) {
    if (active === t.path) document.getElementById('text-status').textContent = 'reload failed';
    flash('Reload failed: ' + errText(err));
    return false;
  } finally {
    t.reloadInFlight = false;
  }
}

/** Follow normal agent/file-tool saves that happen outside GusNotebook.
 * A clean canvas can safely repaint immediately. A dirty canvas keeps the
 * browser edit and advertises the conflict until the user explicitly reloads.
 */
async function pollMarkupDisk() {
  const t = activeTab();
  if (!(isMarkupTab(t) || isMarkdownTab(t) || isTableTab(t) || isJsonTab(t)) || !t.diskVersion || t.saveInFlight || t.reloadInFlight ||
      markupDiskPollBusy) return;
  markupDiskPollBusy = true;
  try {
    const query = new URLSearchParams({path: t.path});
    const data = await api('/api/text-version?' + query.toString());
    if (active !== t.path) return;
    // A restarted GusNotebook process gives each document a new random preview
    // port. Its generation starts at "1" again, so the generation alone cannot
    // distinguish that live server from the dead origin retained by this page.
    // Re-render the current browser buffer on the new origin; this is safe even
    // while dirty because no disk content is read or discarded here.
    if (isMarkupTab(t) && Object.prototype.hasOwnProperty.call(data, 'preview_origin') &&
        data.preview_origin !== t.previewOrigin) {
      await renderMarkupEditor();
      if (active === t.path) flash(`${t.name} preview reconnected`);
      return;
    }
    if (data.disk_version === t.diskVersion &&
        (!isMarkupTab(t) || data.preview_version === t.previewVersion)) return;
    if (t.dirty) {
      if (!t.externalConflict) markTextExternalConflict(t);
      return;
    }
    const reloaded = await reloadTextFromDisk(t, true);
    if (reloaded) flash(`${t.name} reloaded after an agent changed it`);
  } catch (err) {
    // Polling is best-effort. Open, save, and reload still report their errors.
  } finally {
    markupDiskPollBusy = false;
  }
}

setInterval(pollMarkupDisk, 800);

const pdfViewers = new Map();

function syncPdfViewers(t = activeTab()) {
  for (const [path, viewer] of pdfViewers) {
    if (!workspaceTabEntries(path).some(entry => entry.tab.kind === 'pdf')) {
      viewer.remove();
      pdfViewers.delete(path);
      continue;
    }
    const visible = t?.kind === 'pdf' && t.path === path;
    viewer.hidden = !visible;
    viewer.inert = !visible;
    if (visible) viewer.id = 'pdf-viewer';
    else viewer.removeAttribute('id');
  }
}

function showPdf(t, reload = false) {
  if (!t || t.kind !== 'pdf') return;
  const url = BASE + '/api/pdf?' + new URLSearchParams({path: t.path});
  document.getElementById('pdf-open').href = url;
  document.getElementById('pdf-download').href = BASE + '/api/files/download?' + new URLSearchParams({path: t.path});
  document.getElementById('pdf-unavailable').hidden = navigator.pdfViewerEnabled !== false;
  if (navigator.pdfViewerEnabled === false) return;
  let viewer = pdfViewers.get(t.path);
  if (!viewer) {
    // An iframe retains its native PDF document while hidden. An <object>
    // can unload its plugin on display:none, even when its data URL is unchanged.
    viewer = document.createElement('iframe');
    viewer.className = 'pdf-viewer';
    viewer.dataset.path = t.path;
    viewer.src = url;
    viewer.title = t.name;
    pdfViewers.set(t.path, viewer);
    document.getElementById('pdf-viewers').appendChild(viewer);
  } else if (reload) {
    viewer.src = url + '&v=' + Date.now();
  }
  syncPdfViewers(t);
}

/** Show whichever pane the active tab needs, and fill it. */
function showActive() {
  window.DocumentData?.sync();
  window.SelectionComments?.sync();
  window.ProjectWorkspace?.sync();
  const t = activeTab();
  const kind = t ? t.kind : 'none';
  const isNb = kind === 'notebook' || kind === 'none';
  document.getElementById('document-history-button').hidden = t?.format !== 'gspy';
  document.getElementById('gspy-run-all-button').hidden = t?.format !== 'gspy';
  document.getElementById('gspy-format-tools').hidden = t?.format !== 'gspy';
  document.getElementById('toolbar').classList.toggle('gspy-toolbar', t?.format === 'gspy');
  document.querySelector('.hint').textContent = t?.format === 'gspy'
    ? 'Write directly · + Python adds a step · click a result to inspect its source · ⌘/Ctrl S save'
    : '⇧⏎ run+next · ⌘/ comment · ⇧⌘M code⇄md · ⇧⌘↑↓ move cell · ⌘S save';

  document.getElementById('notebook-pane').style.display = isNb ? '' : 'none';
  document.getElementById('toolbar').style.display = kind === 'notebook' ? '' : 'none';
  const textPane = document.getElementById('textpane');
  textPane.classList.toggle('on', kind === 'text' || kind === 'table');
  textPane.classList.toggle('markup', isMarkupTab(t));
  syncMarkupViewControls();
  showMarkdownFile(t);
  showTableFile(t);
  showJsonFile(t);
  document.getElementById('text-save').hidden = kind === 'table';
  document.getElementById('imgpane').classList.toggle('on', kind === 'image');
  document.getElementById('pdfpane').hidden = kind !== 'pdf';
  syncPdfViewers(t);
  if (!isMarkupTab(t)) {
    clearMarkupFocus();
  }

  const nbReload = document.getElementById('nb-reload');
  if (nbReload) nbReload.style.display = kind === 'notebook' ? '' : 'none';

  if (kind === 'notebook') {
    render();
    document.getElementById('notebook-pane').scrollTop = t.scroll || 0;
    setKernelStatus(t.status || 'stopped');
    refreshVenvBtn();
  } else if (kind === 'text' || kind === 'table') {
    const ed = document.getElementById('text-editor');
    ed.value = t.text || '';
    const language = document.getElementById('text-lang');
    language.hidden = isMarkdownTab(t) || ['html', 'htm'].includes(t.language);
    language.textContent = t.language || 'text';
    document.getElementById('text-status').textContent = kind === 'table' ? 'read-only preview' : t.externalConflict
      ? 'changed on disk · reload' : (t.dirty ? 'unsaved' : 'saved');
    if (isMarkupTab(t)) {
      const frame = document.getElementById('html-preview-frame');
      if (!t.previewNonce || !currentMarkupFrame(t, frame)) renderMarkupEditor();
    }
    syncMarkupAvailability(t);
  } else if (kind === 'image') {
    document.getElementById('imgview').src = BASE + t.url;
  } else if (kind === 'pdf') {
    showPdf(t);
  } else {
    document.getElementById('notebook').innerHTML =
      '<div class="files-msg">No file open — pick one in the browser on the left.</div>';
  }
}

async function renameNotebook(t) {
  const requested = await askName('Rename notebook', t.name, t.path, 'Rename');
  if (requested === null) return;
  const oldPath = t.path;
  const oldName = t.name;
  let name = requested.trim();
  if (!name || name === oldName) return;
  const suffix = '.' + (t.format || 'ipynb');
  if (!name.toLowerCase().endsWith(suffix)) name += suffix;
  if (name === oldName) return;
  if (name.includes('/') || name.includes('\\')) {
    flash('Notebook name must not contain slashes');
    return;
  }
  try {
    await flushNotebook(t);
    const data = await api('/api/files/rename', {method: 'POST',
      body: JSON.stringify({path: oldPath, name})});
    const newPath = data.path;
    const oldView = notebookViewState.get(oldPath);
    if (oldView) {
      notebookViewState.delete(oldPath);
      notebookViewState.set(newPath, oldView);
      try {
        sessionStorage.removeItem('gusnotebook:view:' + oldPath);
        sessionStorage.setItem('gusnotebook:view:' + newPath, JSON.stringify({
          codeOpen: [...oldView.codeOpen],
          outsHidden: [...oldView.outsHidden],
          headingsCollapsed: [...oldView.headingsCollapsed],
        }));
      } catch (e) {}
    }
    t.path = newPath;
    t.name = name;
    if (active === oldPath) active = newPath;
    if (active === newPath) rememberActive(newPath);
    renderTabs();
    showActive();
    if (fileState.path) browse(fileState.path);
    loadSessions();
    flash(`Renamed notebook to ${name}`);
  } catch (err) {
    flash('Rename failed: ' + errText(err));
  }
}

/** Open any file in a tab (or focus the tab that already has it).
 *
 * `restore` reads a tab already recorded in the workspace without recording it
 * again. `cached` carries this window's view state and pending drafts; saved
 * document content comes from the server. */
async function openFile(path, options = {}) {
  if (tab(path)) { if (!options.quiet) switchTab(path); return tab(path); }
  let data;
  try {
    data = await api('/api/open', {method: 'POST',
      body: JSON.stringify({path, restore: !!options.restore})});
  } catch (err) {
    flash('Cannot open: ' + errText(err));
    return;
  }
  const p = data.path || path;
  if (tab(p)) {
    if (!options.quiet) switchTab(p);
    return tab(p);
  }                                         // server normalized to an open tab

  const cached = options.cached;
  let t = {path: p, name: p.split('/').pop(), kind: data.kind || 'text', dirty: false};
  if (t.kind === 'notebook') {
    if (cached) t = cached; // pending requests and timers retain this tab object
    const oldCells = new Map((cached && cached.cells || []).map(c => [c.id, c]));
    const running = data.running_cells || {};
    const freshCells = (data.cells || []).map(c => {
      const old = oldCells.get(c.id);
      const draft = cached && cached.cellDrafts && cached.cellDrafts.get(c.id);
      if (draft) c.source = draft.source;
      // A server snapshot taken in the middle of execution can lag the SSE
      // stream. Keep the live output this window already saw only if the server
      // still says that cell is running.
      return old && old._running && Object.prototype.hasOwnProperty.call(running, c.id)
        ? {...c, outputs: old.outputs, _running: true}
        : {...c, _running: Object.prototype.hasOwnProperty.call(running, c.id)};
    });
    Object.assign(t, {cells: freshCells, format: data.format || 'ipynb',
                      editorVersion: data.editor_version,
                      cellDrafts: cached && cached.cellDrafts,
                      dirty: !!(cached && cached.cellDrafts && cached.cellDrafts.size),
                      selected: cached && cached.selected,
                      editing: cached && cached.editing || new Set(),
                      codeOpen: cached && cached.codeOpen || new Set(),
                      outsHidden: cached && cached.outsHidden || new Set(),
                      headingsCollapsed: cached && cached.headingsCollapsed || new Set(),
                      scroll: cached && cached.scroll || 0,
                      python: data.kernel_python || data.python,
                      status: data.kernel_status || 'stopped'});
    restoreNotebookView(t);
  } else if (t.kind === 'table') {
    Object.assign(t, {language: data.language, tablePreview: data.table_preview,
                     tableOptions: cached && cached.tableOptions});
  } else if (t.kind === 'image' || t.kind === 'pdf') {
    t.url = data.url;
  } else {
    if (cached && (cached.dirty || cached.saveInFlight)) {
      // Keep an unsaved buffer and its optimistic disk revision. If disk changed
      // while away, polling/save will surface the conflict instead of replacing
      // the user's text.
      t = cached;
      Object.assign(t, {path: p, name: p.split('/').pop(), kind: data.kind || 'text',
                        language: data.language,
                        previewOrigin: data.preview_origin,
                        previewVersion: data.preview_version});
    } else {
      Object.assign(t, {text: data.text || '', language: data.language,
                        previewOrigin: data.preview_origin,
                        previewVersion: data.preview_version,
                        diskVersion: data.disk_version,
                        markupView: cached && cached.markupView,
                        markupZoom: cached && cached.markupZoom,
                        markupPan: cached && cached.markupPan,
                        markupCanvasSize: cached && cached.markupCanvasSize,
                        markupCanvasScroll: cached && cached.markupCanvasScroll,
                        markdownMode: cached && cached.markdownMode,
                        markdownScroll: cached && cached.markdownScroll,
                        jsonMode: cached && cached.jsonMode,
                        jsonView: cached && cached.jsonView,
                        jsonScroll: cached && cached.jsonScroll,
                        tableMode: cached && cached.tableMode,
                        tableOptions: cached && cached.tableOptions,
                        tablePreview: data.table_preview,
                        tablePreviewDelimiter: 'auto',
                        tablePreviewText: data.text || ''});
    }
  }

  if (!options.quiet) stashActive();
  tabs.push(t);
  if (options.quiet) return t;
  active = p;
  if (t.kind === 'notebook') {
    restoreNotebookView(t);
    cells = t.cells; selected = null; editing = t.editing;
    codeOpen = t.codeOpen; outsHidden = t.outsHidden;
    headingsCollapsed = t.headingsCollapsed || new Set();
  }
  renderTabs();
  showActive();
  if (fileState.path) browse(fileState.path);   // re-mark which rows are open
  loadSessions();          // the tab joined this session; update its count
  return t;
}

const activeTimers = new Map();

function rememberActive(path) {
  if (!currentSession) return;
  const sid = currentSession;
  clearTimeout(activeTimers.get(sid));
  activeTimers.set(sid, setTimeout(() => {
    activeTimers.delete(sid);
    api('/api/sessions/' + encodeURIComponent(sid), {method: 'POST',
      body: JSON.stringify({active: path || null})}).catch(() => {});
  }, 100));
}

function switchTab(path, remember = true) {
  if (path === active) return;
  const t = tab(path);
  if (!t) return;
  stashActive();
  active = path;
  if (t.kind === 'notebook') {
    restoreNotebookView(t);
    cells = t.cells || [];
    selected = t.selected || null;
    editing = t.editing || new Set();
    codeOpen = t.codeOpen || new Set();
    outsHidden = t.outsHidden || new Set();
    headingsCollapsed = t.headingsCollapsed || new Set();
  }
  closeVenvMenu();
  renderTabs();
  showActive();
  if (remember) rememberActive(path);
  if (t.kind === 'notebook') load();     // pick up anything changed while away
  if (fileState.path) browse(fileState.path);
}

async function closeTab(path, ev) {
  if (ev) ev.stopPropagation();
  const i = tabs.findIndex(t => t.path === path);
  if (i === -1) return;
  const t = tabs[i];
  // askConfirm, not window.confirm: a suppressed confirm() returns false, which
  // would make closing a dirty tab silently refuse with nothing on screen.
  if (t.dirty && !await askConfirm(`${t.name} has unsaved changes.`,
                                   'Closing it discards the edit.',
                                   'Close anyway')) return;

  if (path === active) stashActive();
  if (t.kind === 'notebook') {
    t.closing = true;
    if (t.gspyEditor) {
      clearTimeout(t.gspyEditor.timer);
      if (t.gspyEditor.saving) await t.gspyEditor.saving.catch(() => {});
      t.gspyEditor.quill.disable();
    }
    await Promise.allSettled([...notebookDrafts(t).values()].map(d => d.promise).filter(Boolean));
    discardNotebookDrafts(t);
  }
  tabs.splice(i, 1);
  syncPdfViewers();
  try {
    await api('/api/close', {method: 'POST', body: JSON.stringify({path})});
  } catch (err) { /* the tab is gone either way */ }

  if (path === active) {
    const next = tabs[Math.min(i, tabs.length - 1)];
    active = next ? next.path : null;
    if (next && next.kind === 'notebook') {
      restoreNotebookView(next);
      cells = next.cells || [];
      selected = next.selected || null;
      editing = next.editing || new Set();
      codeOpen = next.codeOpen || new Set();
      outsHidden = next.outsHidden || new Set();
      headingsCollapsed = next.headingsCollapsed || new Set();
    } else {
      cells = []; selected = null; editing = new Set();
      codeOpen = new Set(); outsHidden = new Set(); headingsCollapsed = new Set();
    }
    showActive();
    rememberActive(active);
    if (next && next.kind === 'notebook') load();
  }
  renderTabs();
  if (fileState.path) browse(fileState.path);
  loadSessions();
}

// ---------- Text tabs ----------
function markTextDirty() {
  const t = activeTab();
  if (!t || t.kind !== 'text') return;
  t.text = document.getElementById('text-editor').value;
  t.editRevision = (t.editRevision || 0) + 1;
  document.getElementById('text-status').textContent = 'unsaved';
  if (!t.dirty) { t.dirty = true; renderTabs(); }
}

async function persistText(t, text) {
  if (!t || t.kind !== 'text') return;
  if (t.saveInFlight) {
    // Double-clicking Save used to race two writes carrying the same disk
    // revision: the first succeeded and the second looked like an external
    // edit. Keep only the newest requested buffer and write it after this one
    // if the document is still dirty.
    t.queuedSaveText = text;
    return;
  }
  const revision = t.editRevision || 0;
  const st = document.getElementById('text-status');
  if (active === t.path) st.textContent = 'saving…';
  t.saveInFlight = true;
  const controller = new AbortController();
  const requestTimer = setTimeout(() => controller.abort(), 30000);
  try {
    const saved = await api('/api/text', {method: 'POST',
      body: JSON.stringify({path: t.path, text, disk_version: t.diskVersion}),
      signal: controller.signal});
    t.diskVersion = saved.disk_version;
    if ((t.editRevision || 0) === revision) {
      t.text = text;
      t.dirty = false;
      t.externalConflict = false;
      if (active === t.path) st.textContent = 'saved';
      if (isMarkupTab(t)) {
        document.getElementById('html-preview-frame').contentWindow.postMessage(
          {channel: MARKUP_EDITOR_CHANNEL, nonce: t.previewNonce, command: 'saved'},
          markupTarget(t) || '*');
      }
    } else if (active === t.path) {
      st.textContent = 'unsaved';
    }
    renderTabs();
  } catch (err) {
    if (errCode(err) === 'external_change') {
      markTextExternalConflict(t);
      await reloadTextFromDisk(t, false);
      return;
    }
    if (active === t.path) st.textContent = 'save failed';
    flash('Save failed: ' + errText(err));
  } finally {
    clearTimeout(requestTimer);
    t.saveInFlight = false;
    const queued = t.queuedSaveText;
    delete t.queuedSaveText;
    if (typeof queued === 'string' && t.dirty && !t.externalConflict) {
      persistText(t, typeof t.text === 'string' ? t.text : queued);
    }
  }
}

function saveText() {
  const t = activeTab();
  if (!t || t.kind !== 'text' || t.previewOnly) return;
  if (!isMarkupTab(t)) {
    return persistText(t, document.getElementById('text-editor').value);
  }

  document.getElementById('text-status').textContent = 'saving…';
  if (t.markupSavePending) return;
  t.markupSavePending = true;
  const frame = document.getElementById('html-preview-frame');
  // A malformed document can prevent the bridge from starting. Saving the last
  // markup received is still better than leaving the toolbar stuck on saving.
  clearTimeout(t.markupSaveTimer);
  t.markupSaveTimer = setTimeout(() => {
    t.markupSaveTimer = null;
    t.markupSavePending = false;
    persistText(t, t.text || '');
  }, 3000);
  if (!frame || !frame.contentWindow) return;
  try {
    frame.contentWindow.postMessage(
      {channel: MARKUP_EDITOR_CHANNEL, nonce: t.previewNonce, command: 'save'},
      markupTarget(t) || '*');
  } catch (err) {
    clearTimeout(t.markupSaveTimer);
    t.markupSaveTimer = null;
    t.markupSavePending = false;
    if (active === t.path) document.getElementById('text-status').textContent = 'save failed';
    flash('Save failed: ' + errText(err));
  }
}

function onTextKey(e) {
  if (e.key === 's' && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    saveText();
    return false;
  }
  if (e.key === 'Tab') {
    e.preventDefault();
    const el = e.target, s = el.selectionStart, en = el.selectionEnd;
    el.value = el.value.slice(0, s) + '    ' + el.value.slice(en);
    el.selectionStart = el.selectionEnd = s + 4;
    markTextDirty();
    return false;
  }
  return true;
}

// ---------- Environment picker (per notebook) ----------
/** ".venv" out of "/proj/.venv/bin/python" — what the button shows. */
function venvLabel(python) {
  if (!python) return 'env…';
  const saved = window.EnvironmentCatalog?.label(python);
  if (saved) return saved;
  const parts = String(python).split('/');
  return parts.length >= 3 ? parts[parts.length - 3] : parts.pop();
}

function refreshVenvBtn() {
  const t = activeTab();
  const py = t && t.python;
  window.EnvironmentCatalog?.markActive(py);
  document.getElementById('venv-name').textContent = py ? venvLabel(py) : 'env…';
  document.getElementById('venv-btn').title = py
    ? `${py}\nClick to switch this notebook's environment`
    : 'Pick a Python environment for this notebook';
}

function closeVenvMenu() {
  const menu = document.getElementById('venv-menu');
  if (menu.contains(document.activeElement)) document.getElementById('venv-btn').focus();
  menu.classList.remove('on');
  document.getElementById('venv-btn').setAttribute('aria-expanded', 'false');
}

async function toggleVenvMenu(ev) {
  if (ev) ev.stopPropagation();
  const menu = document.getElementById('venv-menu');
  if (menu.classList.contains('on')) { closeVenvMenu(); return; }
  if (!active || !isNotebookTab()) return;

  // Anchor under the badge's right edge. The menu is position: fixed, so it
  // isn't clipped by the toolbar's horizontal scroll.
  const r = document.getElementById('venv-btn').getBoundingClientRect();
  menu.style.top = (r.bottom + 5) + 'px';
  menu.style.right = (window.innerWidth - r.right) + 'px';
  menu.classList.add('on');
  document.getElementById('venv-btn').setAttribute('aria-expanded', 'true');
  menu.innerHTML = '<div class="venv-note">looking for environments…</div>';
  try {
    renderVenvMenu(await api('/api/venvs' + nbq()));
    if (menu.classList.contains('on')) menu.querySelector('[role="button"]')?.focus();
  } catch (err) {
    menu.innerHTML = `<div class="venv-note">${escapeHtml(errText(err))}</div>`;
  }
}

function renderVenvMenu(data) {
  const rows = (data.venvs || []).map(v => {
    const cls = ['venv-item'];
    if (v.python === data.current) cls.push('current');
    if (!v.ipykernel) cls.push('off');
    const note = v.ipykernel ? (v.origin || '') : 'no ipykernel';
    return `<div role="button" tabindex="0" class="${cls.join(' ')}" onclick="setVenv(this.title)"
                 title="${escapeAttr(v.python)}">
      <span class="vl">${escapeHtml(v.label)}</span>
      <span class="vv">${escapeHtml(v.version || '?')}</span>
      <span class="vo">${escapeHtml(note)}</span>
      <button class="venv-packages" onclick="event.stopPropagation(); openEnvironments('packages', this.closest('.venv-item').title)"
              title="Show installed packages">Packages</button>
    </div>`;
  }).join('');

  const folder = data.location ? `<div role="button" tabindex="0" class="venv-item venv-folder"
      title="${escapeAttr(data.location)}" onclick="browseVenv(this.title)">
      ${icon('folderOpen')}<span class="vl">${data.configured ? 'Environments folder' : 'Session folder'}</span>
      <span class="vo"><bdi dir="ltr">${escapeHtml(data.location)}</bdi></span>
    </div>` : '';
  document.getElementById('venv-menu').innerHTML = folder + rows +
    '<div class="venv-sep"></div>' +
    `<div role="button" tabindex="0" class="venv-item" onclick="openEnvironments()"><span class="vl">Create environment…</span></div>` +
    `<div role="button" tabindex="0" class="venv-item" onclick="browseVenv()">
       <span class="vl">Browse…</span>
       <span class="vo">type a venv or python path</span>
     </div>` +
    '<div class="venv-note">picking one restarts this notebook\'s kernel</div>' +
    // The kernel menu is also where the less-used run/clear actions live, now
    // that the toolbar is down to the essentials.
    '<div class="venv-sep"></div>' +
    `<div role="button" tabindex="0" class="venv-item" onclick="closeVenvMenu(); runAll()">
       <span class="vl">Run all cells</span>
     </div>
     <div role="button" tabindex="0" class="venv-item" onclick="closeVenvMenu(); clearOutputs()">
       <span class="vl">Clear all outputs</span>
     </div>`;
}

// ---------- Shared directory and interpreter picker ----------
let dirPickResolve = null;
let dirPickSelected = null;
let dirPickMode = 'environment';
let dirPickGeneration = 0;

async function browseVenv(folder) {
  closeVenvMenu();
  const start = (activeTab() || {}).python
    ? require_path_parent((activeTab() || {}).python)
    : null;
  // Fall back to the active notebook's directory, then the browsed directory —
  // both are already accessible so we avoid triggering macOS TCC on a parent.
  const fallback = active ? active.split('/').slice(0, -1).join('/') : fileState.path;
  const chosen = await openDirPicker(folder || start || fallback);
  if (chosen) setVenv(chosen);
}

function require_path_parent(p) {
  // Given a python binary path, return the grandparent (the venv root's parent)
  // as a sensible starting point for browsing.
  try { return p.split('/').slice(0, -3).join('/') || null; } catch (_) { return null; }
}

function openDirPicker(startPath, options = {}) {
  dirPickMode = options.mode || 'environment';
  const create = document.getElementById('dirpick-new');
  create.hidden = !options.createFolder;
  create.onclick = options.createFolder ? () => dirPickNewFolder(options.createFolder) : null;
  document.getElementById('dirpick-back').classList.add('on');
  document.getElementById('dirpick-title').textContent = options.title || 'Select environment';
  const manual = document.getElementById('dirpick-manual');
  manual.value = '';
  manual.placeholder = dirPickMode === 'directory' ? 'paste a folder path' : 'paste an environment root, bin folder, or Python path';
  dirPickSelected = null;
  document.getElementById('dirpick-ok').disabled = true;
  document.getElementById('dirpick-sel').textContent = '';
  dirPickNav(startPath || (fileState.home || '/'));
  return new Promise(resolve => { dirPickResolve = resolve; });
}

async function dirPickNewFolder(createFolder) {
  const directory = dirPickSelected;
  if (!directory) return;
  const generation = dirPickGeneration;
  const button = document.getElementById('dirpick-new');
  const error = document.getElementById('dirpick-error');
  error.hidden = true;
  const name = await askName('New folder', '', 'In ' + directory);
  if (generation !== dirPickGeneration) return;
  if (!name?.trim()) return button.focus();
  button.disabled = document.getElementById('dirpick-ok').disabled = true;
  try {
    const result = await createFolder(directory, name.trim());
    if (generation !== dirPickGeneration) return;
    await dirPickNav(result.path);
  } catch (err) {
    if (generation !== dirPickGeneration) return;
    error.textContent = errText(err);
    error.hidden = false;
    button.disabled = document.getElementById('dirpick-ok').disabled = false;
    button.focus();
  }
}

async function dirPickNav(path) {
  const generation = ++dirPickGeneration;
  dirPickSelected = null;
  document.getElementById('dirpick-new').disabled = true;
  document.getElementById('dirpick-error').hidden = true;
  document.getElementById('dirpick-ok').disabled = true;
  document.getElementById('dirpick-sel').textContent = '';
  document.getElementById('dirpick-manual').value = '';
  document.getElementById('dirpick-list').innerHTML =
    '<div class="files-msg">Loading…</div>';
  let data;
  try {
    data = await api('/api/dirlist?' + new URLSearchParams({path, include_hidden: dirPickMode === 'directory' ? '1' : '0'}));
  } catch (err) {
    if (generation !== dirPickGeneration) return;
    document.getElementById('dirpick-list').innerHTML =
      `<div class="files-msg err">${escapeHtml(String(err))}</div>`;
    return;
  }
  if (generation !== dirPickGeneration) return;

  // Crumbs
  const parts = data.path.split('/').filter(Boolean);
  const full = parts.map((p, i) => '/' + parts.slice(0, i + 1).join('/'));
  let crumbs = `<span role="button" tabindex="0" class="crumb" onclick="dirPickNav('/')">/</span>`;
  parts.forEach((p, i) => {
    crumbs += `<span class="crumb-sep">/</span>
      <span role="button" tabindex="0" class="crumb" data-path="${escapeAttr(full[i])}" onclick="dirPickNav(this.dataset.path)">${escapeHtml(p)}</span>`;
  });
  document.getElementById('dirpick-crumbs').innerHTML = crumbs;

  // The server inspects pyvenv.cfg/conda-meta and supplies the interpreter.
  // Names are presentation only: MusicAI is as valid as .venv.
  const dirs = data.entries || [];
  if (dirPickMode === 'directory') dirPickSelect(data.path, data.path);

  let html = '';
  if (data.parent) {
    html += `<div role="button" tabindex="0" class="dpick-row" data-path="${escapeAttr(data.parent)}" onclick="dirPickNav(this.dataset.path)">
      <span class="dp-ic">${icon('up')}</span><span class="dp-nm">..</span></div>`;
  }
  if (!dirs.length && !data.parent) {
    html += '<div class="files-msg">No subdirectories</div>';
  }
  dirs.forEach(e => {
    const isVenv = !!e.is_venv;
    const python = e.python;
    html += `<div role="button" tabindex="0" class="dpick-row${isVenv ? ' dp-venv' : ''}" data-path="${escapeAttr(e.path)}" data-python="${escapeAttr(python || '')}"
      onclick="${isVenv && dirPickMode === 'environment'
        ? 'dirPickSelect(this.dataset.python, this.dataset.path)'
        : 'dirPickNav(this.dataset.path)'}">
      <span class="dp-ic">${icon(isVenv ? 'environment' : 'folder')}</span>
      <span class="dp-nm">${escapeHtml(e.name)}${isVenv ? '' : '/'}</span>
      ${isVenv ? '<span class="dp-tag">venv</span>' : ''}
    </div>`;
  });
  document.getElementById('dirpick-list').innerHTML = html;
}

function dirPickSelect(python, label) {
  dirPickSelected = python;
  document.getElementById('dirpick-new').disabled = false;
  document.getElementById('dirpick-sel').textContent = 'Selected: ' + label;
  document.getElementById('dirpick-ok').disabled = false;
}

function dirPickManual(val) {
  dirPickGeneration++;
  const v = val.trim();
  document.getElementById('dirpick-error').hidden = true;
  document.getElementById('dirpick-new').disabled = !v;
  if (v) {
    dirPickSelect(v, v);
  } else {
    if (!document.querySelector('.dpick-row.dp-venv.active')) {
      dirPickSelected = null;
      document.getElementById('dirpick-ok').disabled = true;
    }
  }
}

function dirPickOk() {
  dirPickGeneration++;
  document.getElementById('dirpick-back').classList.remove('on');
  document.getElementById('dirpick-manual').value = '';
  const r = dirPickResolve; dirPickResolve = null;
  if (r) r(dirPickSelected);
}

function dirPickCancel() {
  dirPickGeneration++;
  document.getElementById('dirpick-back').classList.remove('on');
  const r = dirPickResolve; dirPickResolve = null;
  if (r) r(null);
}

async function setVenv(python) {
  closeVenvMenu();
  const t = activeTab();
  if (!t) return;
  setKernelStatus('starting');
  try {
    const info = await api('/api/venv' + nbq(),
                           {method: 'POST', body: JSON.stringify({python})});
    t.python = info.python;
    refreshVenvBtn();
    flash(`${t.name} → ${venvLabel(info.python)} (Python ${info.version})`);
    return info;
  } catch (err) {
    flash(errText(err));
    setKernelStatus(t.status || 'stopped');
  }
}

/** Brief bottom-of-pane notice — less jarring than alert() mid-flow. */
let flashTimer = null;
function flash(text) {
  let el = document.getElementById('flash');
  if (!el) {
    el = document.createElement('div');
    el.id = 'flash';
    el.className = 'flash';
    document.body.appendChild(el);
  }
  (document.querySelector('dialog[open]') || document.body).appendChild(el);
  el.textContent = text;
  el.classList.add('on');
  clearTimeout(flashTimer);
  flashTimer = setTimeout(() => el.classList.remove('on'), 4000);
}

document.addEventListener('click', (e) => {
  if (!e.target.closest('.venv-pick')) closeVenvMenu();
});


// Strip ANSI escapes from tracebacks.
function stripAnsi(s) {
  return String(s).replace(/\x1b\[[0-9;]*[a-zA-Z]/g, '');
}

const MAX_STREAM_LINES = 400;

const ANSI_CLASS = {
  1: 'a-bold', 2: 'a-dim', 31: 'a-red', 32: 'a-green', 33: 'a-yellow',
  34: 'a-blue', 35: 'a-magenta', 36: 'a-cyan', 90: 'a-dim', 91: 'a-red',
  92: 'a-green', 93: 'a-yellow', 94: 'a-blue', 95: 'a-magenta', 96: 'a-cyan',
};

/**
 * Render console text the way a terminal would: honour \r (carriage return)
 * so progress bars collapse to their final frame, and map SGR colour codes to
 * spans. Everything else (cursor moves, \x1b[K, bracketed paste) is dropped.
 */
function ansiToHtml(text) {
  // Collapse each line's \r frames to the last one — pip's progress bar
  // redraws with \r, so this turns hundreds of frames into one.
  const lines = String(text).split('\n').map(line => {
    if (line.indexOf('\r') === -1) return line;
    const frames = line.split('\r');
    // Later frames overwrite earlier ones from column 0.
    let out = '';
    for (const f of frames) {
      out = f.length >= out.length ? f : f + out.slice(f.length);
    }
    return out;
  });

  // Very long logs (pip, training loops) get an elided middle — the box only
  // shows a few screens anyway, and rendering 10k lines per event is slow.
  if (lines.length > MAX_STREAM_LINES) {
    const dropped = lines.length - MAX_STREAM_LINES;
    lines.splice(40, dropped, `\x1b[2m… ${dropped} lines hidden …\x1b[0m`);
  }

  let html = '';
  const open = [];
  for (const line of lines) {
    let i = 0;
    while (i < line.length) {
      const esc = line.indexOf('\x1b[', i);
      if (esc === -1) { html += escapeHtml(line.slice(i)); break; }
      html += escapeHtml(line.slice(i, esc));
      const m = /^\x1b\[([0-9;?]*)([a-zA-Z])/.exec(line.slice(esc));
      if (!m) { i = esc + 2; continue; }
      if (m[2] === 'm') {
        for (const raw of (m[1] || '0').split(';')) {
          const code = parseInt(raw || '0', 10);
          if (code === 0) {
            while (open.length) { html += '</span>'; open.pop(); }
          } else if (ANSI_CLASS[code]) {
            html += `<span class="${ANSI_CLASS[code]}">`;
            open.push(code);
          }
        }
      }
      i = esc + m[0].length;
    }
    html += '\n';
  }
  while (open.length) { html += '</span>'; open.pop(); }
  return html.replace(/\n+$/, '\n');
}

/** Keep terminal boxes scrolled to the newest line, like a real terminal. */
function pinStreams(root) {
  for (const box of root.querySelectorAll('.output.stream')) {
    box.scrollTop = box.scrollHeight;
  }
}

/* A nested scroll box is useful for a long log, but browsers do not reliably
 * chain a wheel gesture from it to our overflowed notebook pane (especially
 * with the app itself fixed to the viewport). At the stream's boundary, move
 * that same vertical delta into the notebook. Inside the boundary, native
 * scrolling remains untouched. */
function handoffOutputScroll(event) {
  const target = event.target;
  const stream = target && target.closest
    ? target.closest('.output.stream') : null;
  if (!stream || !event.deltaY) return;
  const atTop = stream.scrollTop <= 0;
  const atBottom = stream.scrollTop + stream.clientHeight >= stream.scrollHeight - 1;
  if ((event.deltaY < 0 && !atTop) || (event.deltaY > 0 && !atBottom)) return;

  const pane = document.getElementById('notebook-pane');
  if (!pane) return;
  const scale = event.deltaMode === WheelEvent.DOM_DELTA_LINE ? 16
    : event.deltaMode === WheelEvent.DOM_DELTA_PAGE ? pane.clientHeight : 1;
  event.preventDefault();
  pane.scrollTop += event.deltaY * scale;
}
// Capture so editor widgets inside an output cannot stop the event before it
// reaches the notebook handoff.
document.addEventListener('wheel', handoffOutputScroll,
                          {passive: false, capture: true});

function richMimeText(value) {
  return Array.isArray(value) ? value.join('\n') : String(value == null ? '' : value);
}

function htmlOutputSrcdoc(body, outputId) {
  const safeId = JSON.stringify(outputId);
  // Inline the locally bundled library before authored scripts. No request or
  // parent-window access is needed from the sandbox, including copied figures.
  const d3Bundle = '<script data-gusnb-d3-bundle>' +
    window.GusNotebookD3Source.replace(/<\/script/gi, '<\\/script') + '</script>';
  // Plain output and data tables follow the app. Authored charts/widgets retain
  // their canvas colors, including SVG's default black fill and image pixels.
  const themeable = /<table\b/i.test(body) && !/<(?:svg|canvas|img|video|script)\b/i.test(body) ||
    !/<(?:style|svg|canvas|img|video|link|script)\b|(?:background|color)\s*:/i.test(body);
  const themeColors = themeable ? AppAppearance.colors() :
    {text: '#202632', muted: '#5f6b7e', panel: '#ffffff', surface: '#f7f8fa', border: '#dce1e8'};
  const themeStyle = Object.entries(themeColors).map(([key, value]) => `--${key}:${value}`).join(';');
  const themeScript = `<script data-gusnb-output-theme>
    addEventListener('message', event => {
      if (event.source !== parent || event.data?.type !== 'gusnotebook-output-theme') return;
      const root = document.documentElement;
      const size = event.data.fontSize;
      if (Number.isFinite(size) && size >= 10 && size <= 22) root.style.setProperty('--output-font-size', size + 'px');
      if (!${themeable}) return;
      for (const key of ['text', 'muted', 'panel', 'surface', 'border']) {
        const color = event.data.colors?.[key];
        if (typeof color === 'string' && /^#[0-9a-f]{6}$/i.test(color)) root.style.setProperty('--' + key, color);
      }
      root.style.colorScheme = event.data.theme === 'dark' ? 'dark' : 'light';
    });
  </script>`;
  const d3Patch = `<script data-gusnb-d3-static>
(() => {
  const nativeSetTimeout = window.setTimeout.bind(window);
  const patch = d3 => {
    if (!d3 || d3.__gusnbStaticTransitions || !d3.selection) return d3;
    d3.__gusnbStaticTransitions = true;
    const proto = d3.selection.prototype;
    proto.transition = function () { return this; };
    proto.duration = function () { return this; };
    proto.delay = function () { return this; };
    proto.ease = function () { return this; };
    proto.interrupt = function () { return this; };
    d3.transition = function () { return d3.selection(); };
    d3.timer = function (callback) {
      if (typeof callback === 'function') nativeSetTimeout(() => callback(Infinity), 0);
      return {restart() {}, stop() {}};
    };
    d3.timeout = function (callback) {
      if (typeof callback === 'function') nativeSetTimeout(() => callback(Infinity), 0);
      return {restart() {}, stop() {}};
    };
    d3.interval = function (callback) {
      if (typeof callback === 'function') nativeSetTimeout(() => callback(Infinity), 0);
      return {restart() {}, stop() {}};
    };
    return d3;
  };
  let current = patch(window.d3);
  try {
    Object.defineProperty(window, 'd3', {
      configurable: true,
      get: () => current,
      set: value => { current = patch(value); }
    });
  } catch (err) {
    if (window.d3) patch(window.d3);
  }
})();
</script>`;
  const resize = `<script>
(() => {
  let textEdit = false;
  let editor = null;
  let draggingViz = false;
  const measuredHeight = () => {
    const root = document.body || document.documentElement;
    if (!root) return 24;
    const selectors = [
      '.viz-root', '[data-gusnb-viz-root]', 'svg', 'canvas', 'img', 'video', 'table'
    ];
    const targets = Array.from(root.querySelectorAll(selectors.join(','))).filter(el => {
      const rect = el.getBoundingClientRect();
      const style = getComputedStyle(el);
      return rect.width > 0 && rect.height > 0 && style.display !== 'none' &&
        style.visibility !== 'hidden';
    });
    const nodes = targets.length ? targets : Array.from(root.children).filter(el => {
      if (el.matches('script,style,link,base')) return false;
      const rect = el.getBoundingClientRect();
      return rect.width > 0 && rect.height > 0;
    });
    if (nodes.length) {
      let top = Infinity;
      let bottom = -Infinity;
      nodes.forEach(el => {
        const rect = el.getBoundingClientRect();
        top = Math.min(top, rect.top);
        bottom = Math.max(bottom, rect.bottom);
      });
      if (Number.isFinite(top) && Number.isFinite(bottom)) {
        return Math.ceil(bottom - Math.min(top, 0));
      }
    }
    return Math.max(
      root.scrollHeight || 0,
      document.documentElement ? document.documentElement.scrollHeight : 0,
      24
    );
  };
  let heightFrame = null;
  let lastHeight = null;
  const send = () => {
    if (heightFrame !== null) return;
    heightFrame = requestAnimationFrame(() => {
      heightFrame = null;
      const height = measuredHeight();
      if (height === lastHeight) return;
      lastHeight = height;
      parent.postMessage({
        type: 'gusnotebook-html-output-height',
        id: ${safeId},
        height
      }, '*');
    });
  };
  addEventListener('load', send);
  addEventListener('resize', send);
  if (window.ResizeObserver) new ResizeObserver(send).observe(document.documentElement);
  setTimeout(send, 0);
  setTimeout(send, 250);
  const svgTextTarget = node => {
    while (node && node !== document) {
      if (node.namespaceURI === 'http://www.w3.org/2000/svg' &&
          (node.localName === 'text' || node.localName === 'tspan')) return node;
      node = node.parentNode;
    }
    return null;
  };
  const serialized = () => {
    const clone = document.documentElement.cloneNode(true);
    clone.querySelectorAll('script:not([data-gusnb-frame-runtime])').forEach(s => s.remove());
    return '<!doctype html>\\n' + clone.outerHTML;
  };
  const commit = cancel => {
    if (!editor) return;
    const edit = editor;
    editor = null;
    if (cancel) edit.target.textContent = edit.original;
    else edit.target.textContent = edit.input.value;
    edit.input.remove();
    parent.postMessage({
      type: 'gusnotebook-viz-srcdoc-updated',
      id: ${safeId},
      html: serialized()
    }, '*');
    setTimeout(send, 0);
  };
  const postVizPointer = (phase, event) => {
    parent.postMessage({
      type: 'gusnotebook-viz-pointer',
      phase,
      id: ${safeId},
      x: event.clientX,
      y: event.clientY
    }, '*');
  };
  const selectOutputCell = () => parent.postMessage({
    type: 'gusnotebook-output-interaction',
    id: ${safeId}
  }, '*');
  const openEditor = target => {
    commit(false);
    const rect = target.getBoundingClientRect();
    const style = getComputedStyle(target);
    const input = document.createElement('input');
    input.value = target.textContent || '';
    input.setAttribute('aria-label', 'Edit chart text');
    Object.assign(input.style, {
      position: 'fixed',
      zIndex: '2147483647',
      left: Math.max(4, rect.left) + 'px',
      top: Math.max(4, rect.top) + 'px',
      width: Math.max(120, rect.width + 48) + 'px',
      height: Math.max(26, rect.height + 10) + 'px',
      padding: '3px 6px',
      border: '2px solid #830051',
      borderRadius: '4px',
      background: '#fff',
      color: style.fill === 'none' ? '#0f172a' : style.fill,
      font: style.font,
      boxShadow: '0 3px 14px rgba(15,23,42,.24)'
    });
    document.body.appendChild(input);
    editor = {input, target, original: target.textContent || ''};
    input.addEventListener('input', () => { target.textContent = input.value; send(); });
    input.addEventListener('blur', () => commit(false));
    input.addEventListener('keydown', event => {
      if (event.key === 'Enter') { event.preventDefault(); commit(false); }
      if (event.key === 'Escape') { event.preventDefault(); commit(true); }
    });
    input.focus();
    input.select();
  };
  addEventListener('message', event => {
    const data = event.data || {};
    if (data.type === 'gusnotebook-viz-report-height') {
      send();
      return;
    }
    if (data.type !== 'gusnotebook-viz-text-edit') return;
    textEdit = !!data.enabled;
    document.body.style.cursor = textEdit ? 'text' : '';
    if (!textEdit) commit(false);
  });
  document.addEventListener('click', event => {
    selectOutputCell();
    const target = svgTextTarget(event.target);
    if (!target) return;
    event.preventDefault();
    event.stopPropagation();
    openEditor(target);
  }, true);
  document.addEventListener('pointerdown', event => {
    selectOutputCell();
    if (event.button !== 0 || editor || svgTextTarget(event.target)) return;
    draggingViz = true;
    if (event.target.setPointerCapture) {
      try { event.target.setPointerCapture(event.pointerId); } catch (_err) {}
    }
    postVizPointer('down', event);
    event.preventDefault();
    event.stopPropagation();
  }, true);
  document.addEventListener('pointermove', event => {
    if (!draggingViz) return;
    postVizPointer('move', event);
    event.preventDefault();
    event.stopPropagation();
  }, true);
  const endVizPointer = event => {
    if (!draggingViz) return;
    draggingViz = false;
    postVizPointer('up', event);
    event.preventDefault();
    event.stopPropagation();
  };
  document.addEventListener('pointerup', endVizPointer, true);
  document.addEventListener('pointercancel', endVizPointer, true);
})();
</script>`;
  return `<!doctype html><html><head><base target="_blank">
<style>
:root{${themeStyle};--output-font-size:${AppAppearance.get().fontSize}px;color-scheme:${themeable && AppAppearance.isDark() ? 'dark' : 'light'};}
html,body{margin:0;padding:0;background:${themeable ? 'transparent' : 'var(--panel)'};color:var(--text);font:var(--output-font-size)/1.55 -apple-system,BlinkMacSystemFont,"Inter",sans-serif;}
body{overflow-x:auto;overflow-y:hidden;}
*,*::before,*::after{animation:none!important;transition:none!important;}
img,svg,canvas,video{max-width:100%;}
:where(button,input,select,textarea,pre,code,kbd,samp,small,sub,sup){font-size:inherit;}
table{border-collapse:collapse;font:var(--output-font-size)/1.55 ui-monospace,Menlo,Consolas,monospace;margin:6px 0;}
th,td{border:1px solid var(--border);padding:8px 12px;text-align:right;vertical-align:top;white-space:nowrap;font-size:inherit;}
th{background:var(--surface);color:var(--muted);font-weight:600;}
tbody th{text-align:left;background:var(--panel);color:var(--muted);font-weight:500;}
tbody tr:hover td,tbody tr:hover th{background:var(--surface);}
table[border]{border:none;}
</style>
</head><body>${d3Bundle}${d3Patch}${body}${themeScript}${resize.replace('<script>', '<script data-gusnb-frame-runtime>')}</body></html>`;
}

document.addEventListener('appearance-change', () => {
  for (const frame of document.querySelectorAll('iframe[data-output-frame]')) {
    frame.contentWindow?.postMessage({type: 'gusnotebook-output-theme', colors: AppAppearance.colors(),
      theme: AppAppearance.isDark() ? 'dark' : 'light', fontSize: AppAppearance.get().fontSize}, '*');
  }
});

function htmlOutputFrame(source, outputId, plain) {
  const raw = plain ? `
    <button class="output-view-btn" onclick="event.stopPropagation();toggleHtmlOutputRaw('${outputId}')"
            title="Show raw text output">raw</button>
    <pre class="output-raw" id="${outputId}-raw">${escapeHtml(plain)}</pre>` : '';
  return `<div class="output-html-frame" id="${outputId}">
    <iframe sandbox="allow-scripts" referrerpolicy="no-referrer"
            data-output-frame="${outputId}"
            srcdoc="${escapeAttr(htmlOutputSrcdoc(source, outputId))}"></iframe>
    ${raw}
  </div>`;
}

function toggleHtmlOutputRaw(id) {
  const box = document.getElementById(id);
  if (!box) return;
  box.classList.toggle('show-raw');
  const btn = box.querySelector('.output-view-btn');
  if (btn) btn.textContent = box.classList.contains('show-raw') ? 'html' : 'raw';
}

window.addEventListener('message', (event) => {
  const data = event.data || {};
  if (data.type === 'gusnotebook-output-interaction') {
    const frame = document.querySelector(`iframe[data-output-frame="${CSS.escape(data.id || '')}"]`);
    const cell = frame && frame.closest('.cell');
    if (cell && cell.dataset.id) selectCell(cell.dataset.id);
    return;
  }
  if (data.type !== 'gusnotebook-html-output-height') return;
  const frame = document.querySelector(`iframe[data-output-frame="${CSS.escape(data.id || '')}"]`);
  const height = Math.max(24, Math.min(4000, Number(data.height) || 0));
  if (frame && height) frame.style.height = height + 'px';
});

function renderOutputs(outputs, cellId, placementId = cellId) {
  if (!outputs || !outputs.length) return '';
  let html = '<div class="outputs">';
  outputs.forEach((o, outputIndex) => {
    const t = o.output_type;
    if (t === 'stream') {
      // Terminal-style box: capped height, ANSI colours, \r frames collapsed.
      const cls = o.name === 'stderr' ? 'output stream stderr' : 'output stream';
      html += `<div class="${cls}">${ansiToHtml(o.text)}</div>`;
    } else if (t === 'error') {
      const tb = (o.traceback || []).join('\n');
      const body = tb ? stripAnsi(tb) : `${o.ename}: ${o.evalue}`;
      html += `<div class="output error">${escapeHtml(body)}`;
      if (cellId) {
        html += `<button class="help-btn" onclick="event.stopPropagation();getHelp('${cellId}')"
                  title="Ask the model what went wrong">Help</button>`;
      }
      html += `</div>`;
    } else if (t === 'execute_result' || t === 'display_data') {
      const d = o.data || {};
      const outputId = `htmlout-${placementId || 'cell'}-${outputIndex}`;
      if (d['text/html']) {
        html += htmlOutputFrame(richMimeText(d['text/html']), outputId,
                                d['text/plain'] ? richMimeText(d['text/plain']) : '');
      } else if (d['image/png']) {
        html += `<div class="output"><img src="data:image/png;base64,${richMimeText(d['image/png']).replace(/\s+/g, '')}"></div>`;
      } else if (d['image/svg+xml']) {
        html += `<div class="output"><img src="data:image/svg+xml;charset=utf-8,${encodeURIComponent(richMimeText(d['image/svg+xml']))}"></div>`;
      } else if (d['image/jpeg']) {
        html += `<div class="output"><img src="data:image/jpeg;base64,${richMimeText(d['image/jpeg']).replace(/\s+/g, '')}"></div>`;
      } else if (d['text/markdown']) {
        html += `<div class="output-html">${DOMPurify.sanitize(marked.parse(richMimeText(d['text/markdown'])))}</div>`;
      } else if (d['text/plain']) {
        html += `<div class="output result">${escapeHtml(richMimeText(d['text/plain']))}</div>`;
      }
    }
  });
  return html + '</div>';
}

function mimeText(value) {
  return Array.isArray(value) ? value.join('\n') : String(value == null ? '' : value);
}

function htmlFromDisplaySource(source) {
  const text = String(source || '');
  const marker = 'HTML(';
  const start = text.indexOf(marker);
  if (start < 0) return '';
  let i = start + marker.length;
  while (/\s/.test(text[i] || '')) i++;
  if ((text[i] === 'r' || text[i] === 'R') && /['"]/.test(text[i + 1] || '')) i++;
  const quote = text.slice(i, i + 3);
  if (quote === "'''" || quote === '"""') {
    const end = text.indexOf(quote, i + 3);
    return end > i ? text.slice(i + 3, end) : '';
  }
  if (text[i] === "'" || text[i] === '"') {
    const q = text[i];
    let out = '';
    for (let j = i + 1; j < text.length; j++) {
      if (text[j] === '\\') {
        out += text[j] + (text[j + 1] || '');
        j++;
      } else if (text[j] === q) {
        return out;
      } else {
        out += text[j];
      }
    }
  }
  return '';
}

function visualOutput(c) {
  for (const o of (c && c.outputs) || []) {
    if (o.output_type !== 'execute_result' && o.output_type !== 'display_data') continue;
    const d = o.data || {};
    if (d['image/svg+xml']) {
      const source = mimeText(d['image/svg+xml']);
      return {mime: 'image/svg+xml', source,
              render: DOMPurify.sanitize(source)};
    }
    if (d['text/html']) {
      const source = mimeText(d['text/html']);
      return {mime: 'text/html', source,
              render: source};
    }
    if (d['image/png']) {
      const source = mimeText(d['image/png']).replace(/\s+/g, '');
      return {mime: 'image/png', source, dataUrl: `data:image/png;base64,${source}`,
              render: `<img src="data:image/png;base64,${source}" alt="">`};
    }
    if (d['image/jpeg']) {
      const source = mimeText(d['image/jpeg']).replace(/\s+/g, '');
      return {mime: 'image/jpeg', source, dataUrl: `data:image/jpeg;base64,${source}`,
              render: `<img src="data:image/jpeg;base64,${source}" alt="">`};
    }
  }
  const sourceHtml = htmlFromDisplaySource(c && c.source);
  if (sourceHtml) {
    return {mime: 'text/html', source: sourceHtml, render: sourceHtml};
  }
  return null;
}

function notebookName(path) {
  return String(path || '').split('/').filter(Boolean).pop() || String(path || '');
}

function jsonForHtml(value) {
  return JSON.stringify(value, null, 2)
    .replace(/</g, '\\u003c')
    .replace(/>/g, '\\u003e')
    .replace(/&/g, '\\u0026')
    .replace(/\u2028/g, '\\u2028')
    .replace(/\u2029/g, '\\u2029');
}

function provenanceSummary(payload) {
  const lines = [
    `Notebook: ${payload.notebook || '(unsaved)'}`,
    `Cell: ${payload.cell_index} (${payload.cell_id})`,
    `Executed: ${payload.execution_count == null ? 'not recorded' : payload.execution_count}`,
    `Captured: ${payload.timestamp}`,
  ];
  if (payload.output_mime) lines.push(`Output: ${payload.output_mime}`);
  if (payload.snapshot_id) lines.push(`Snapshot: ${payload.snapshot_id}`);
  if (payload.history?.length) lines.push(`Cell history: ${payload.history.length} recorded events (included in snapshot)`);
  if (!payload.output_mime) lines.push('Output: none captured');
  if (payload.comment) {
    lines.push('Comment:');
    lines.push(payload.comment);
  }
  if (payload.attachments && payload.attachments.length) {
    lines.push('Attachments:');
    for (const attachment of payload.attachments) {
      lines.push(`- ${attachment.role || 'file'}: ${attachment.path}`);
    }
  }
  return lines.join('\n');
}

let provenanceResolve = null;
let provenancePicker = {path: null, parent: null, entries: []};

function askProvenanceDetails(defaultPath, hint) {
  const back = document.getElementById('prov-back');
  const path = document.getElementById('prov-path');
  const comment = document.getElementById('prov-comment');
  const hintEl = document.getElementById('prov-hint');
  if (!back || !path || !comment) return Promise.resolve(null);
  path.value = defaultPath || '';
  comment.value = '';
  if (hintEl) hintEl.textContent = hint || '';
  back.classList.add('on');
  provenanceClosePicker();
  path.focus();
  path.setSelectionRange(path.value.length, path.value.length);
  return new Promise(resolve => { provenanceResolve = resolve; });
}

function provenanceDone(ok) {
  const back = document.getElementById('prov-back');
  const path = document.getElementById('prov-path');
  const comment = document.getElementById('prov-comment');
  if (back) back.classList.remove('on');
  provenanceClosePicker();
  const resolve = provenanceResolve;
  provenanceResolve = null;
  if (!resolve) return;
  resolve(ok ? {
    path: path ? path.value.trim() : '',
    comment: comment ? comment.value.trim() : '',
  } : null);
}

function provenancePickerStartPath() {
  if (active) {
    const parts = active.split('/');
    parts.pop();
    return parts.join('/') || '/';
  }
  return fileState.path || '/';
}

function provenanceClosePicker() {
  const picker = document.getElementById('prov-picker');
  if (picker) picker.classList.remove('on');
}

async function provenanceTogglePicker() {
  const picker = document.getElementById('prov-picker');
  if (!picker) return;
  if (picker.classList.contains('on')) {
    provenanceClosePicker();
    return;
  }
  picker.classList.add('on');
  await provenanceBrowse(provenancePicker.path || provenancePickerStartPath());
}

async function provenanceBrowse(path) {
  const files = document.getElementById('prov-files');
  if (files) files.innerHTML = '<div class="prov-file-msg">loading...</div>';
  try {
    const q = new URLSearchParams();
    if (path) q.set('path', path);
    q.set('hidden', fileState.hidden ? '1' : '0');
    const data = await api('/api/files?' + q);
    provenancePicker = {path: data.path, parent: data.parent, entries: data.entries || []};
    const search = document.getElementById('prov-search');
    if (search) search.value = '';
    provenanceRenderPicker();
  } catch (err) {
    if (files) files.innerHTML =
      `<div class="prov-file-msg">Cannot list files: ${escapeHtml(errText(err))}</div>`;
  }
}

function provenanceRenderCrumbs(path) {
  const el = document.getElementById('prov-crumbs');
  if (!el) return;
  const parts = String(path || '/').split('/').filter(Boolean);
  let html = `<span class="prov-crumb" onclick="provenanceBrowse('/')">/</span>`;
  let cur = '';
  const start = Math.max(0, parts.length - 3);
  if (start > 0) {
    cur = '/' + parts.slice(0, start).join('/');
    html += ` <span class="prov-crumb" onclick="provenanceBrowse('${escapeAttr(cur)}')">...</span>`;
  }
  for (let i = start; i < parts.length; i++) {
    cur = '/' + parts.slice(0, i + 1).join('/');
    html += ` / <span class="prov-crumb" onclick="provenanceBrowse('${escapeAttr(cur)}')">${escapeHtml(parts[i])}</span>`;
  }
  el.innerHTML = html;
  el.title = path || '/';
}

function provenanceRenderPicker() {
  provenanceRenderCrumbs(provenancePicker.path);
  const files = document.getElementById('prov-files');
  if (!files) return;
  const q = (document.getElementById('prov-search') || {}).value || '';
  const needle = q.trim().toLowerCase();
  let entries = provenancePicker.entries || [];
  if (needle) entries = entries.filter(e =>
    String(e.name || '').toLowerCase().includes(needle) ||
    String(e.path || '').toLowerCase().includes(needle));
  const rows = [];
  if (provenancePicker.parent && !needle) {
    rows.push(`<div class="prov-file-row dir" onclick="provenanceBrowse('${escapeAttr(provenancePicker.parent)}')">
      <span class="ic">↰</span><span class="nm">..</span><span class="sz"></span>
    </div>`);
  }
  for (const e of entries) {
    const isDir = e.kind === 'dir';
    const action = isDir
      ? `provenanceBrowse('${escapeAttr(e.path)}')`
      : `provenancePickFile('${escapeAttr(e.path)}')`;
    rows.push(`<div class="prov-file-row ${isDir ? 'dir' : ''}" onclick="${action}" title="${escapeAttr(e.path)}">
      <span class="ic">${icon(isDir ? 'folder' : 'file')}</span>
      <span class="nm">${escapeHtml(e.name)}</span>
      <span class="sz">${isDir ? '' : fmtSize(e.size)}</span>
    </div>`);
  }
  files.innerHTML = rows.length ? rows.join('') : '<div class="prov-file-msg">No matches</div>';
}

function provenancePickFile(path) {
  const input = document.getElementById('prov-path');
  if (input) input.value = path;
  provenanceClosePicker();
  const comment = document.getElementById('prov-comment');
  if (comment) comment.focus();
}

function provenanceKey(event) {
  if (event.key === 'Escape') {
    event.preventDefault();
    provenanceDone(false);
  } else if (event.key === 'Enter' && event.target && event.target.id === 'prov-path') {
    event.preventDefault();
    provenanceDone(true);
  }
}

function attachmentFromPath(path) {
  const clean = String(path || '').trim();
  if (!clean) return [];
  return [{
    path: clean,
    name: notebookName(clean),
    role: 'data',
    timestamp: new Date().toISOString(),
    source: 'notebook-linked',
  }];
}

function provenancePlaceholder(payload) {
  const title = payload.attachments && payload.attachments.length
    ? 'Notebook-linked data source' : 'Notebook provenance source';
  const detail = payload.attachments && payload.attachments.length
    ? payload.attachments.map(a => a.path).join(', ')
    : payload.comment || `${payload.notebook_name || 'Notebook'} cell ${payload.cell_index}`;
  return `<div class="gusnb-viz-placeholder" data-gusnb-viz-placeholder>
    <strong>${escapeHtml(title)}</strong>
    <span>${escapeHtml(detail)}</span>
  </div>`;
}

function provenanceRenderHtml(visual, outputId) {
  if (!visual) return '';
  if (visual.mime === 'text/html') {
    return `<iframe class="gusnb-viz-frame" title="Notebook visualization"
      sandbox="allow-scripts" referrerpolicy="no-referrer"
      data-gusnb-scale="1" data-gusnb-base-height="460"
      data-output-frame="${escapeAttr(outputId)}"
      height="460" style="display:block;width:100%;height:460px;border:0;background:transparent;"
      srcdoc="${escapeAttr(htmlOutputSrcdoc(visual.source || '', outputId))}"></iframe>`;
  }
  return visual.render || '';
}

function provenanceResizeRuntime() {
  return `<script data-gusnb-viz-runtime>
(() => {
  if (window.__gusnbVizResizeRuntime) return;
  window.__gusnbVizResizeRuntime = true;
  addEventListener('message', event => {
    const data = event.data || {};
    if (data.type !== 'gusnotebook-html-output-height') return;
    const id = String(data.id || '').replace(/["\\\\]/g, '\\\\$&');
    const frame = document.querySelector('iframe[data-output-frame="' + id + '"]');
    if (!frame) return;
    const height = Math.max(24, Math.min(4000, Number(data.height) || 0));
    const scale = Math.max(.35, Math.min(1.8, Number(frame.getAttribute('data-gusnb-scale')) || 1));
    const render = frame.closest('[data-gusnb-viz-render]');
    frame.style.height = height + 'px';
    frame.setAttribute('height', String(height));
    frame.setAttribute('data-gusnb-base-height', String(height));
    if (render) {
      render.style.height = Math.round(height * scale) + 'px';
      render.style.minHeight = '0';
      render.style.overflow = 'visible';
    }
  });
})();
</script>`;
}

function provenanceHtml(c, visual, details) {
  details = details || {};
  const run = (details.history || []).findLast(e => e.kind === 'run' &&
    (!c.producing_run_id || e.run_id === c.producing_run_id));
  const sources = run && (c.producing_run_id || (run.source === c.source &&
    run.execution_count === c.execution_count && !run.output?.errors?.length)) ? run.mcp_sources || [] : [];
  const payload = {
    kind: 'gusnotebook-provenance-snapshot',
    version: 3,
    snapshot_id: details.snapshot_id || [...crypto.getRandomValues(new Uint8Array(16))].map(n => n.toString(16).padStart(2, '0')).join(''),
    history: details.history || [],
    mcp_sources: sources,
    notebook: details.notebook || active || '',
    notebook_name: notebookName(active),
    cell_id: c.id,
    cell_index: cells.findIndex(x => x.id === c.id) + 1,
    execution_count: c.execution_count == null ? null : c.execution_count,
    timestamp: new Date().toISOString(),
    code: c.source || '',
    producing_run_id: c.producing_run_id,
    output_mime: visual ? visual.mime : null,
    output_source: visual ? visual.source : null,
    output_data_url: visual ? visual.dataUrl || null : null,
    attachments: attachmentFromPath(details.path),
    comment: details.comment || '',
  };
  const summary = provenanceSummary(payload);
  const outputId = `gusnb-viz-${c.id}-${Date.now().toString(36)}`;
  const render = visual ? provenanceRenderHtml(visual, outputId) : provenancePlaceholder(payload);
  const descriptions = Array.isArray(sources) ? sources.map(s => [
    s.connector + ' · ' + s.tool, s.endpoint, 'Retrieved ' + s.retrieved,
    s.dataset && 'Dataset  ' + s.dataset, s.version && 'Version  ' + s.version,
    'Query  ' + JSON.stringify(s.arguments), 'Cells  ' + s.cells.map(step => step.cell).join(' → '),
    'SHA-256  ' + s.sha256
  ].filter(Boolean).join('\n')).join('\n\n') : '';
  const sourceDetails = descriptions ? `<details data-gusnb-sources contenteditable="false" style="font:13px/1.5 system-ui">
    <summary style="cursor:pointer">Data sources · MCP</summary>
    <p>Saved retrievals and cell references inferred from executed Python.</p>
    <pre style="white-space:pre-wrap;overflow-wrap:anywhere;line-height:1.6">${escapeHtml(descriptions)}</pre></details>` : '';
  const html = `<figure class="gusnb-viz" data-gusnb-viz="1" data-gusnb-provenance="1" data-gusnb-notebook="${escapeAttr(payload.notebook)}" data-gusnb-cell-id="${escapeAttr(c.id)}" data-gusnb-snapshot="${escapeAttr(payload.snapshot_id)}">
  <div class="gusnb-viz-render" data-gusnb-viz-render>${render}</div>${sourceDetails}
  <pre data-gusnb-viz-panel contenteditable="false" hidden>${escapeHtml(payload.notebook)}</pre>
  <script type="application/json" data-gusnb-viz-source>${jsonForHtml(payload)}</script>
</figure>${visual && visual.mime === 'text/html' ? provenanceResizeRuntime() : ''}`;
  return {
    html,
    text: html,
    plain: summary,
    payload,
  };
}

async function copyRichHtml(html, plain) {
  if (navigator.clipboard && window.ClipboardItem && window.isSecureContext) {
    await navigator.clipboard.write([
      new ClipboardItem({
        'text/html': new Blob([html], {type: 'text/html'}),
        'text/plain': new Blob([plain], {type: 'text/plain'}),
      })
    ]);
    return;
  }
  const div = document.createElement('div');
  div.contentEditable = 'true';
  div.style.position = 'fixed';
  div.style.left = '-9999px';
  div.innerHTML = html;
  document.body.appendChild(div);
  const range = document.createRange();
  range.selectNodeContents(div);
  const sel = window.getSelection();
  sel.removeAllRanges();
  sel.addRange(range);
  const ok = document.execCommand('copy');
  sel.removeAllRanges();
  div.remove();
  if (!ok) throw new Error('clipboard unavailable');
}

async function copyCellProvenance(id, event) {
  let c = getCell(id);
  if (!c) return;
  const target = {path: active, id};
  const notebookTab = activeTab();
  if (notebookTab?.format === 'gspy' && c.content?.run?.run_id) {
    try {
      const run = await api(`/api/notebook/runs/${encodeURIComponent(c.content.run.run_id)}?${new URLSearchParams({notebook: target.path})}`);
      c = {...c, source: run.source, outputs: run.outputs, execution_count: run.execution_count, producing_run_id: run.run_id};
    } catch (error) { flash('Copy failed: ' + errText(error)); return; }
  }
  const visual = visualOutput(c);
  const wantsAttachment = !visual || (event && (event.altKey || event.metaKey || event.ctrlKey));
  const defaultPath = active ? active.split('/').slice(0, -1).join('/') + '/' : '';
  const details = wantsAttachment
    ? await askProvenanceDetails(defaultPath, visual
      ? 'Attach a file and/or comment to this visual snapshot.'
      : 'No rendered output was found. Link a data or figure file, add context, or copy as source-only.')
    : {};
  if (details == null) return;
  let copied = false;
  try {
    await flushNotebook(notebookTab);
    const history = await api(cellHistoryUrl(target));
    const block = provenanceHtml(c, visual, {...details, notebook: target.path, history: history.events});
    await copyRichHtml(block.html, block.text);
    copied = true;
    const updated = await api(cellHistoryUrl(target), {method: 'POST', body: JSON.stringify({
      kind: 'copy', snapshot_id: block.payload.snapshot_id, output_mime: block.payload.output_mime,
      source: block.payload.code, attachment: details.path || '', note: details.comment || '',
      run_id: block.payload.producing_run_id,
    })});
    updateCellHistorySummary(target.path, id, updated.summary);
    flash(visual ? 'Copied provenance snapshot' : 'Copied source provenance');
  } catch (err) {
    flash((copied ? 'Copied, but the history receipt could not be saved: ' : 'Copy failed: ') + errText(err));
  }
}

/** The execution state stays separate from output so a streamed message cannot
 * replace it. It deliberately comes after the output: on a long run the newest
 * lines and the still-running signal remain together at the bottom of the cell. */
function runningStatusHtml() {
  return '<div class="spin cell-run-status" role="status">running</div>';
}

function runningLabelHtml() {
  return '[<span class="run-symbol" role="img" aria-label="running"></span>]';
}

function executionLabel(c) {
  return `[${c && c.execution_count != null ? c.execution_count : ' '}]`;
}

/** Update both the in-memory cell and the two small DOM affordances in place. */
function setCellRunning(id, running) {
  const c = getCell(id);
  if (c) c._running = !!running;
  const cellEl = document.querySelector(`.cell[data-id="${id}"]`);
  if (!cellEl) return;
  cellEl.classList.toggle('is-running', !!running);
  const label = cellEl.querySelector('.gutter-label');
  if (!label) return;
  if (running) {
    label.innerHTML = runningLabelHtml();
    label.title = 'Cell is running';
  } else {
    label.textContent = executionLabel(c);
    label.removeAttribute('title');
  }
}

function renderCellOutput(c) {
  return renderOutputs(c && c.outputs, c && c.id) +
    (c && c._running ? runningStatusHtml() : '');
}

/* How many lines a folded cell shows, as a max-height for the clip. In em so it
 * tracks the editor's line-height rather than a pixel count that breaks when the
 * font size changes; the extra covers the editor's vertical padding. */
function foldHeight() { return `calc(var(--editor-size) * ${codeFoldLines * 1.6} + 24px)`; }

function cellLines(c) { return (c.source || '').split('\n').length; }
function isFoldable(c) {
  return c.cell_type === 'code' && cellLines(c) > codeFoldLines;
}

/** Is the caret inside this cell's editor right now? */
function hasCaret(id) {
  const a = document.activeElement;
  const cell = a && a.closest ? a.closest('.cell') : null;
  return !!cell && cell.dataset.id === id;
}

/**
 * Whether a long cell should be drawn clipped.
 *
 * The focus exemption is optional. By default a click on folded code keeps it
 * folded, so the user opens it deliberately from the "N more lines" veil.
 */
function isFolded(c) {
  return isFoldable(c) && !codeOpen.has(c.id) && !(foldOpenOnFocus && hasCaret(c.id));
}

/** The clipped-code veil, with a small explicit click target to open it. */
function veilHtml(c) {
  const hidden = cellLines(c) - codeFoldLines;
  return `<div class="fold-veil">
      <span onclick="event.stopPropagation();toggleFold('${c.id}')"
            title="Show the whole cell">⌄ ${hidden} more line${
              hidden > 1 ? 's' : ''}</span></div>`;
}

/**
 * The gutter's fold toggle. Output hide/show lives inside the output area, so
 * the control is in the same place for both visible and hidden output.
 *
 * Shown only when there's something to fold: a short cell has no fold state
 * worth a button.
 */
function viewBtnsHtml(c) {
  const long = isFoldable(c);
  if (!long) return '';
  // What's on screen when there's something on screen to ask, since the caret
  // exemption in isFolded() means the set alone doesn't decide it. Only the
  // initial render has no wrapper to ask.
  const wrap = document.getElementById('fold-' + c.id);
  const folded = wrap ? wrap.classList.contains('folded') : isFolded(c);
  return `<div class="gutter-out">${long ? `
        <button class="out-btn" id="foldb-${c.id}"
                title="${folded ? 'Show the whole cell' : "Fold this cell's code"}"
                onclick="event.stopPropagation();toggleFold('${c.id}')">${
                  folded ? '⌄' : '⌃'}</button>` : ''}
      </div>`;
}

function outHideHtml(c) {
  if (!(c.outputs || []).length) return '';
  return `<button class="out-note" onclick="event.stopPropagation();toggleOutput('${c.id}')"
      title="Hide this cell's output">▾ Hide output</button>`;
}

/** The "N outputs hidden" stand-in shown in place of collapsed output. */
function outNoteHtml(c) {
  return `<button class="out-note" onclick="event.stopPropagation();toggleOutput('${c.id}')"
      title="Show this cell's output">▸ Show output</button>`;
}

function outputSlotHtml(c) {
  if (outsHidden.has(c.id)) {
    if (!(c.outputs || []).length && !c._running) return '';
    return c._running
      ? `<button class="out-note running-dots"
           onclick="event.stopPropagation();toggleOutput('${c.id}')"
           title="Show this cell's output">▸ running</button>`
      : outNoteHtml(c);
  }
  return outHideHtml(c) + renderCellOutput(c);
}

function cellHtml(c) {
  return notebookCellHtml(c);
}

// Only shorten the caption. History and "Ask again" use the saved prompt.
function cellPromptCaption(prompt) {
  let text = (window.AgentChat?.promptLabel(String(prompt)) ?? String(prompt)).trim().replace(/\s+/g, ' ');
  // visAgentPrompt wraps the user's description in instructions for the terminal.
  if (text.startsWith('Turn this GusNotebook Vis request ')) {
    const description = text.split('User visualization request: ')[1];
    if (description) text = description.split(' Write one compact Python cell')[0];
  }
  const end = text.search(/[.!?](?= )|[。！？]/);
  const first = end < 0 ? text : text.slice(0, end + 1);
  const limit = 72;
  const chars = Array.from(first.slice(0, limit * 2));
  if (first === text && chars.length <= limit) return text;
  let caption = first;
  if (chars.length >= limit) {
    const space = chars.lastIndexOf(' ', limit - 1);
    caption = chars.slice(0, space > 0 ? space : limit - 1).join('');
  }
  return caption.replace(/[.。…]+$/, '') + '…';
}

function notebookCellHtml(c) {
  const isMd = c.cell_type === 'markdown';
  const isCode = c.cell_type === 'code';
  const isAi = c.cell_type === 'ai';
  const isVis = c.cell_type === 'vis';
  const isEditing = editing.has(c.id) || !c.source.trim();
  // Code cells show [n]; markdown/raw/ai/vis show a marker instead.
  const label = isCode
    ? executionLabel(c)
    : (isAi ? 'AI' : (isVis ? 'VIS' : ''));
  const labelHtml = isCode && c._running ? runningLabelHtml() : escapeHtml(label);

  let bodyInner = '';
  let hdBtn = '';
  let headingSummary = '';
  if (isMd && !isEditing) {
    const level = headingLevel(c);
    const idx = cells.findIndex(x => x.id === c.id);
    const section = level > 0 ? sectionCells(idx) : [];
    const hasSection = section.length > 0;
    const collapsed = headingsCollapsed.has(c.id);
    if (hasSection) {
      hdBtn = `<button class="hd-toggle" data-id="${c.id}"
           onclick="event.stopPropagation();toggleHeading('${c.id}')"
           aria-expanded="${!collapsed}" aria-controls="${section.map(id => 'cell-' + id).join(' ')}"
           aria-label="${collapsed ? 'Expand section' : 'Collapse section'}"
           title="${collapsed ? 'Expand section' : 'Collapse section'}"
           >${icon(collapsed ? 'chevron' : 'chevronDown')}</button>`;
      headingSummary = `<button class="heading-summary" data-id="${c.id}" ${collapsed ? '' : 'hidden'}
        onclick="event.stopPropagation();toggleHeading('${c.id}')" aria-label="Expand section">
        ${section.length} cell${section.length === 1 ? '' : 's'} hidden</button>`;
    }
    bodyInner = `<div class="md-rendered" ondblclick="editMarkdown('${c.id}')">${
      renderNotebookMarkdown(c.source)}</div>${headingSummary}`;
  } else {
    const placeholder = isAi
      ? 'Describe what you want in plain English, then press ⇧⏎'
      : isVis
      ? 'Describe the visualization you want, then press ⇧⏎'
      : '';
    // A host for CodeMirror, with the textarea inside it as the fallback. The
    // textarea is what's in the DOM until mountEditor() replaces it, so a cell
    // is editable from the first paint and stays editable if CM never loads.
    bodyInner = `<div class="ed-host" id="ed-host-${c.id}" data-cell="${c.id}"
      data-lang="${isCode || isAi ? 'python' : 'text'}"><textarea class="editor" id="ed-${c.id}"
      oninput="autosize(this); queueSave('${c.id}'); refreshCodeFoldForEdit('${c.id}', this.value)"
      onfocus="selectCell('${c.id}')"
      onkeydown="return onEditorKey(event, '${c.id}')"
      placeholder="${escapeAttr(placeholder)}"
      spellcheck="false">${escapeHtml(c.source || '')}</textarea></div>`;

    // A long code cell is clipped to about a screenful, with the rest behind a
    // fade you click to open. Code only: markdown renders to prose and an AI cell
    // is a sentence you're writing, so neither gets long enough to be worth
    // hiding, and clipping a prompt you're halfway through typing would be
    // actively wrong.
    if (isFoldable(c)) {
      const folded = isFolded(c);
      // The wrapper is there either way, so folding again is a class toggle on a
      // node already in the DOM rather than a re-render.
      bodyInner = `<div class="fold ${folded ? 'folded' : ''}" id="fold-${c.id}"
        style="--fold-h:${foldHeight()}">${bodyInner}${folded ? veilHtml(c) : ''}</div>`;
    }
  }

  // An AI cell gets a Generate button; a cell that came from one keeps its
  // prompt on a strip above the code, with a re-run.
  if (isAi) {
    bodyInner += `
      <div class="ai-bar">
        <button class="ai-go" id="aigo-${c.id}" onclick="event.stopPropagation();generateCell('${c.id}')">
          Generate</button>
        <span class="ai-hint">⇧⏎ generates · becomes a code cell</span>
        <span class="ai-model" id="aimodel-${c.id}"></span>
      </div>`;
  } else if (isVis) {
    bodyInner += `
      <div class="ai-bar vis-bar">
        <button class="ai-go" id="visgo-${c.id}" onclick="event.stopPropagation();generateVisCell('${c.id}')">
          Generate</button>
        <span class="ai-hint">⇧⏎ sends to the active agent · replaces this cell</span>
      </div>`;
  }
  const historySummary = `<span class="cell-history-count" data-cell-history-summary="${escapeAttr(c.id)}">${escapeHtml(cellHistorySummaryText(c.history_summary))}</span>`;
  const promptStrip = (!isAi && c.prompt) ? `
    <div class="ai-prompt">
      <button class="cell-history-trigger" onclick="event.stopPropagation();openCellHistory('${c.id}')" title="Open cell history" aria-label="Open cell history">
        <span class="tag">AI</span><span class="pt">${escapeHtml(cellPromptCaption(c.prompt))}</span>${historySummary}</button>
      <button class="re" onclick="event.stopPropagation();regenerate('${c.id}')"
            title="Ask again with the same prompt" aria-label="Ask again with the same prompt">${icon('refresh')}</button>
    </div>` : '';

  // What the user asked Claude, on a cell a terminal rewrote. Same shape as the
  // AI strip above, with no ↻: an inline-LLM prompt is a single self-contained
  // request the app can send again, while this one was one turn of a conversation
  // in a terminal — replaying it out of that context would mean something else.
  // The ↶ Undo replace strip below is what walks the write back.
  const claudeStrip = c.claude_prompt ? `
    <button class="ai-prompt claude cell-history-trigger" title="Open cell history" aria-label="Open cell history"
            onclick="event.stopPropagation();openCellHistory('${c.id}')">
      <span class="tag">${icon('agent')}</span>
      <span class="pt">${escapeHtml(cellPromptCaption(c.claude_prompt))}</span>
      ${historySummary}
    </button>` : '';

  // Only on a cell whose source was replaced by something the user didn't type
  // — an agent or a snippet. Per cell, like JupyterLab: undoing here says
  // nothing about the cell below.
  const undoStrip = c.undo_depth ? `
    <div class="undo-bar">
      <button class="undo-go" onclick="event.stopPropagation();undoCell('${c.id}')"
              title="Restore the source this replaced">${icon('undo')} Undo replace</button>
      <span class="undo-n">${c.undo_depth} step${c.undo_depth > 1 ? 's' : ''}</span>
    </div>` : '';

  // The hist div still exists (refreshHist writes into it) but is hidden —
  // ⌘Z/⇧⌘Z work fine and the buttons add visual noise without adding value.
  const histBtns = (isMd && !isEditing) || !window.CM ? '' : `
      <div class="gutter-hist" id="hist-${c.id}" style="display:none">
        <button class="hist-btn" onclick="event.stopPropagation();cellUndo('${c.id}')" disabled>${icon('undo')}</button>
        <button class="hist-btn" onclick="event.stopPropagation();cellRedo('${c.id}')" disabled>${icon('redo')}</button>
      </div>`;

  const hasOuts = !!(c.outputs && c.outputs.length);
  const outHidden = outsHidden.has(c.id);
  const viewBtns = viewBtnsHtml(c);

  // Delete this cell, add a code cell after it, and change what it is. Under the
  // number because that's the part of the row that belongs to the cell rather
  // than to its content. The new one is always **code** — a markdown cell is a
  // note about code you're about to write, so code is what you want next.
  const cellBtns = `
      <div class="gutter-acts">
        <div class="act-row">
          <button class="act-btn" title="Move cell up (⌘⇧↑)"
                  onclick="event.stopPropagation();moveCell('${c.id}',-1)">${icon('up')}</button>
          <button class="act-btn" title="Move cell down (⌘⇧↓)"
                  onclick="event.stopPropagation();moveCell('${c.id}',1)">${icon('down')}</button>
        </div>
        <div class="act-row">
          <button class="act-btn" title="Change this cell's type"
                  onclick="toggleTypeMenu(event, '${c.id}')">${icon('code')}</button>
          <button class="act-btn" title="Add a code cell below"
                  onclick="event.stopPropagation();addCell('code', '${c.id}')">${icon('plus')}</button>
        </div>
        <div class="act-row">
          <button class="act-btn" title="Cell history" aria-label="Open cell history"
                  onclick="event.stopPropagation();openCellHistory('${c.id}')">${icon('history')}</button>
          <button class="act-btn" title="Copy provenance snapshot (⌥/Ctrl/⌘ click to attach file)"
                  onclick="event.stopPropagation();copyCellProvenance('${c.id}', event)">${icon('copy')}</button>
          <button class="act-btn danger" title="Delete this cell"
                  onclick="event.stopPropagation();deleteCell('${c.id}')">${icon('close')}</button>
        </div>
      </div>`;

  return `
  <div class="cell ${c._running ? 'is-running' : ''}" id="cell-${c.id}" data-id="${c.id}" data-type="${c.cell_type}"
       onclick="selectCell('${c.id}')">
    <div class="gutter">
      ${hdBtn}<span class="gutter-label"${c._running ? ' title="Cell is running"' : ''}>${labelHtml}</span>${viewBtns}${histBtns}${cellBtns}
    </div>
    <div class="cell-body">
      ${promptStrip}${claudeStrip}${undoStrip}${bodyInner}
      <div class="output-area" onpointerdown="selectCell('${c.id}')">
        <div id="out-${c.id}" class="${outHidden ? 'output-hidden' : ''}">${
          outputSlotHtml(c)}</div>
      </div>
      <div class="help-panel" id="help-${c.id}"></div>
    </div>
  </div>`;
}

// ---------- Heading collapse ----------

/** The heading level of a markdown cell (1-6), or 0 if it's not a heading. */
const headingLevels = new WeakMap();
function headingLevel(c) {
  if (!c || c.cell_type !== 'markdown') return 0;
  const source = c.source || '';
  const cached = headingLevels.get(c);
  if (cached && cached.source === source) return cached.level;
  // Match the renderer, including Setext headings, without treating a heading
  // inside a code fence or later in a prose cell as a new section.
  const first = marked.lexer(source).find(token => token.type !== 'space');
  const level = first?.type === 'heading' ? first.depth : 0;
  headingLevels.set(c, {source, level});
  return level;
}

/**
 * All cell ids that belong to the section opened by the heading at `idx`.
 * A section ends at the next cell with a heading of equal or higher level
 * (lower number), or at the end of the notebook.
 */
function sectionCells(idx) {
  const level = headingLevel(cells[idx]);
  if (!level) return [];
  const ids = [];
  for (let i = idx + 1; i < cells.length; i++) {
    const l = headingLevel(cells[i]);
    if (l && l <= level) break;
    ids.push(cells[i].id);
  }
  return ids;
}

function toggleHeading(id) {
  const idx = cells.findIndex(c => c.id === id);
  if (idx === -1) return;
  const collapsed = headingsCollapsed.has(id);
  if (collapsed) headingsCollapsed.delete(id); else headingsCollapsed.add(id);
  const t = activeTab();
  if (t && t.kind === 'notebook') {
    t.headingsCollapsed = headingsCollapsed;
    rememberNotebookView(t);
  }
  applyHeadingCollapse();
}

/** Show/hide cells according to headingsCollapsed, without re-rendering. */
function applyHeadingCollapse() {
  // Start with everything visible, then hide what collapsed sections cover.
  const hidden = new Set();
  cells.forEach((c, i) => {
    if (headingsCollapsed.has(c.id)) {
      sectionCells(i).forEach(id => hidden.add(id));
    }
  });
  cells.forEach(c => {
    const el = document.querySelector(`.cell[data-id="${c.id}"]`);
    if (el) el.style.display = hidden.has(c.id) ? 'none' : '';
    const button = el?.querySelector('.hd-toggle');
    if (button) {
      const collapsed = headingsCollapsed.has(c.id);
      const label = collapsed ? 'Expand section' : 'Collapse section';
      button.innerHTML = icon(collapsed ? 'chevron' : 'chevronDown');
      button.setAttribute('aria-expanded', String(!collapsed));
      button.setAttribute('aria-label', label);
      button.title = label;
      const summary = el.querySelector('.heading-summary');
      if (summary) summary.hidden = !collapsed;
    }
  });
}

// Keep unchanged cell nodes, including their live iframe and editor state.
const renderedCellHtml = new WeakMap();
function render() {
  if (activeTab()?.format === 'gspy') { renderGspyDocument(); return; }
  document.getElementById('notebook').classList.remove('gspy-document');
  const pane = document.getElementById('notebook-pane');
  const container = document.getElementById('notebook');
  const scroll = pane.scrollTop;
  if (container.dataset.notebook !== active) {
    container.replaceChildren();
    container.dataset.notebook = active || '';
  }
  const existing = new Map([...container.children].map(node => [node.dataset.id, node]));
  let cursor = container.firstElementChild;
  for (const cell of cells) {
    const html = cellHtml(cell);
    let node = existing.get(cell.id);
    existing.delete(cell.id);
    if (!node || renderedCellHtml.get(node) !== html) {
      const template = document.createElement('template');
      template.innerHTML = html.trim();
      const replacement = template.content.firstElementChild;
      if (node) {
        if (cursor === node) cursor = replacement;
        node.replaceWith(replacement);
      }
      node = replacement;
      renderedCellHtml.set(node, html);
    }
    if (node !== cursor) container.insertBefore(node, cursor);
    cursor = node.nextElementSibling;
  }
  for (const node of existing.values()) node.remove();
  mountEditors();
  paintSelection();
  resetFoldedPreviewScrolls();
  container.querySelectorAll('.editor').forEach(autosize);
  pinStreams(container);
  applyHeadingCollapse();
  pane.scrollTop = scroll;
}

function autosize(el) {
  // A textarea only. CM grows with its content already, and pinning a height on
  // its host would clip the editor at whatever it measured once.
  if (!el || el.tagName !== 'TEXTAREA') return;
  el.style.height = 'auto';
  el.style.height = (el.scrollHeight + 2) + 'px';
}
