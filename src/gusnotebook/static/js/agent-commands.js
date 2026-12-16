/* Suggestions for Chat. The CLI owns execution and can also accept commands
 * added by newer versions, plugins or a user's own configuration. */
window.AgentCommands = (() => {
  const shared = {
    model: 'Choose a model',
    compact: 'Summarize context',
    resume: 'Resume a conversation',
    copy: 'Copy the last reply',
    export: 'Export this conversation',
  };
  const coding = {
    status: 'Show session details',
    usage: 'Check usage and limits',
    plan: 'Start planning',
    review: 'Review code',
    diff: 'See changes',
    init: 'Create project instructions',
    config: 'Open settings',
    permissions: 'Manage permissions',
    skills: 'Browse skills',
    agents: 'Manage agents',
    mcp: 'Inspect MCP servers',
    hooks: 'Inspect hooks',
    theme: 'Choose a color theme',
    rename: 'Rename this conversation',
    clear: 'Clear the conversation',
    btw: 'Ask a side question',
    exit: 'Exit the agent',
  };
  const suggestions = {
    claude: {
      help: 'Show Claude help',
      ...shared, ...coding,
      context: 'Inspect context usage',
      cost: 'Check session cost',
      memory: 'Edit memory files',
      effort: 'Change reasoning effort',
      fast: 'Toggle fast mode',
      branch: 'Branch this conversation',
      rewind: 'Browse checkpoints',
      plugin: 'Manage plugins',
      'reload-skills': 'Refresh available skills',
      'add-dir': 'Add a working directory',
      tasks: 'Show background tasks',
      doctor: 'Check the installation',
      color: 'Set the session color',
    },
    codex: {
      ...shared, ...coding,
      new: 'Start a conversation',
      fork: 'Branch this conversation',
      recap: 'Recap this conversation',
      goal: 'Set a goal',
      mention: 'Attach a file reference',
      apps: 'Browse connected apps',
      plugins: 'Manage plugins',
      subagents: 'Inspect subagents',
      ps: 'List background terminals',
      stop: 'Stop background terminals',
      pwd: 'Show working directory',
      cd: 'Change working directory',
      worktree: 'Work in a Git worktree',
      statusline: 'Customize the status line',
      quit: 'Exit Codex',
    },
    pi: {
      ...shared,
      session: 'Show session details',
      settings: 'Open settings',
      thinking: 'Change reasoning level',
      'scoped-models': 'Choose models to cycle through',
      new: 'Start a conversation',
      name: 'Show or set the session name',
      tree: 'Browse conversation branches',
      fork: 'Branch from a message',
      clone: 'Duplicate this session',
      import: 'Import a session file',
      reload: 'Reload Pi resources',
      hotkeys: 'Show shortcuts',
      changelog: 'See what changed',
      quit: 'Exit Pi',
    },
  };

  // Distinguish a single command line from paths and multi-line messages.
  const isCommand = text => /^\/[\p{L}\p{N}_:-]+(?: [^\x00-\x1f\x7f-\x9f]*)?$/u.test(text);
  // These commands open pickers. Other suggestions (skills, /clear, /quit,
  // etc.) always leave the user a chance to edit or cancel before sending.
  const pickers = new Set(['/model', '/resume', '/settings', '/config', '/permissions', '/skills',
    '/theme', '/effort', '/thinking', '/scoped-models', '/help', '/status']);

  let nextId = 0;
  function wire(form, field, terminal) {
    const menu = document.createElement('div');
    menu.id = 'agent-commands-' + ++nextId;
    menu.className = 'agent-commands';
    menu.setAttribute('role', 'listbox');
    menu.hidden = true;
    form.append(menu);
    field.setAttribute('aria-autocomplete', 'list');
    field.setAttribute('aria-controls', menu.id);
    let selected;

    function close() {
      menu.hidden = true;
      field.removeAttribute('aria-activedescendant');
      selected = null;
    }

    function highlight(option) {
      selected?.setAttribute('aria-selected', 'false');
      selected = option;
      selected.setAttribute('aria-selected', 'true');
      field.setAttribute('aria-activedescendant', selected.id);
      selected.scrollIntoView({block:'nearest'});
    }

    function show() {
      close();
      if (!/^\/[\p{L}\p{N}_:-]*$/u.test(field.value) || field.readOnly || field.disabled) return;
      const kind = terminal?.kind || document.getElementById('agent-kind').value;
      const commands = {...suggestions[kind]};
      if (kind === 'claude') {
        // Existing sessions keep the manual plugin they launched with.
        if (terminal?.skill_commands) Object.assign(commands, terminal.skill_commands);
        else for (const skill of skillList) {
          commands['notebook-skills:' + skill.id] = skill.description || 'Notebook skill';
        }
      }
      const query = field.value.slice(1).toLowerCase();
      const matches = Object.keys(commands).filter(name => name.includes(query));
      if (!matches.length) return;
      const rank = name => name === query ? 0 : name.startsWith(query) ? 1 : 2;
      matches.sort((a, b) => rank(a) - rank(b));
      menu.setAttribute('aria-label', agentNames[kind] + ' commands');
      menu.replaceChildren(...matches.map((name, i) => {
        const row = document.createElement('div');
        row.setAttribute('role', 'option');
        row.setAttribute('aria-selected', 'false');
        if (name.includes(':')) row.className = 'agent-skill-command';
        row.id = menu.id + '-' + i;
        const title = document.createElement('code'), detail = document.createElement('span');
        title.textContent = '/' + name;
        detail.textContent = commands[name];
        row.append(title, detail);
        row.onclick = () => complete(row, true);
        return row;
      }));
      menu.hidden = false;
      highlight(menu.firstElementChild);
    }

    function complete(row, activate = false) {
      const name = row.firstElementChild.textContent;
      field.value = name + ' ';
      field.focus({preventScroll:true});
      field.dispatchEvent(new Event('input', {bubbles:true}));
      if (activate && pickers.has(name)) form.requestSubmit();
    }

    menu.addEventListener('mousedown', event => event.preventDefault());
    field.addEventListener('focus', show);
    field.addEventListener('input', show);
    field.addEventListener('blur', close);
    form.addEventListener('submit', event => {
      close();
      // The workspace catalog knows which terminal owns a conversation
      // and can offer a confirmed handoff before a second CLI tries to open it.
      if (field.value.trim() !== '/resume' || field.disabled || field.readOnly ||
          terminal?.commandPanel?.active || !window.AgentHistory) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      field.value = '';
      field.dispatchEvent(new Event('input', {bubbles:true}));
      window.AgentHistory.open({cwd:terminal?.cwd || fileState.path,
        provider:terminal?.kind || document.getElementById('agent-kind').value});
    });
    field.addEventListener('keydown', event => {
      if (!selected || event.isComposing || event.keyCode === 229 || event.shiftKey ||
          event.altKey || event.ctrlKey || event.metaKey) return;
      if (!['Escape', 'Tab', 'ArrowDown', 'ArrowUp'].includes(event.key)) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (event.key === 'Escape') close();
      if (event.key === 'Tab') complete(selected);
      if (event.key === 'ArrowDown') highlight(selected.nextElementSibling || menu.firstElementChild);
      if (event.key === 'ArrowUp') highlight(selected.previousElementSibling || menu.lastElementChild);
    });
    // Enter completes a partial match. An exact command is ready to send.
    return () => {
      if (!selected || selected.firstElementChild.textContent === field.value) return false;
      complete(selected, true);
      return true;
    };
  }

  // Read the CLI's rendered screen, never its escape sequences. Keep only
  // the part that replaced the prompt. The agent owns the selected item,
  // keyboard shortcuts and transitions to subsequent menus.
  const marker = /^\s*[›❯→]\s+/;
  const numbered = /^\s*(?:[›❯]\s+)?\d+\.\s+(.+)/;
  const rule = /^\s*[─━▔]{5,}\s*$/;
  function screen(t) {
    const b = t.term.buffer.active;
    const rows = Array.from({length:t.term.rows}, (_, i) =>
      b.getLine(b.baseY + i)?.translateToString(true).trimEnd() || '');
    return {rows, cursor:b.cursorY, column:b.cursorX};
  }

  function commandView(kind, before, {rows, cursor, column}) {
    const line = rows[cursor] || '';
    const borders = rows.flatMap((s, i) => rule.test(s) ? [i] : []);
    const top = borders.at(-2), bottom = borders.at(-1);
    let end = rows.length, dialog = false;
    // Claude can paint its own slash completions between the paste and
    // Return. This is still the input line, not the command's response.
    if (/^(?:[❯›]\s+)?\/\S/.test(line) && (kind !== 'pi' || top === cursor - 1)) return null;
    const atPrompt = kind === 'codex' ? column === 2 && /^›(?:\s|$)/.test(line) :
      kind === 'claude' ? /^❯(?:\s|$)/.test(line) && rule.test(rows[cursor - 1]) :
      top === cursor - 1 && bottom === cursor + 1;
    if (atPrompt) {
      end = kind === 'codex' ? cursor : cursor - 1;
    } else if (kind === 'pi' && top != null && bottom - top > 2) {
      // The session tree has an extra separator below its search field.
      const first = borders.findLast(i => i < cursor && i < bottom) ?? top;
      return {dialog:true, rows:rows.slice(first + 1, bottom).filter(s => !rule.test(s))};
    } else if (kind === 'claude' && bottom != null && rows[bottom].includes('▔')) {
      return {dialog:true, rows:rows.slice(bottom + 1)};
    }

    // Scrollback can move up when a picker is taller than the free space.
    const previous = before.filter(Boolean);
    const lines = rows.slice(0, end);
    const first = lines.findIndex(Boolean);
    let offset = previous.indexOf(lines[first]);
    if (offset >= 0) {
      let i = first;
      while (i < lines.length && (!lines[i] || lines[i] === previous[offset])) {
        if (lines[i]) offset++;
        i++;
      }
      lines.splice(0, i);
    }
    if (!atPrompt) {
      dialog = lines.some(s => marker.test(s) || /\besc(?:ape)?\b.*\b(back|close|cancel|exit)\b/i.test(s));
      if (!dialog) return null;
    }
    return {dialog, rows:lines.filter(s => !rule.test(s))};
  }

  // Tab strips signal the active tab with inverse video and no text marker.
  function tabLabel(t, screenRows, line) {
    if (!line || marker.test(line) || !/\S\s{2,}\S/.test(line)) return '';
    const b = t.term.buffer.active;
    const row = b.getLine(b.baseY + screenRows.lastIndexOf(line));
    let label = '';
    for (let x = 0; row && x < t.term.cols; x++) {
      const cell = row.getCell(x);
      if (cell?.isInverse()) label += cell.getChars();
      else if (label) break;
    }
    return label.trim();
  }

  function choiceLabel(rows, index, match) {
    const label = match ? match[1] : rows[index].replace(marker, '').trim();
    let [title, ...detail] = label.split(/\s{2,}/);
    const column = detail.length ? rows[index].indexOf(detail[0], rows[index].indexOf(label) + title.length) : -1;
    // Wrapped model names and descriptions occupy separate columns.
    while (match && /^\s{6,}\S/.test(rows[index + 1]) && !numbered.test(rows[index + 1])) {
      const line = rows[++index];
      if (column < 0) title += ' ' + line.trim();
      else {
        title += ' ' + line.slice(0, column).trim();
        detail.push(line.slice(column).trim());
      }
    }
    return {title:title.trim(), detail:detail.join(' ').trim(), index};
  }

  // A tap moves the highlight. Confirm separately with Enter or a second tap.
  function renderOptions(body, rows, tabs, send) {
    const selected = rows.findIndex(s => marker.test(s));
    const list = selected >= 0 && numbered.test(rows[selected]);
    let start = selected, end = selected;
    if (selected >= 0 && !list) {
      // Unnumbered choices line up with the text after the selection arrow.
      const indent = rows[selected].match(marker)[0].length;
      const option = s => s?.search(/\S/) === indent && !/^\s*(?:\(\d+\/\d+\)|[↑↓]|Enter\b|Esc\b)/i.test(s);
      while (start > 0 && option(rows[start - 1])) start--;
      while (end + 1 < rows.length && option(rows[end + 1])) end++;
    }
    const items = [];
    let current;
    const fragment = document.createDocumentFragment();
    for (let i = 0; i < rows.length; i++) {
      const line = rows[i];
      if (!line) continue;
      const match = list && line.match(numbered);
      if (match || (!list && i >= start && i <= end)) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'command-choice';
        button.setAttribute('aria-pressed', String(i === selected));
        if (i === selected) current = items.length;
        const index = items.length;
        items.push(button);
        const label = choiceLabel(rows, i, match);
        i = label.index;
        button.textContent = label.title;
        if (label.detail && label.title !== label.detail) {
          const subtitle = document.createElement('small');
          subtitle.textContent = label.detail;
          button.append(subtitle);
        }
        button.onclick = () => {
          if (current == null) return;
          if (index !== current) send((index < current ? '\x1b[A' : '\x1b[B').repeat(Math.abs(index - current)));
          else send('\r');
        };
        fragment.append(button);
      } else {
        const info = document.createElement('div');
        const tab = tabs[i], pos = tab ? line.indexOf(tab) : -1;
        if (pos >= 0) {
          const mark = document.createElement('mark');
          mark.textContent = tab;
          info.append(line.slice(0, pos), mark, line.slice(pos + tab.length));
        } else if (line.trim() === '>') continue;
        else info.textContent = line.trim();
        fragment.append(info);
      }
    }
    body.replaceChildren(fragment);
    const active = items[current];
    if (active && body.offsetHeight) active.scrollIntoView({block:'nearest'});
  }

  const keys = {ArrowUp:'\x1b[A', ArrowDown:'\x1b[B', ArrowRight:'\x1b[C', ArrowLeft:'\x1b[D',
    Enter:'\r', Tab:'\t', Escape:'\x1b', Backspace:'\x7f', PageDown:'\x1b[6~', PageUp:'\x1b[5~'};

  // A resume can land on this screen before the user ever sends a command.
  // Only match the live footer at the cursor, never a mention in scrollback.
  function codexLocked(term) {
    const b = term.buffer.active;
    let footer = '';
    for (let i = Math.max(0, b.cursorY - 12); i <= b.cursorY; i++) {
      footer += b.getLine(b.baseY + i)?.translateToString(true) || '';
    }
    footer = footer.replace(/\s/g, '').toLowerCase();
    const lock = footer.lastIndexOf('thisconversationisopeninanotherapp');
    return lock >= 0 && /rretryffork.*(?:commandcenter|exit|transcript)$/.test(footer.slice(lock));
  }

  function wireCodexLock(t, field, start, stop) {
    const card = document.createElement('section');
    card.className = 'codex-lock';
    card.hidden = true;
    card.setAttribute('aria-label', 'Codex conversation locked');
    card.innerHTML = '<strong>Open in another app</strong>' +
      '<p>Close this conversation in the other app and retry, or fork a copy to continue here.</p>' +
      '<div><button type="button" data-action="back">Command center</button>' +
      '<button type="button" data-action="fork">Fork</button>' +
      '<button type="button" data-action="retry">Retry</button></div>';
    field.closest('.terminal-compose').before(card);
    let pending;
    const buttons = card.querySelectorAll('button');
    const connected = () => t.alive && t.ws?.readyState === WebSocket.OPEN;
    function update() {
      const locked = codexLocked(t.term);
      if (locked === !!t.codexLocked) return;
      t.codexLocked = locked;
      card.hidden = !locked;
      if (locked) {
        stop();
        field.blur();
      }
      t.updateInput();
      if (!locked && activeAgentTerm() === t && !phoneView.matches) window.AgentChat?.focus(t);
    }
    t.term.onWriteParsed(update);
    card.onclick = event => {
      const action = event.target.dataset.action;
      if (!action || pending || !connected() || activeAgentTerm() !== t ||
          !t.host.classList.contains('chatting') || !codexLocked(t.term)) return;
      if (action === 'back') start('Command center');
      t.ws.send({retry:'r', fork:'f', back:keys.Escape}[action]);
      // Keep repeated taps out of the newly opened conversation.
      for (const button of buttons) button.disabled = true;
      pending = setTimeout(() => {
        pending = null;
        for (const button of buttons) button.disabled = false;
      }, 650);
    };
  }

  function wirePanel(t, field) {
    const panel = document.createElement('section');
    panel.className = 'agent-command-panel';
    panel.hidden = true;
    panel.innerHTML = '<header><code></code><button type="button" aria-label="Close command">' +
      icon('close') + '</button></header><div class="command-options"></div><footer></footer>';
    const body = panel.querySelector('.command-options'), controls = panel.querySelector('footer');
    let state, scheduled, listener, timeout;
    function stop() {
      clearTimeout(scheduled);
      clearTimeout(timeout);
      listener?.dispose();
      scheduled = listener = null;
      panel.hidden = true;
      if (state) field.placeholder = state.placeholder;
      state = null;
    }

    function send(data) {
      if (!state?.dialog || activeAgentTerm() !== t || !t.host.classList.contains('chatting') ||
          !t.alive || t.ws !== state.socket || t.ws.readyState !== WebSocket.OPEN) return;
      t.ws.send(data);
      if (!phoneView.matches) field.focus({preventScroll:true});
    }

    function dismiss() {
      if (state?.dialog) send(keys.Escape);
      else stop();
    }
    panel.querySelector('header button').onclick = dismiss;
    panel.onmousedown = event => { if (event.target.closest('button')) event.preventDefault(); };
    for (const [key, label] of Object.entries({ArrowLeft:'←', ArrowUp:'↑', ArrowDown:'↓', ArrowRight:'→', Tab:'Tab', Enter:'Enter'})) {
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('aria-label', key);
      button.textContent = label;
      button.onclick = () => send(keys[key]);
      controls.append(button);
    }

    function update() {
      scheduled = null;
      if (!state || !t.host.isConnected || !t.alive || state.socket !== t.ws) return stop();
      const display = screen(t);
      const view = commandView(t.kind, state.before, display);
      if (!view) return;
      if (!view.dialog && state.dialog) return stop();
      const text = view.rows.join('\n').trim();
      const tabs = view.dialog ? view.rows.slice(0, 6).map(s => tabLabel(t, display.rows, s)) : [];
      const signature = text + '\n' + tabs.join('\n');
      if (!text || signature === state.signature || text === state.name) return;
      clearTimeout(timeout);
      state.signature = signature;
      state.dialog = view.dialog;
      controls.hidden = !view.dialog;
      const search = view.rows.some(s => /^>\s*|type to search/i.test(s));
      field.placeholder = !view.dialog ? state.placeholder : search ? 'Type to search…' : 'Keyboard input for ' + state.name;
      panel.hidden = false;
      if (view.dialog) renderOptions(body, view.rows, tabs, send);
      else {
        body.textContent = text;
        listener?.dispose();
        listener = null;
      }
    }

    function start(command) {
      stop();
      if (!t.host.classList.contains('chatting')) return;
      const name = command.startsWith('/') ? command.split(' ')[0] : command;
      state = {name, before:screen(t).rows, socket:t.ws, placeholder:field.placeholder};
      panel.querySelector('code').textContent = name;
      panel.setAttribute('aria-label', name + ' options');
      t.conversation.thread.append(panel);
      listener = t.term.onWriteParsed(() => {
        if (!scheduled) scheduled = setTimeout(update, 45);
      });
      timeout = setTimeout(stop, 10000);
    }

    if (t.kind === 'codex') wireCodexLock(t, field, start, stop);

    // Keep the same focused composer on phones as well as desktops. While
    // a dialog is open, its keys go to that PTY and never submit a chat turn.
    field.addEventListener('keydown', event => {
      if (!state || event.isComposing || event.keyCode === 229 || event.metaKey || event.altKey) return;
      if (event.key === 'Escape') {
        event.preventDefault();
        event.stopImmediatePropagation();
        dismiss();
        return;
      }
      if (!state.dialog) return;
      let data = keys[event.key];
      if (event.key === 'Tab' && event.shiftKey) data = '\x1b[Z';
      if (event.ctrlKey && event.key === 's') data = '\x13';
      if (!data) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!event.repeat || event.key.startsWith('Arrow')) send(data);
    }, true);
    field.addEventListener('beforeinput', event => {
      if (!state?.dialog || event.isComposing || !event.cancelable) return;
      const data = {insertLineBreak:'\r', deleteContentBackward:'\x7f'}[event.inputType];
      if (!data) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      send(data);
    }, true);
    field.addEventListener('input', event => {
      if (!state) return;
      if (!state.dialog) return stop();
      event.stopImmediatePropagation();
      if (event.isComposing) return;
      const text = field.value.replace(/[\x00-\x1f\x7f-\x9f]/g, '');
      field.value = '';
      if (text) send(text.length === 1 ? text : '\x1b[200~' + text + '\x1b[201~');
    }, true);
    return {start, stop, get active() { return !!state?.dialog; }};
  }

  return {wire, isCommand, wirePanel};
})();
