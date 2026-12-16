/* Browse saved agent conversations across the workspace machine. */
window.AgentHistory = (() => {
  const el = name => document.getElementById('agent-history-' + name);
  let folder, workspace, serial = 0, next = null, timer, opener, busy = false, selected = null;
  const isOpen = () => el('back').classList.contains('on');
  const error = message => { el('error').textContent = message; el('error').hidden = !message; };
  const date = seconds => seconds ? new Date(seconds * 1000).toLocaleString() : 'Date unavailable';
  const providerName = row => row.provider.charAt(0).toUpperCase() + row.provider.slice(1);
  let activeFolder = null;
  const tree = new AgentSessionFolderTree(el('tree'), selectFolder);

  function selectFolder(path) {
    activeFolder = path;
    return refresh();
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

  async function open({cwd = fileState.path, provider} = {}) {
    opener = document.activeElement;
    if (folder !== cwd || provider) {
      el('query').value = '';
      // Provider options normally arrive with the first catalog response.
      if (provider && !Array.from(el('provider').options).some(option => option.value === provider)) {
        el('provider').add(new Option(providerName({provider}), provider));
      }
      el('provider').value = provider || '';
    }
    folder = cwd;
    activeFolder = folder;
    tree.openAt(folder);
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
    el('catalog').hidden = false;
    el('detail').hidden = true;
    error('');
  }

  async function resume(row) {
    if (busy || workspace !== currentSession) return;
    const destination = workspace;
    setBusy(true);
    error('');
    try {
      let t;
      try {
        t = await openTerminal(row.cwd, row.provider, null, row.id);
      } catch (err) {
        if (errCode(err) !== 'conversation_open_elsewhere') throw err;
        const conflict = JSON.parse(err);
        if (!isOpen() || currentSession !== destination) return;
        const title = row.title.length > 60 ? row.title.slice(0, 59) + '…' : row.title;
        const confirmed = await askConfirm(
          'Resume in “' + conflict.destination_name + '”?',
          '“' + title + '” is open in “' + conflict.source_name + '”. Resuming here closes its ' +
          providerName(row) + ' terminal and stops any work running in it. Other terminals stay open.',
          'Close and resume here');
        if (!confirmed || !isOpen() || currentSession !== destination) return;
        t = await openTerminal(row.cwd, row.provider, null, row.id, conflict.replace_terminal);
      }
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
      for (const message of AgentChat.conversation(data.messages, row.provider)) {
        const section = document.createElement('section');
        section.className = 'agent-history-message';
        const heading = document.createElement('strong');
        heading.textContent = message.role === 'user' ? 'You' : agentNames[message.kind] || providerName(row);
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
    el('overview').setAttribute('aria-pressed', String(!activeFolder));
    error('');
    el('status').textContent = 'Loading agent sessions…';
    el('more').hidden = true;
    if (!append) el('list').replaceChildren();
    const query = new URLSearchParams({
      folder: '/', tree: '1', children: '1', depth: 'all',
      provider: el('provider').value, q: el('query').value, offset: append && next !== null ? next : 0,
    });
    if (activeFolder) query.set('in_folder', activeFolder);
    try {
      const data = await api('/api/agent-sessions?' + query);
      if (request !== serial || !isOpen() || workspace !== currentSession) return;
      if (!append && !tree.update(data.folders, activeFolder)) {
        return selectFolder(folder);
      }
      const selected = el('provider').value;
      el('provider').replaceChildren(new Option('All agents', ''), ...data.providers.map(p => new Option(p.name, p.id)));
      el('provider').value = selected;
      el('status').textContent = data.truncated ? 'Discovery limit reached. Some sessions may be omitted.' : '';
      for (const row of data.sessions) {
        row.title = AgentChat.promptLabel(row.title);
        const item = document.createElement('div');
        item.className = 'agent-history-row';
        const view = document.createElement('button');
        view.className = 'agent-history-view';
        const title = document.createElement('strong');
        title.textContent = row.title;
        const meta = document.createElement('span');
        meta.textContent = `${providerName(row)} · ${date(row.updated)}${row.project ? ' · Project context' : ''}${row.running ? ' · Running' : ''}`;
        view.append(title, meta);
        configure(view, !row.available, row.available
          ? `Open this session in ${row.cwd}`
          : `${row.cwd}\n${providerName(row)} CLI is not installed on this computer`, () => resume(row));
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
        el('list').textContent = query.get('q') || query.get('provider')
          ? 'No matching sessions. Try another folder or change your filters.'
          : activeFolder && Object.keys(data.folders).length
            ? 'No saved sessions in this folder or its subfolders. Choose All sessions to browse the whole machine.'
            : 'No saved agent sessions on this machine.';
      }
      next = data.next_offset;
      el('more').hidden = next === null;
    } catch (err) {
      if (request === serial) { el('status').textContent = ''; error(errText(err)); }
    }
  }

  el('query').oninput = () => { clearTimeout(timer); timer = setTimeout(() => refresh(), 200); };
  el('provider').onchange = () => refresh();
  el('overview').onclick = () => selectFolder(null);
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
