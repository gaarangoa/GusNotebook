/* load(), the SSE stream, and the document-level keys.
 *
 * The one file that reaches into nearly every other, because a server event
 * can touch any part of the page. Kept separate for exactly that reason: it's
 * where to look when something repaints and you don't know why. */

// ---------- Load + live events ----------
let notebookLoadRevision = 0;
/** Reload the active notebook tab's cells from the server. */
async function load(force = false) {
  if (!isNotebookTab() || !active) return;
  const key = active;
  const revision = ++notebookLoadRevision;
  const data = await api('/api/notebook' + nbq(force ? {force: '1'} : undefined));
  if (key !== active || revision !== notebookLoadRevision) return;

  const t = activeTab();
  // A reload during execution reads the last completed outputs from disk. Keep
  // the live SSE state already held in this page only while the server still
  // reports that cell as running; otherwise a missed SSE completion would leave
  // the spinner stranded forever.
  const live = new Map(cells.filter(c => c._running).map(c => [c.id, c]));
  const running = data.running_cells || {};
  cells = data.cells.map(c => {
    const draft = notebookDrafts(t).get(c.id);
    if (draft) c.source = draft.source;
    const previous = live.get(c.id);
    return previous && Object.prototype.hasOwnProperty.call(running, c.id)
      ? {...c, outputs: previous.outputs, _running: true}
      : {...c, _running: Object.prototype.hasOwnProperty.call(running, c.id)};
  });
  if (t) {
    t.format = data.format || 'ipynb';
    t.editorVersion = data.editor_version;
    t.cells = cells;
    restoreNotebookView(t);
    codeOpen = t.codeOpen || codeOpen;
    outsHidden = t.outsHidden || outsHidden;
    headingsCollapsed = t.headingsCollapsed || headingsCollapsed;
    if (data.kernel_python) t.python = data.kernel_python;
    if (data.kernel_status) t.status = data.kernel_status;
  }
  if (data.kernel_status) setKernelStatus(data.kernel_status);
  refreshVenvBtn();

  // Preserve the caret if the user is mid-edit when a reload lands. With
  // CodeMirror the focused element is its own content div, not `#ed-<id>`, so
  // the id comes from the enclosing host — otherwise every reload during typing
  // would silently drop the caret.
  const focused = document.activeElement;
  const holder = focused && focused.closest
    ? focused.closest('.editor, .ed-host') : null;
  const focusId = holder
    ? (holder.dataset.cell || holder.id.slice(3)) : null;
  const caret = focusId ? [holder.selectionStart, holder.selectionEnd] : null;
  const requestedFocus = pendingCellFocus;
  if (requestedFocus && cells.some(c => c.id === requestedFocus.id)) {
    selected = requestedFocus.id;
  }

  render();

  if (applyPendingCellFocus(false)) {
    return;
  }

  if (focusId) {
    const ed = document.getElementById('ed-' + focusId);
    if (ed) {
      ed.focus();
      try { ed.setSelectionRange(caret[0], caret[1]); } catch (e) {}
    }
  }
}

async function reloadNotebookFromDisk() {
  const t = activeTab();
  if (!t || t.kind !== 'notebook') return;
  if (unsaved.size || t.gspyEditor?.dirty) {
    const ok = await askConfirm(`${t.name} has unsaved cell edits.`,
      'Reloading keeps the notebook on disk and discards edits not saved from this browser.',
      'Reload');
    if (!ok) return;
    await Promise.allSettled([...notebookDrafts(t).values()].map(d => d.promise).filter(Boolean));
    unsaved.clear();

  }
  if (t.gspyEditor) {
    clearTimeout(t.gspyEditor.timer);
    if (t.gspyEditor.saving) await t.gspyEditor.saving.catch(() => {});
    t.gspyEditor.dirty = false; t.gspyEditor.base = null;
  }
  try {
    await load(true);
    flash(`${t.name} reloaded from disk`);
  } catch (err) {
    flash('Reload failed: ' + errText(err));
  }
}

const es = new EventSource(BASE + '/events');
let eventConnected = false;
es.onopen = () => {
  if (eventConnected) {
    window.Connectors?.refresh();
    window.EnvironmentCatalog?.refresh();
    load().catch(err => flash(errText(err)));
    loadSessions();
    reconcileRunWaiters();
    restoreClaudeReadiness().catch(() => {});
  }
  eventConnected = true;
};
es.onerror = () => {
  if (typeof runContexts !== 'undefined' && runContexts.size) {
    setTimeout(reconcileRunWaiters, 1000);
  }
};
es.onmessage = (e) => {
  const msg = JSON.parse(e.data);
  if (msg.type === 'environments_changed') { window.EnvironmentCatalog?.refresh(); return; }
  if (msg.type === 'agent_ready') {
    if (msg.session === currentSession) markClaudeReady(findTerm(msg.terminal));
    return;
  }
  if (msg.type === 'agent_chat' || msg.type === 'agent_finished') {
    if (msg.session === currentSession) window.AgentChat?.activity(msg);
    if (msg.type === 'agent_chat') return;
  }
  if (msg.type === 'comment_started' || msg.type === 'agent_finished') {
    window.SelectionComments?.agentEvent(msg);
    return;
  }
  if (msg.type === 'project_opened') {
    if (msg.session === currentSession) window.ProjectWorkspace?.openProject(msg.project_id, msg.terminal);
    return;
  }
  if (msg.type === 'project_changed') { window.ProjectWorkspace?.changed(msg.project_id); return; }
  if (msg.type === 'cell_history_changed') {
    updateCellHistorySummary(msg.notebook, msg.cell_id, msg.summary);
    return;
  }
  if (msg.type === 'cell_history_warning') {
    flash('History link could not be recorded: ' + msg.error);
    return;
  }
  if (msg.type === 'resync') {
    window.Connectors?.refresh();
    load().catch(err => flash(errText(err)));
    loadSessions();
    reconcileRunWaiters();
    return;
  }
  if (msg.type === 'notebook_read_error') {
    flash(msg.error);
    return;
  }
  if (msg.type === 'files_renamed') {
    for (const [before, after] of Object.entries(msg.paths)) {
      for (const entry of workspaceTabEntries(before)) {
        entry.tab.path = after;
        entry.tab.name = after.split('/').pop();
        entry.tab.previewUrl = null;
        if (entry.visible && active === before) active = after;
      }
      for (const view of workspaceViews.values()) {
        if (view.active === before) view.active = after;
      }
    }
    renderTabs();
    showActive();
    loadSessions();
    return;
  }


  // Every event names the notebook it came from. Record it on that tab, but
  // only touch the DOM when it's the tab on screen.
  // Another window explicitly closed this terminal or resumed it elsewhere.
  if (msg.type === 'terminal_removed') {
    window.SelectionComments?.agentEvent(msg);
    if (detachTerminal(msg.terminal)) loadSessions();
    return;
  }
  // An agent exited on its own. Keep its tab and scrollback.
  if (msg.type === 'terminal_closed') {
    window.SelectionComments?.agentEvent(msg);
    const s = findTerm(msg.terminal);
    if (s) { s.alive = false; renderTermTabs(); }
    return;
  }
  if (msg.type === 'terminal_opened') return;   // we already have it locally
  if (msg.type === 'terminal_context_changed') {
    const terminal = findTerm(msg.terminal);
    if (terminal) { terminal.project = msg.project; terminal.cwd = msg.cwd; renderTermTabs(); }
    return;
  }
  if (msg.type === 'agent_session_changed') {
    AgentHistory.changed(msg);
    return;
  }
  // Another view (or nb.py) touched the session list — repaint the counts, but
  // don't switch this page's workspace out from under whoever is typing.
  if (msg.type === 'sessions_changed') {
    const before = currentSession;
    loadSessions().then(serverMoved => {
      // Another window may have closed the workspace shown here. The server
      // falls the request back to a surviving one; follow that change with a
      // complete repaint instead of leaving deleted tabs on screen.
      if (serverMoved && before && currentSession !== before) {
        forgetWorkspace(before);
        reloadWorkspace();
      }
    });
    return;
  }
  // A skill can be added by editing the markdown outside the app, so the list
  // follows the server rather than only what this page did.
  if (msg.type === 'skills_changed') { loadSkills(); return; }
  if (msg.type === 'document_data_changed') {
    if (msg.session === currentSession && msg.path === active) window.DocumentData?.sync();
    return;
  }
  if (msg.type === 'connectors_changed') { window.Connectors?.refresh(); return; }
  if (msg.type === 'text_external_changed') {
    const changed = tab(msg.path);
    if (changed && changed.kind === 'text') markTextExternalConflict(changed);
    if (typeof workspaceTabEntries === 'function') {
      for (const entry of workspaceTabEntries(msg.path)) {
        if (!entry.visible && entry.tab.kind === 'text' && entry.tab.dirty) {
          entry.tab.externalConflict = true;
        }
      }
    }
    return;
  }
  // An agent replaced the exact HTML/SVG range selected in the visual editor.
  // The server already saved it; repaint from that authoritative text without
  // marking the tab dirty or exposing the iframe's DOM to the parent page.
  if (msg.type === 'markup_changed') {
    const entries = typeof workspaceTabEntries === 'function'
      ? workspaceTabEntries(msg.path)
      : (tab(msg.path) ? [{sid: currentSession, tab: tab(msg.path), visible: true}] : []);
    for (const entry of entries) {
      const visual = entry.tab;
      if (!isMarkupTab(visual)) continue;
      // The agent in one workspace saved shared disk state. Never replace an
      // unsaved buffer held by another workspace; flag it like any other
      // out-of-band write and let the user choose reload or keep editing.
      if (visual.dirty && msg.session && entry.sid !== msg.session) {
        visual.externalConflict = true;
        if (entry.visible) markTextExternalConflict(visual);
        continue;
      }
      visual.text = msg.text;
      window.SelectionComments?.replaced(visual, msg.selection_id);
      visual.diskVersion = msg.disk_version;
      visual.editRevision = (visual.editRevision || 0) + 1;
      visual.dirty = false;
      visual.externalConflict = false;
      if (entry.visible && msg.path === active) {
        document.getElementById('text-editor').value = msg.text;
        document.getElementById('text-status').textContent = 'saved by agent';
        renderMarkupEditor();
      }
    }
    renderTabs();
    return;
  }

  const t = msg.notebook ? tab(msg.notebook) : null;
  if (gspyExecutionEvent(msg, t)) return;
  if (msg.notebook && typeof workspaceTabEntries === 'function') {
    for (const entry of workspaceTabEntries(msg.notebook)) {
      if (entry.visible || entry.tab.kind !== 'notebook') continue;
      const background = entry.tab;
      if (msg.type === 'kernel_status') {
        background.status = msg.status;
        if (msg.python) background.python = msg.python;
      }
      const cell = (background.cells || []).find(c => c.id === msg.cell_id);
      if (msg.type === 'cell_running' && cell) {
        cell.outputs = [];
        cell._running = true;
      } else if (msg.type === 'cell_output' && cell) {
        cell.outputs = msg.outputs;
        cell._running = true;
      } else if (msg.type === 'cell_done' && cell) {
        cell.outputs = msg.outputs;
        cell.execution_count = msg.execution_count;
        cell._running = false;
      }
    }
  }
  if (t && msg.type === 'kernel_status') {
    t.status = msg.status;
    if (msg.python) t.python = msg.python;
    if (msg.notebook === active) refreshVenvBtn();
  }
  // A kernel started or died, here or in another session — the "2k live" counts
  // are the only place that's visible, so keep them honest.
  if (msg.type === 'kernel_status') refreshSessionCounts();

  // Record cell execution before the inactive-tab return: switching away and
  // back during a run must still render its spinner and animated gutter. Also
  // wake runCell's promise here, regardless of which notebook is visible.
  const eventCell = t && t.cells
    ? t.cells.find(c => c.id === msg.cell_id)
    : null;
  if (msg.type === 'cell_running' && eventCell) {
    eventCell.outputs = [];
    eventCell._running = true;
  } else if (msg.type === 'cell_output' && eventCell) {
    eventCell.outputs = msg.outputs;
    eventCell._running = true;
  } else if (msg.type === 'cell_done' && eventCell) {
    eventCell.outputs = msg.outputs;
    eventCell.execution_count = msg.execution_count;
    eventCell._running = false;
  }
  if (msg.type === 'cell_done' && msg.run_id) {
    const finish = runWaiters.get(msg.run_id);
    if (finish) finish(msg);
    if (activeRuns.get(msg.notebook) === msg.run_id) activeRuns.delete(msg.notebook);
  }

  // For inactive tabs, keep the stashed cells[] up to date so switching back
  // shows the correct output without needing a load(). DOM events are skipped.
  if (msg.notebook && msg.notebook !== active) {
    return;
  }

  if (msg.type === 'kernel_status') {
    setKernelStatus(msg.status);
  } else if (msg.type === 'cell_output') {
    if (msg.kernel_status) setKernelStatus(msg.kernel_status);
    const c = getCell(msg.cell_id);
    if (c) { c.outputs = msg.outputs; c._running = true; }
    setCellRunning(msg.cell_id, true);
    const el = document.getElementById('out-' + msg.cell_id);
    if (el) { el.innerHTML = renderCellOutput(c); pinStreams(el); }
    // Keep `cells[]` in step mid-run: the ▾ and the hidden-count are drawn from
    // it, and during a long run this is the only thing that knows there's output.
    syncOutputView(msg.cell_id);
    showRunning(msg.cell_id);
  } else if (msg.type === 'cell_running') {
    const c = getCell(msg.cell_id);
    if (c) { c.outputs = []; c._running = true; }
    setCellRunning(msg.cell_id, true);
    const el = document.getElementById('out-' + msg.cell_id);
    if (el) {
      el.innerHTML = runningStatusHtml();
      showRunning(msg.cell_id);
    }
    const help = document.getElementById('help-' + msg.cell_id);
    if (help) help.innerHTML = '';        // stale advice on a re-run
  } else if (msg.type === 'cell_done') {
    if (msg.kernel_status) setKernelStatus(msg.kernel_status);
    const c = getCell(msg.cell_id);
    if (c) {
      c.outputs = msg.outputs;
      c.execution_count = msg.execution_count;
      c._running = false;
    }
    setCellRunning(msg.cell_id, false);
    const el = document.getElementById('out-' + msg.cell_id);
    if (el) { el.innerHTML = renderOutputs(msg.outputs, msg.cell_id); pinStreams(el); }
    syncOutputView(msg.cell_id);
  } else if (msg.type === 'notebook_changed') {
    // Our own write, coming back to us. Every path that mutates from this page
    // (typing, add, delete, move, undo, the AI cell) reloads locally already,
    // so reloading again here is pure waste — and it isn't cheap: load() +
    // render() rebuilds every cell's DOM and re-measures every editor, which
    // on a long notebook is a visible stall on each typing pause. The echo is
    // what made editing feel frozen.
    if (msg.origin === CLIENT_ID) return;

    // Claude added/edited cells (via nb.py or by editing notebook.ipynb).
    // If the user is parked at the bottom, follow the new cell; otherwise
    // leave their scroll position alone.
    const pane = document.getElementById('notebook-pane');
    const atBottom = pane.scrollHeight - pane.scrollTop - pane.clientHeight < 120;
    load().then(() => {
      if (msg.reason === 'add' && msg.cell_id) scrollToCell(msg.cell_id, 'nearest');
      else if (atBottom) pane.scrollTop = pane.scrollHeight;
    });
  }
};

document.addEventListener('keydown', (e) => {
  // Modal fields own their keys, including multiline input and Enter shortcuts.
  if (document.querySelector('.modal-back.on, dialog[open]') || e.target.closest?.('.terminal-input, #selection-comment')) return;
  if (e.key && e.key.toLowerCase() === 's' && (e.metaKey || e.ctrlKey)) {
    e.preventDefault();
    e.stopPropagation();
    saveActiveDocument();
    return;
  }

  if (e.key === 'Escape' && document.activeElement === document.body) selected = null;
  // ⇧⏎ keeps working when focus sits outside an editor — e.g. we just advanced
  // onto a rendered markdown cell, which has no textarea to focus. Never steal
  // the key from a cell editor (it handles its own) or from the terminal.
  const a = document.activeElement;
  // `.cm-content` as well as `.editor`: with CodeMirror mounted the focused
  // element is CM's own content div, and treating that as unclaimed would run
  // the cell twice — once from CM's keymap and once from here.
  const focusedCell = a && a.closest ? a.closest('.cell') : null;
  const focusedCellId = focusedCell && focusedCell.dataset.id;
  const claimed = a && (a.closest('#terminal-stack') ||
                        a.closest('.gspy-document .ql-editor') ||
                        ((a.classList.contains('editor') || a.closest('.cm-editor')) &&
                         focusedCellId === selected));
  if (e.key === 'Enter' && !claimed && selected && isNotebookTab()) {
    if ((e.ctrlKey || e.metaKey) && !e.shiftKey) {
      e.preventDefault();
      e.stopPropagation();
      runCell(selected, false);
      return;
    }
    if (e.shiftKey) {
      e.preventDefault();
      e.stopPropagation();
      runCell(selected, true);
      return;
    }
  }
}, true);

// Closing the browser with unsaved text tabs shouldn't lose the edit silently.
window.addEventListener('beforeunload', (e) => {
  stashActive();
  if (tabs.some(t => t.dirty) || [...workspaceViews.values()].some(w => w.tabs.some(t => t.dirty))) { e.preventDefault(); e.returnValue = ''; }
});
