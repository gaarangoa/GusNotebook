/* The Skills and Sessions sidebar sections, and
 * boot().
 *
 * boot() is last in this file and calls into every file before it, which is
 * what fixes the load order: it must not run until the functions it opens tabs
 * with exist. */

/* Skills are shared files. Each session chooses which ones its agents receive. */
let skillList = [];
let editingSkill = null;      // the id being edited, or null for a new one

async function loadSkills() {
  try {
    const data = await api('/api/skills');
    skillList = data.skills || [];
  } catch (err) { skillList = []; }
  renderSkills();
}

// Inline AI is an optional destination for an Agents skill, not a separate group.
function skillGroup(skill) {
  return skill?.scope === 'project' ? 'project' : 'agents';
}

function renderSkills() {
  const row = s => `
    <div class="skill-row" data-skill="${escapeAttr(s.id)}" tabindex="-1"
         oncontextmenu="skillContext(event, this.dataset.skill)"
         title="${escapeAttr(s.description || s.name)}&#10;Right-click for actions or press F2 to edit.">
      <label>
        <input type="checkbox" value="${escapeAttr(s.id)}" aria-describedby="skill-help"
               onchange="toggleSkill(this)">
        <span class="nm">${escapeHtml(s.name)}</span>
      </label>
      <button class="skill-action" aria-label="Edit skill ${escapeAttr(s.name)}" title="Edit skill"
              onclick="openSkill(this.closest('.skill-row').dataset.skill)">${icon('edit')}</button>
      <button class="skill-action delete" aria-label="Delete skill ${escapeAttr(s.name)}" title="Delete skill"
              onclick="deleteSkill(this.closest('.skill-row').dataset.skill)">${icon('trash')}</button>
    </div>`;
  const groups = document.getElementById('skill-scope').options;
  document.getElementById('skill-list').innerHTML = Array.from(groups, ({value, label}) => {
    const rows = skillList.filter(s => skillGroup(s) === value).map(row).join('');
    return rows ? `<div role="group" aria-label="${label}"><div class="skill-heading">${label}</div>${rows}</div>` : '';
  }).join('') ||
    '<div class="skill-empty">Choose <b>New skill</b> to write your first skill.</div>';
  syncSkillSelection();
}

function syncSkillSelection() {
  const session = sessionList.find(s => s.id === currentSession);
  const enabled = new Set(session?.enabled_skills);
  for (const box of document.querySelectorAll('.skill-row input')) {
    if (box.dataset.saving !== currentSession) box.checked = enabled.has(box.value);
  }
}

async function toggleSkill(box) {
  const sid = currentSession;
  if (!sid || box.dataset.saving === sid) return;
  box.dataset.saving = sid;
  try {
    // A second click during the request must win, even on a slow connection.
    let enabled;
    do {
      enabled = box.checked;
      await api('/api/sessions/' + encodeURIComponent(sid), {
        method: 'POST', body: JSON.stringify({skill: {id: box.value, enabled}}),
      });
    } while (currentSession === sid && box.isConnected && box.checked !== enabled);
  } catch (err) {
    flash('Cannot update skill selection: ' + errText(err));
  } finally {
    if (box.dataset.saving === sid) delete box.dataset.saving;
    if (currentSession === sid) await loadSessions();
  }
}

function skillContext(event, id) {
  event.preventDefault(); event.stopPropagation();
  const row = event.currentTarget;
  row.querySelector('input').focus();
  const box = row.getBoundingClientRect();
  showFileCtx(event.clientX || box.left, event.clientY || box.bottom, [
    ...(skillList.find(s => s.id === id)?.code
      ? [{label: 'Insert code', action: () => insertSkill(id)}] : []),
    {label: 'Edit skill…', action: () => openSkill(id)},
    {label: 'Delete skill…', action: () => deleteSkill(id), danger: true},
  ], 'Skill actions');
}

/** Put a skill's code in a new cell below the current one.
 *
 *  A code cell, run by the user rather than automatically: a snippet is a
 *  starting point that usually needs a path or a column name changed first, and
 *  running it unedited would just produce a NameError. */
async function insertSkill(sid) {
  const s = skillList.find(x => x.id === sid);
  if (!s) return;
  if (!activeTab() || activeTab().kind !== 'notebook') {
    flash('Open a notebook to add a skill to it.');
    return;
  }
  if (!s.code) {
    flash(`"${s.name}" has no code block — use Edit to add one.`);
    return;
  }
  const cell = await addCell('code', selected);
  if (!cell) return;
  const ed = document.getElementById('ed-' + cell.id);
  if (ed) {
    ed.value = s.code;
    autosize(ed);
    ed.focus();
  }
  // Saved so the cell survives a reload even if the user runs nothing: addCell
  // created an empty cell server-side, and the code so far is only in the DOM.
  await saveCell(cell.id);
  flash(`Added "${s.name}" — edit it, then ⇧⏎ to run`);
}

function updateSkillScope() {
  document.getElementById('skill-inline-option').hidden =
    document.getElementById('skill-scope').value === 'project';
}

function openSkill(sid) {
  const s = sid ? skillList.find(x => x.id === sid) : null;
  if (sid && !s) { flash('This skill is no longer available.'); return; }
  editingSkill = s ? s.id : null;
  document.getElementById('skill-title').textContent =
    s ? `Edit skill · ${s.name}` : 'New skill';
  document.getElementById('skill-name').value = s ? s.name : '';
  document.getElementById('skill-desc').value = s ? s.description : '';
  document.getElementById('skill-scope').value = skillGroup(s);
  document.getElementById('skill-inline').checked = s?.scope === 'agents-inline';
  updateSkillScope();
  document.getElementById('skill-body').value = s ? s.body : '';
  // Nothing to delete when it doesn't exist yet.
  document.getElementById('skill-del').style.display = s ? '' : 'none';
  previewSkillId();
  document.getElementById('skill-back').classList.add('on');
  setTimeout(() => {
    const el = document.getElementById(s ? 'skill-body' : 'skill-name');
    el.focus();
    // Focusing puts the caret at the end, which scrolls a long body past the
    // "when to use it" note at the top — the part most worth reading first.
    el.setSelectionRange(0, 0);
    el.scrollTop = 0;
  }, 30);
}

function newSkill() {
  openSkill(null);
}

/** Mirror skills.py's _slug, so the name you type shows the /command you'll get.
 *  Duplicated rather than fetched: it's four characters of rule, and a round
 *  trip per keystroke to learn that a space becomes a dash isn't worth it. */
function previewSkillId() {
  const raw = document.getElementById('skill-name').value;
  const slug = raw.trim().toLowerCase().replace(/[^a-z0-9]+/g, '-')
                  .replace(/^-+|-+$/g, '');
  document.getElementById('skill-id-preview').textContent = '/' + (slug || 'name');
}

function closeSkill() {
  document.getElementById('skill-back').classList.remove('on');
  editingSkill = null;
}

async function saveSkill() {
  const name = document.getElementById('skill-name').value.trim();
  if (!name) { flash('A skill needs a name.'); return; }
  const group = document.getElementById('skill-scope').value;
  const body = {
    name,
    description: document.getElementById('skill-desc').value.trim(),
    scope: group === 'agents' && document.getElementById('skill-inline').checked ? 'agents-inline' : group,
    body: document.getElementById('skill-body').value,
  };
  if (editingSkill) body.id = editingSkill;
  try {
    await api('/api/skills', {method: 'POST', body: JSON.stringify(body)});
  } catch (err) { flash('Cannot save the skill: ' + errText(err)); return; }
  closeSkill();
  await Promise.all([loadSkills(), loadSessions()]);
  flash(body.id ? `Saved "${name}"` : `Created "${name}" and enabled it in all sessions.`);
}

async function deleteSkill(sid = editingSkill) {
  if (!sid) return;
  const name = skillList.find(x => x.id === sid)?.name || sid;
  const ok = await askConfirm(`Delete skill "${name}"?`,
    'This permanently deletes the skill folder and removes the skill from every session. ' +
    'To turn it off only in this session, uncheck it instead.', 'Delete');
  if (!ok) return;
  try {
    await api('/api/skills/' + encodeURIComponent(sid), {method: 'DELETE'});
  } catch (err) { flash('Cannot delete: ' + errText(err)); return; }
  if (editingSkill === sid) closeSkill();
  await loadSkills();
  flash(`Deleted "${name}"`);
}

/* ---------- Sessions ----------
 * A session is a named group of tabs with a root directory — a way to keep
 * separate projects off the same page. Switching is a *view* change: the server
 * keeps every session's documents open and its kernels running, so a training
 * run in one session survives you working in another, and you come back to a
 * live kernel rather than a cold one.
 *
 * That's why the row shows what's live elsewhere. Nothing else in the UI would
 * tell you a kernel is still burning CPU in a session you can't see.
 */
let sessionList = [];

function organizedSessionRoot() {
  const session = sessionList.find(s => s.id === currentSession);
  return session && session.organization !== 'free' ? session.root : null;
}
// Local, unsaved view state while this window visits another workspace. Files
// remain shared on disk; this cache is only tabs, caret/folds/scroll and dirty
// editor buffers belonging to this browser window.
const workspaceViews = new Map();

function stashWorkspace() {
  stashActive();
  if (currentSession) workspaceViews.set(currentSession, {
    tabs, active, activeTerm, root: fileState.path,
  });
}

function workspaceTabEntries(path) {
  const found = tabs.filter(t => t.path === path)
    .map(t => ({sid: currentSession, tab: t, visible: true}));
  for (const [sid, view] of workspaceViews) {
    if (sid === currentSession) continue;
    for (const t of view.tabs || []) {
      if (t.path === path) found.push({sid, tab: t, visible: false});
    }
  }
  return found;
}

function forgetWorkspace(sid) {
  workspaceViews.delete(sid);
  syncPdfViewers();
  clearTimeout(rootTimers.get(sid));
  rootTimers.delete(sid);
  clearTimeout(activeTimers.get(sid));
  activeTimers.delete(sid);
}

/* Kernel status fires on every idle/busy transition, i.e. once per cell run.
 * Coalesce, so a loop of quick cells doesn't mean a request per cell. */
let countTimer = null;

function refreshSessionCounts() {
  if (countTimer) return;
  countTimer = setTimeout(() => { countTimer = null; loadSessions(); }, 400);
}

async function loadSessions() {
  const requested = currentSession;
  try {
    const data = await api('/api/sessions');
    // A sessions_changed event can leave an older request in flight while the
    // user switches. Never let that response pull this window back.
    if (currentSession !== requested) return false;
    const serverMoved = !!requested && data.current !== requested;
    sessionList = data.sessions || [];
    setCurrentSession(data.current);
    renderSessions();
    syncSkillSelection();
    return serverMoved;
  } catch (err) { sessionList = []; }
  renderSessions();
  return false;
}

function renderSessions() {
  const cur = sessionList.find(s => s.current);
  document.title = cur?.name || 'GusNotebook';
  document.querySelector('#sessions .strip-head').title = cur ? `Current session: ${cur.name}` : 'Sessions';
  document.getElementById('session-list').innerHTML = sessionList.map(s => {
    const status = `${s.tabs.length} tabs · ${s.kernels || 0} kernels · ${s.terminals_live || 0} terminals`;
    const instructions = s.instructions ? ' · Agent instructions set' : '';
    const restrictions = hasRestrictions(s.restrictions) ? ' · Restrictions set' : '';
    return `
    <div role="button" tabindex="0" class="session-row ${s.current ? 'current' : ''}"
         data-session="${escapeAttr(s.id)}" aria-current="${s.current ? 'true' : 'false'}"
         onclick="switchSession(this.dataset.session)"
         ondblclick="openSessionInstr(this.dataset.session, event)"
         oncontextmenu="sessionContext(event, this.dataset.session)"
         title="${escapeAttr(s.root)}&#10;${escapeAttr(status + instructions + restrictions)}&#10;Right-click for actions; F2 to edit.">
      <span class="nm">${escapeHtml(s.name)}</span>
      <button class="session-action pop" aria-label="Open session in new window" title="Open session in new window"
              onclick="openSessionWindow(this.closest('.session-row').dataset.session, event)">${icon('external')}</button>
      <button class="session-action artifacts ${s.artifacts ? 'set' : ''}" aria-label="Set artifacts directory" aria-haspopup="dialog"
              title="Artifacts directory${s.artifacts ? '' : ' · Session folder'}&#10;${escapeAttr(s.artifacts || s.root)}"
              onclick="openSessionInstr(this.closest('.session-row').dataset.session, event, true)">${icon(s.artifacts ? 'folderOpen' : 'folder')}</button>
      <button class="session-action note ${instructions || restrictions ? 'set' : ''}" aria-label="Edit session"
              title="Edit session${escapeAttr(instructions + restrictions)}"
              onclick="openSessionInstr(this.closest('.session-row').dataset.session, event)">${icon('edit')}</button>
      <button class="session-action x" aria-label="Close session" title="Close session"
              onclick="deleteSession(this.closest('.session-row').dataset.session, event)">${icon('close')}</button>
    </div>`;
  }).join('') || '<div class="files-msg">No sessions</div>';
}

function sessionContext(event, id) {
  event.preventDefault(); event.stopPropagation();
  const row = event.currentTarget;
  row.focus();
  const box = row.getBoundingClientRect();
  showFileCtx(event.clientX || box.left, event.clientY || box.bottom, [
    {label: 'Edit session…', action: () => openSessionInstr(id)},
    {label: 'Set artifacts directory…', action: () => openSessionInstr(id, null, true)},
    {label: 'Open in new window', action: () => openSessionWindow(id)},
    {label: 'Close session…', action: () => deleteSession(id), danger: true},
  ], 'Session actions');
}

async function switchSession(sid) {
  if (sid === currentSession) return;
  clearMarkupFocus();
  stashWorkspace();                  // don't lose an unsaved text edit
  const previous = currentSession;
  setCurrentSession(sid);
  try {
    await api('/api/sessions/' + encodeURIComponent(sid),
              {method: 'POST', body: JSON.stringify({switch: true})});
  } catch (err) {
    workspaceViews.delete(previous);
    setCurrentSession(previous);
    flash('Cannot switch session: ' + errText(err));
    return;
  }
  await reloadWorkspace();
}

function openSessionWindow(sid, ev) {
  if (ev) ev.stopPropagation();
  const url = new URL(location.href);
  url.searchParams.set('session', sid);
  window.open(url.toString(), '_blank', 'noopener');
}

/** Repaint tabs, terminals and the file tree for whatever session is current.
 *
 *  Local tab state is dropped and rebuilt from the server rather than filtered
 *  in place: the server is what knows which documents belong to the session, and
 *  a stale local tab would point at a document this session doesn't own. */
async function reloadWorkspace() {
  const cached = workspaceViews.get(currentSession) || null;
  workspaceViews.delete(currentSession);
  for (const t of terms) {
    t.commandPanel?.stop();
    try { t.ws && t.ws.close(); } catch (e) {}
    try { t.term.dispose(); } catch (e) {}
    if (t.host) t.host.remove();
  }
  terms = [];
  activeTerm = null;
  renderTermTabs();
  tabs = [];
  active = null;
  cells = [];
  fileState.path = null;
  let info = {};
  try { info = await api('/api/tabs'); } catch (err) { info = {}; }
  await loadSessions();
  const cachedTabs = new Map((cached ? cached.tabs : []).map(t => [t.path, t]));
  for (const t of (info.tabs || [])) {
    await openFile(t.path, {restore: true, quiet: true, cached: cachedTabs.get(t.path)});
  }
  const target = (cached && tab(cached.active))
    ? cached.active
    : (info.active && tab(info.active) ? info.active : (tabs[0] && tabs[0].path));
  if (target) switchTab(target, false);
  // An empty session paints nothing on its own — openFile() is what normally
  // repaints, and it never ran.
  if (!tabs.length) { renderTabs(); showActive(); }
  await browse((cached && cached.root) || info.browser_path || info.session_root || null);
  await bootTerminals();
  if (cached && findTerm(cached.activeTerm)) focusTerm(cached.activeTerm);
}

function newSession(ev) {
  ev?.stopPropagation();
  openSessionInstr(null);
}

async function deleteSession(sid, ev) {
  if (ev) ev.stopPropagation();
  const s = sessionList.find(x => x.id === sid);
  // Deleting is the one destructive path — it shuts kernels and PTYs down,
  // because a session you can't see must not leave them running unreachably.
  const live = s ? (s.kernels || 0) + (s.terminals_live || 0) : 0;
  const warn = live ? `${live} live kernel/terminal(s) will stop. ` : '';
  const ok = await askConfirm(`Close session "${s ? s.name : sid}"?`,
                              warn + 'Its tabs close; the files stay on disk.',
                              'Close session');
  if (!ok) return;
  let result;
  try {
    result = await api('/api/sessions/' + encodeURIComponent(sid), {method: 'DELETE'});
  } catch (err) { flash('Cannot close the session: ' + errText(err)); return; }
  forgetWorkspace(sid);
  if (sid === currentSession) {
    setCurrentSession(result.current);
    await reloadWorkspace();
  } else {
    await loadSessions();
  }
}

let editingSession = null;
const sessionField = key => document.getElementById('sinstr-' + key);
const folderFields = [...sessionField('folders').querySelectorAll('input')];

function artifactFolderPreview(selected) {
  if (!selected) return sessionField('root').value.trim();
  if (selected === editingSession?.artifacts) return selected;
  const base = selected.replace(/\/+$/, '');
  const title = sessionField('name').value.trim().normalize()
    .replace(/[/:\\\p{C}]/gu, '-').replace(/^[ .-]+|[ .-]+$/g, '') || 'Session';
  return base.split('/').pop().normalize().toLowerCase() === title.toLowerCase()
    ? base : base + '/' + title;
}

function updateSessionLayout() {
  const mode = sessionField('organization').value;
  const custom = mode === 'custom';
  sessionField('folders').hidden = !custom;
  for (const input of folderFields) input.disabled = !custom;
  const names = folderFields.map(input => custom ? input.value.trim() : input.dataset.folder);
  sessionField('help').textContent = mode === 'free'
    ? 'Keep your current layout. Leave Git settings unchanged.'
    : 'Create folders as needed and ignore generated files in Git. Existing files stay in place.';
  const customBase = sessionField('artifacts').value.trim();
  sessionField('artifacts-reset').hidden = !customBase;
  const outputs = names.slice(1).map(name => name + '/').join('  ·  ');
  const destination = artifactFolderPreview(customBase);
  sessionField('preview').textContent = (customBase ? destination : 'In the session folder') + ' · ' + outputs;
  sessionField('preview').title = destination;
  sessionField('reuse').hidden = sessionField('writes').value !== 'on';
}

function openSessionInstr(sid, ev, outputsOnly = false) {
  ev?.stopPropagation();
  const session = sid ? sessionList.find(s => s.id === sid) :
    {name:'', root:fileState.path || '', organization:'standard'};
  if (!session) return;
  editingSession = session;
  sessionField('title').textContent = outputsOnly ? 'Artifacts · ' + session.name : sid ? 'Edit session' : 'New session';
  sessionField('basics').hidden = outputsOnly;
  sessionField('name').value = session.name;
  sessionField('root').value = session.root;
  sessionField('text').value = session.instructions || '';
  sessionField('artifacts').value = session.artifacts || '';
  sessionField('writes').value = session.allow_dataset_writes ? 'on' : 'off';
  sessionField('organization').value = session.organization || 'free';
  for (const input of folderFields) input.value = session.folders?.[input.dataset.folder] || input.dataset.folder;
  sessionField('error').hidden = true;
  sessionField('save').disabled = false;
  sessionField('save').textContent = sid ? 'Save' : 'Create session';
  updateSessionLayout();
  sessionField('back').classList.add('on');
  syncModals();
  const focus = sessionField(outputsOnly ? 'artifacts' : 'name');
  focus.focus();
  focus.select();
}

async function createArtifactsFolder(directory, name) {
  const result = await api('/api/files/new', {method: 'POST', body: JSON.stringify({
    kind: 'dir', purpose: 'artifacts', directory, name,
    allow_dataset_writes: sessionField('writes').value === 'on',
  })});
  if (fileState.path === directory) refreshFiles();
  return result;
}

for (const key of ['root', 'artifacts']) {
  sessionField(key + '-pick').onclick = async () => {
    const field = sessionField(key);
    const path = await openDirPicker(field.value || sessionField('root').value,
      {mode:'directory', title:key === 'root' ? 'Choose session folder' : 'Choose artifacts directory',
       createFolder:key === 'artifacts' ? createArtifactsFolder : null});
    if (path) field.value = path;
    updateSessionLayout();
    field.focus();
  };
}
sessionField('form').oninput = updateSessionLayout;
sessionField('artifacts-reset').onclick = () => {
  sessionField('artifacts').value = '';
  updateSessionLayout();
  sessionField('artifacts').focus();
};

function closeSessionInstr() {
  sessionField('back').classList.remove('on');
  editingSession = null;
  syncModals();
}

sessionField('form').onsubmit = async event => {
  event.preventDefault();
  const session = editingSession;
  const save = sessionField('save');
  if (!session || save.disabled) return;
  const creating = !session.id;
  const changes = {
    artifacts:sessionField('artifacts').value.trim(),
    allow_dataset_writes:sessionField('writes').value === 'on',
  };
  if (!sessionField('basics').hidden) {
    Object.assign(changes, {
      name:sessionField('name').value.trim(), root:sessionField('root').value.trim(),
      instructions:sessionField('text').value.trim(), organization:sessionField('organization').value,
    });
    if (changes.organization === 'custom') {
      changes.folders = Object.fromEntries(folderFields.map(input => [input.dataset.folder, input.value.trim()]));
    }
  }
  if (!creating) {
    for (const key of Object.keys(changes)) {
      if (JSON.stringify(changes[key]) === JSON.stringify(session[key])) delete changes[key];
    }
    if (!Object.keys(changes).length) return closeSessionInstr();
  }
  save.disabled = true;
  const previous = currentSession;
  if (creating) stashWorkspace();
  try {
    const path = creating ? '/api/sessions' : '/api/sessions/' + encodeURIComponent(session.id);
    const result = await api(path, {method:'POST', body:JSON.stringify(changes)});
    if (editingSession === session) closeSessionInstr();
    if (creating) {
      setCurrentSession(result.id);
      await reloadWorkspace();
    } else {
      if (changes.root) {
        if (result.id === currentSession) await browse(result.root);
        else if (workspaceViews.has(result.id)) workspaceViews.get(result.id).root = result.root;
      }
      await loadSessions();
    }
  } catch (err) {
    if (creating) workspaceViews.delete(previous);
    save.disabled = false;
    const error = sessionField('error');
    error.hidden = false;
    error.textContent = errText(err);
    error.scrollIntoView({block:'nearest'});
  }
};

/** First paint. Restores whatever the server still has open, so a browser
 *  reload doesn't collapse a set of tabs back to one. */
async function boot() {
  let open = [];
  let primary = null;
  let root = null;
  let savedActive = null;
  try {
    const t = await api('/api/tabs');
    open = t.tabs || [];
    primary = t.primary;
    root = t.browser_path || t.session_root;
    savedActive = t.active;
  } catch (err) { /* fall back to the single default notebook below */ }

  // Only when the server offered nothing at all. An empty session is a real
  // state — a new one starts with no tabs — and shouldn't summon the primary
  // notebook into it.
  if (!open.length && !root) open = [{path: primary, kind: 'notebook'}];

  // Before browse(), which records the browsed directory onto whatever
  // currentSession says — null until this has loaded.
  await loadSessions();

  for (const t of open) await openFile(t.path, {restore: true, quiet: true});
  const target = savedActive && tab(savedActive)
    ? savedActive : (primary && tab(primary) ? primary : (tabs[0] && tabs[0].path));
  if (target) switchTab(target, false);
  else { renderTabs(); showActive(); }
  await browse(root);  // the session's root, or the notebook's own directory
  syncHiddenFilesButton();
  await loadSessions();   // refetch: opening those tabs changed the counts
  await loadSkills();
  booted = true;       // anything waiting on first paint can watch this
  window.dispatchEvent(new Event('workspace-ready'));
}

let booted = false;
boot();
