/* Browse native agent conversations around the folder shown in Files. */
window.AgentHistory = (() => {
  const el = name => document.getElementById('agent-history-' + name);
  let folder, workspace, serial = 0, next = null, timer, opener, busy = false, selected = null;
  const isOpen = () => el('back').classList.contains('on');
  const error = message => { el('error').textContent = message; el('error').hidden = !message; };
  const date = seconds => seconds ? new Date(seconds * 1000).toLocaleString() : 'Date unavailable';
  const providerName = row => row.provider === 'codex' ? 'Codex' : row.provider === 'claude' ? 'Claude' : row.provider;
  const folderName = path => path.slice(path.lastIndexOf('/') + 1) || '/';
  let activeFolder = null;
  let chosenDepth = null;
  const folderDepth = path => chosenDepth ?? (path === folder ? '0' : 'all');
  const tree = el('tree') && new AgentSessionFolderTree(el('tree'), selectFolder);

  function selectFolder(path) {
    activeFolder = path;
    return refresh();
  }

  function selectRange() {
    activeFolder = null;
    el('tree')?.replaceChildren();
    refresh();
  }

  function resetScope(path) {
    const scope = el('scope');
    scope.replaceChildren();
    for (const label of ['Folder only', 'Up 1 level', 'Up 2 levels']) {
      const option = new Option(label, String(scope.length));
      option.title = path;
      scope.add(option);
      if (path === '/') break;
      path = path.slice(0, path.lastIndexOf('/')) || '/';
    }
    scope.add(new Option('Whole machine', 'machine'), 0);
    el('children').checked = false;
  }

  function folderTag(row, wholeMachine) {
    const tag = document.createElement('span');
    tag.className = 'agent-history-folder-tag';
    tag.title = row.cwd;
    tag.innerHTML = icon('folder');
    const labels = {'..': '1 level up', '../..': '2 levels up'};
    const relative = wholeMachine ? row.cwd : row.relative_folder;
    const label = Object.hasOwn(labels, relative) ? labels[relative] : '';
    tag.append(label ? label + ' · ' + folderName(row.cwd) : relative);
    return tag;
  }

  function setBusy(value) {
    busy = value;
    el('back').setAttribute('aria-busy', String(value));
    for (const button of el('back').querySelectorAll('[data-agent-action]')) {
      button.disabled = value || button.dataset.disabled === 'true';
    }
  }

  function configure(button, disabled, title, action) {
    button.dataset.agentAction = 'true';
    button.dataset.disabled = String(disabled);
    button.disabled = busy || disabled;
    button.title = title;
    button.onclick = action;
  }

  function updateTermLabels(change) {
    if (!change.title) return;
    for (const terminal of terms) {
      if (change.terminals?.includes(terminal.id) ||
          (terminal.kind === change.provider && terminal.agent_session === change.id)) {
        terminal.agent_session = change.id;
        terminal.label = change.title.slice(0, 60);
      }
    }
    renderTermTabs();
  }

  function close() {
    ++serial;
    clearTimeout(timer);
    el('back').classList.remove('on');
    syncModals();
    opener?.focus();
  }

  async function open() {
    if (!fileState.path) { flash('Choose a folder in Files first.'); return; }
    opener = document.activeElement;
    if (folder !== fileState.path) {
      el('tree')?.replaceChildren();
      el('query').value = '';
      el('provider').value = '';
      resetScope(fileState.path);
    }
    folder = fileState.path;
    activeFolder = folder;
    chosenDepth = null;
    el('scope').value = 'machine';
    workspace = currentSession;
    el('back').classList.add('on');
    syncModals();
    back();
    el('query').focus();
    await refresh();
  }

  function back() {
    ++serial;
    selected = null;
    el('folder').textContent = folder;
    el('catalog').hidden = false;
    el('detail').hidden = true;
    error('');
  }

  async function resume(row) {
    if (busy || workspace !== currentSession) return;
    setBusy(true);
    error('');
    try {
      const t = await openTerminal(row.cwd, row.provider, null, row.id);
      if (t) { close(); focusTerm(t.id); }
    } catch (err) {
      error('Cannot resume: ' + errText(err));
    } finally {
      setBusy(false);
    }
  }

  async function rename(row) {
    if (busy || workspace !== currentSession) return;
    setBusy(true);
    error('');
    try {
      const answer = askName('Rename agent session', row.title, 'Saved title in ' + providerName(row) + ' · up to 180 characters', 'Save');
      document.getElementById('ask-input').select();
      const title = await answer;
      if (title === null || workspace !== currentSession) return;
      const data = await api('/api/agent-sessions', {method:'PATCH', body:JSON.stringify({
        folder:row.cwd, provider:row.provider, id:row.id, title,
      })});
      updateTermLabels(data);
      if (!isOpen() || workspace !== currentSession) return;
      if (selected?.id === row.id && selected.provider === row.provider) await preview(data.session);
      else await refresh();
    } catch (err) {
      error('Cannot rename: ' + errText(err));
    } finally { setBusy(false); }
  }

  async function remove(row) {
    if (busy || workspace !== currentSession) return;
    setBusy(true);
    error('');
    try {
      const confirmed = await askConfirm('Delete “' + row.title + '”?',
        'Permanently deletes the ' + providerName(row) + ' conversation for ' + row.cwd + ' and its subagent history. Your notebooks and project files are kept.', 'Delete session');
      if (!confirmed || workspace !== currentSession) return;
      await api('/api/agent-sessions', {method:'DELETE', body:JSON.stringify({
        folder:row.cwd, provider:row.provider, id:row.id,
      })});
      if (!isOpen() || workspace !== currentSession) return;
      back();
      await refresh();
    } catch (err) {
      error('Cannot delete: ' + errText(err));
    } finally { setBusy(false); }
  }

  function detailsActions(row) {
    configure(el('resume'), !row.available, row.available ? 'Continue this saved conversation' : `${providerName(row)} CLI is not installed on this computer`, () => resume(row));
    configure(el('rename'), !row.manageable, row.manageable ? 'Rename this saved conversation' : 'Install Codex CLI to rename its sessions', () => rename(row));
    configure(el('delete'), !row.manageable || row.running, row.running ? 'Close the running agent terminal before deleting this conversation' : 'Delete this saved conversation', () => remove(row));
  }

  async function preview(row) {
    clearTimeout(timer);
    const request = ++serial;
    selected = row;
    el('folder').textContent = row.cwd;
    el('catalog').hidden = true;
    el('detail').hidden = false;
    el('conversation-title').textContent = row.title;
    el('conversation-meta').textContent = `${providerName(row)} · ${date(row.updated)} · ${row.id}`;
    el('preview-help').textContent = 'Loading conversation…';
    el('messages').replaceChildren();
    detailsActions(row);
    error('');
    const query = new URLSearchParams({folder: row.cwd, provider: row.provider, id: row.id});
    try {
      const data = await api('/api/agent-sessions/preview?' + query);
      if (request !== serial || !isOpen() || workspace !== currentSession) return;
      selected = data.session;
      detailsActions(selected);
      el('preview-help').textContent = data.truncated
        ? 'Recent conversation excerpt. Resume loads the saved session in its agent. Tool output and images are omitted from this preview.'
        : 'Conversation text. Tool output and images are omitted from this preview.';
      for (const message of data.messages) {
        const section = document.createElement('section');
        section.className = 'agent-history-message';
        const heading = document.createElement('strong');
        heading.textContent = message.role === 'user' ? 'You' : providerName(row);
        const content = document.createElement('pre');
        content.textContent = message.text + (message.truncated ? '\n[… shortened for preview]' : '');
        section.append(heading, content);
        el('messages').append(section);
      }
      if (!data.messages.length) el('messages').textContent = 'No conversation text in the available excerpt. Resume to view the session in its agent.';
    } catch (err) {
      if (request === serial) { el('preview-help').textContent = ''; error(errText(err)); }
    }
  }

  async function refresh(append = false) {
    clearTimeout(timer);
    const request = ++serial;
    const scope = el('scope');
    const wholeMachine = scope.value === 'machine';
    const outerFolder = wholeMachine ? '/' : scope.selectedOptions[0].title;
    const overviewLabel = wholeMachine ? 'All sessions' : 'Nearby sessions';
    el('overview-subfolders').hidden = wholeMachine || !!activeFolder;
    el('branch-subfolders').hidden = !activeFolder;
    el('children-label').textContent = 'Include subfolders of ' + folderName(outerFolder);
    el('children-label').title = outerFolder;
    const depth = folderDepth(activeFolder);
    el('depth').value = depth;
    if (tree) {
      el('overview').setAttribute('aria-pressed', String(!activeFolder));
      el('overview').innerHTML = icon('history') + overviewLabel;
      el('list-title').textContent = activeFolder ? folderName(activeFolder) : overviewLabel;
      el('list-title').title = activeFolder || outerFolder;
    }
    error('');
    el('status').textContent = 'Loading agent sessions…';
    el('more').hidden = true;
    if (!append) el('list').replaceChildren();
    const query = new URLSearchParams({
      folder: wholeMachine ? '/' : folder, levels_up: wholeMachine ? '0' : scope.value,
      children: wholeMachine || el('children').checked ? '1' : '0', depth,
      provider: el('provider').value, q: el('query').value, offset: append && next !== null ? next : 0,
    });
    if (tree) query.set('tree', '1');
    if (activeFolder) query.set('in_folder', activeFolder);
    try {
      const data = await api('/api/agent-sessions?' + query);
      if (request !== serial || !isOpen() || workspace !== currentSession) return;
      if (tree && !append && !tree.update(outerFolder, folder, data.folders, activeFolder, folderDepth, wholeMachine)) {
        return selectFolder(null);
      }
      const selected = el('provider').value;
      el('provider').replaceChildren(new Option('All agents', ''), ...data.providers.map(p => new Option(p.name, p.id)));
      el('provider').value = selected;
      el('status').textContent = `${data.total} saved session${data.total === 1 ? '' : 's'}${data.truncated ? ' · Discovery limit reached; some sessions may be omitted.' : ''}`;
      for (const row of data.sessions) {
        const item = document.createElement('div');
        item.className = 'agent-history-row';
        const view = document.createElement('button');
        view.className = 'agent-history-view';
        const title = document.createElement('strong');
        title.textContent = row.title;
        const meta = document.createElement('span');
        meta.textContent = `${providerName(row)} · ${date(row.updated)}${row.project ? ' · Project context' : ''}${row.running ? ' · Open in terminal' : ''}`;
        const context = document.createElement('span');
        context.className = 'agent-history-row-meta';
        if (row.cwd !== folder) context.append(folderTag(row, wholeMachine));
        context.append(meta);
        view.append(title, context);
        configure(view, !row.available, row.available ? 'Open this session in the terminal' : `${providerName(row)} CLI is not installed on this computer`, () => resume(row));
        const history = document.createElement('button');
        history.className = 'tb';
        history.textContent = 'History';
        configure(history, false, 'View conversation history', () => preview(row));
        const actions = document.createElement('div');
        actions.className = 'agent-history-actions';
        actions.append(history);
        for (const [label, glyph, disabled, hint, action] of [
          ['Rename session', 'edit', !row.manageable, 'Rename this saved conversation', () => rename(row)],
          ['Delete session', 'trash', !row.manageable || row.running, row.running ? 'Close the running agent terminal before deleting this conversation' : 'Delete this saved conversation', () => remove(row)],
        ]) {
          const button = document.createElement('button');
          button.className = 'tb agent-history-action';
          button.innerHTML = icon(glyph);
          button.setAttribute('aria-label', label);
          configure(button, disabled, row.manageable ? hint : 'Install Codex CLI to manage its sessions', action);
          actions.append(button);
        }
        item.append(view, actions);
        el('list').append(item);
      }
      if (!data.total) {
        el('list').textContent = wholeMachine && activeFolder === folder && depth === '0' && !query.get('q') && !query.get('provider')
          ? 'No saved sessions in this folder. Choose All sessions to browse the machine.'
          : 'No matching sessions. Try another folder range or change your filters.';
      }
      next = data.next_offset;
      el('more').hidden = next === null;
    } catch (err) {
      if (request === serial) { el('status').textContent = ''; error(errText(err)); }
    }
  }

  el('query').oninput = () => { clearTimeout(timer); timer = setTimeout(() => refresh(), 200); };
  el('provider').onchange = () => refresh();
  if (tree) el('overview').onclick = () => selectFolder(null);
  el('scope').onchange = selectRange;
  el('children').onchange = () => refresh();
  el('depth').onchange = () => { chosenDepth = el('depth').value; refresh(); };
  function changed(change) {
    updateTermLabels(change);
    if (busy || !isOpen()) return;
    if (selected?.id === change.id && selected.provider === change.provider) {
      if (change.deleted) { back(); refresh(); }
      else { selected.title = change.title; el('conversation-title').textContent = change.title; }
    } else if (!selected) refresh();
  }
  return {open, close, changed, refresh: () => { back(); return refresh(); }, more: () => refresh(true),
    back: () => { back(); return refresh(); }};
})();
