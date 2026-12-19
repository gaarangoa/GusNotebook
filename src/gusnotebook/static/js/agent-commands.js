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
      mcp: 'Inspect MCP servers',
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
      if (terminal?.commandPanel?.active || !/^\/[\p{L}\p{N}_:-]*$/u.test(field.value) ||
          field.readOnly || field.disabled) return;
      const kind = selectedAgentKind(terminal);
      const commands = {...suggestions[kind]};
      if (kind === 'claude') {
        // Existing sessions keep the manual plugin they launched with.
        if (terminal?.kind === kind && terminal.skill_commands) Object.assign(commands, terminal.skill_commands);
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
        provider:selectedAgentKind(terminal)});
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
  const numbered = /^\s*(?:[›❯→]\s+)?\d+\.\s+(.+)/;
  const rule = /^\s*[─━▔]{5,}\s*$/;
  function screen(t) {
    const b = t.term.buffer.active;
    const rows = Array.from({length:t.term.rows}, (_, i) =>
      b.getLine(b.baseY + i)?.translateToString(true).trimEnd() || '');
    return {rows, cursor:b.cursorY, column:b.cursorX};
  }

  // Unlike a slash command, a question can arrive on any turn, at startup
  // or on reconnect. Require a live selection AND the CLI's keyboard footer.
  // Only include the current dialog, never the transcript above it.
  function questionView(kind, {rows, cursor, column}) {
    let end = rows.findLastIndex(Boolean) + 1;
    let start = 0;
    if (kind === 'pi') {
      // Pi leaves its cwd and token counter underneath the framed chooser.
      const bottom = rows.findLastIndex(s => rule.test(s));
      if (bottom < 0 || bottom < end - 5) return null;
      start = rows.slice(0, bottom).findLastIndex(s => rule.test(s)) + 1;
      if (!start || bottom - start < 3) return null;
      end = bottom;
      while (end > start && !rows[end - 1]) end--;
    }
    if (!/\b(?:cancel|interrupt|back|confirm|select|submit|answer|all|toggle|notes|exit|close|amend|explain)$/i
        .test(rows[end - 1])) return null;

    if (kind === 'claude') start = rows.slice(0, end).findLastIndex(s => rule.test(s)) + 1;
    const index = rows.findLastIndex((s, i) => i >= start && i < end && marker.test(s) &&
      (kind !== 'codex' || numbered.test(s)));
    if (index < 0) return null;
    const footer = rows.slice(Math.max(index + 1, end - 5), end).join(' ').replace(/\s+/g, ' ').trim();
    if (!/\besc(?:ape)?(?:\/ctrl\+c)? (?:to )?(?:cancel|interrupt|back|exit|close|clear notes)\b/i.test(footer)) return null;
    // Claude's permission menu may only advertise Tab and Esc. When editing
    // the decision the cursor moves from the arrow into the selected label.
    const permission = kind === 'claude' && start > 0 && numbered.test(rows[index]) &&
      !/\b(?:enter|space)\b/i.test(footer);
    if (!permission && !/\b(?:enter|space) (?:to )?(?:select|confirm|submit|toggle|accept|continue)\b/i.test(footer)) return null;
    if (!start) {
      // Codex doesn't draw a top border. Anchor at the question or approval
      // heading so the command, reason and environment stay visible together.
      start = rows.slice(0, index).findLastIndex(s => /^(?:[›❯•◦⏺] (?!\d+\.)|[─━▔]{5,})/.test(s)) + 1;
      const heading = rows.slice(start, index).findIndex(s =>
        /^\s*(?:Question \d+\/\d+\b|Would you like\b|Do you (?:want|trust)\b|Implement this plan\?|Allow\b|Trust this folder\?|Quick safety check)/i.test(s));
      if (heading >= 0) start += heading;
      else if (!numbered.test(rows[index])) return null;
    }
    if (cursor < start || cursor > end + 1) return null;
    return {dialog:true, rows:rows.slice(start, end), selected:index - start,
      typing:/\b(?:clear notes|ctrl\+g to edit)\b/i.test(footer) ||
        (permission && cursor === index && column > rows[index].match(marker)[0].length)};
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

  function choiceLabel(rows, index, match, extra) {
    const label = match ? match[1] : rows[index].replace(marker, '').trim();
    let [title, ...detail] = label.split(/\s{2,}/);
    const indent = match ? match[0].length - label.length : rows[index].indexOf(label);
    const column = detail.length ? rows[index].indexOf(detail[0], indent + title.length) : -1;
    // Wrapped model names and descriptions occupy separate columns.
    while (match && rows[index + 1]?.search(/\S/) >= indent &&
           !numbered.test(rows[index + 1]) && !extra(rows[index + 1])) {
      const line = rows[++index];
      if (column < 0) detail.push(line.trim());
      else {
        if (line.slice(0, column).trim()) title += ' ' + line.slice(0, column).trim();
        detail.push(line.slice(column).trim());
      }
    }
    return {title:title.trim(), detail:detail.join(' ').trim(), index};
  }

  // Only explicit slash commands accept a second tap as Enter. Questions
  // and approvals always require separate confirmation.
  function renderOptions(body, view, tabs, send) {
    const {rows, selected = rows.findIndex(s => marker.test(s))} = view;
    // Claude's final Next row in a checkbox list has no number.
    const multi = rows.some(s => numbered.test(s) && /\[.\]/.test(s));
    const extra = s => multi && /^\s*(?:❯\s+)?Next\s*$/.test(s);
    const list = selected >= 0 && (numbered.test(rows[selected]) || extra(rows[selected]));
    let start = selected, end = selected;
    if (list) {
      // Numbered examples in the question itself aren't selectable.
      start = rows.findLastIndex((s, i) => i <= selected && /^\s*(?:[›❯→]\s+)?1\.\s+/.test(s));
    }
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
      const match = list && i >= start && line.match(numbered);
      if (match || extra(line) || (!list && i >= start && i <= end)) {
        const button = document.createElement('button');
        button.type = 'button';
        button.className = 'command-choice';
        button.setAttribute('aria-pressed', String(i === selected));
        if (i === selected) current = items.length;
        const index = items.length;
        items.push(button);
        const label = choiceLabel(rows, i, match, extra);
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
          else if (view.selected == null) send('\r');
        };
        fragment.append(button);
      } else {
        const info = document.createElement('div');
        const tab = tabs[i], pos = tab ? line.indexOf(tab) : -1;
        if (pos >= 0) {
          const mark = document.createElement('mark');
          mark.textContent = tab;
          info.append(line.slice(0, pos), mark, line.slice(pos + tab.length));
        } else if (line.trim() === '>' || /^╌{5,}$/.test(line)) continue;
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
    let state, scheduled, timeout;
    const close = panel.querySelector('header button');
    const isChat = () => t.conversation && activeAgentTerm() === t && t.host.classList.contains('chatting');

    // A question can interrupt someone drafting their next message. Only
    // lend the composer to the CLI for an explicit notes / custom answer field.
    function setAnswerMode(enabled) {
      if (enabled && state.draft == null) {
        state.draft = field.value;
        field.value = '';
      } else if (!enabled && state.draft != null) {
        field.value = state.draft;
        state.draft = null;
      }
    }

    function stop() {
      clearTimeout(scheduled);
      clearTimeout(timeout);
      scheduled = null;
      panel.hidden = true;
      if (!state) return;
      setAnswerMode(false);
      field.placeholder = state.placeholder;
      const question = state.question;
      state = null;
      if (question) {
        body.replaceChildren();
        t.updateInput();
      }
    }

    function send(data) {
      if (!state?.dialog || !isChat() || t.codexLocked ||
          !t.alive || t.ws !== state.socket || t.ws.readyState !== WebSocket.OPEN) return;
      // A second client may have answered since the last paint. Don't send
      // a confirmation to a different question or to the normal prompt.
      if (state.question && data === keys.Enter) {
        const live = questionView(t.kind, screen(t));
        if (!live || live.rows.join('\n').trim() !== state.text) return schedule();
        if (Date.now() < state.confirmedUntil) return;
        state.confirmedUntil = Date.now() + 500;
      }
      t.ws.send(data);
      if (!phoneView.matches) field.focus({preventScroll:true});
    }

    function dismiss() {
      if (state?.dialog) send(keys.Escape);
      else stop();
    }
    close.onclick = dismiss;
    panel.onmousedown = event => { if (event.target.closest('button')) event.preventDefault(); };
    for (const [key, label] of Object.entries({ArrowLeft:'←', ArrowUp:'↑', ArrowDown:'↓', ArrowRight:'→', Tab:'Tab', Space:'Space', Enter:'Enter'})) {
      const button = document.createElement('button');
      button.type = 'button';
      button.setAttribute('aria-label', key);
      button.textContent = label;
      button.onclick = () => send(key === 'Space' ? ' ' : keys[key]);
      controls.append(button);
    }
    const space = controls.querySelector('[aria-label=Space]');

    function open(name, question) {
      state = {name, question, socket:t.ws, placeholder:field.placeholder};
      panel.classList.toggle('agent-question', question);
      panel.querySelector('code').textContent = name;
      panel.setAttribute('aria-label', question ? name : name + ' options');
      close.setAttribute('aria-label', question ? 'Escape' : 'Close command');
      close.title = question ? 'Esc' : 'Close command';
      t.conversation.thread.append(panel);
    }

    function update() {
      scheduled = null;
      if (!t.host.isConnected || !t.alive || t.codexLocked || t.ws?.readyState !== WebSocket.OPEN ||
          (state && state.socket !== t.ws)) return stop();
      if (!isChat()) return;
      const display = screen(t);
      let view;
      if (state?.before) {
        view = commandView(t.kind, state.before, display);
        if (!view) return;
        if (!view.dialog && state.dialog) return stop();
      } else {
        view = questionView(t.kind, display);
        if (!view) {
          if (state?.question) stop();
          return;
        }
        if (!state?.question) open(agentNames[t.kind] + ' needs your input', true);
      }
      const text = view.rows.join('\n').trim();
      const tabs = view.dialog ? view.rows.slice(0, 6).map(s => tabLabel(t, display.rows, s)) : [];
      const signature = text + '\n' + tabs.join('\n') + '\n' + !!view.typing;
      if (!text || signature === state.signature || text === state.name) return;
      clearTimeout(timeout);
      const opening = !state.dialog;
      state.signature = signature;
      state.confirmedUntil = 0;
      state.text = text;
      state.dialog = view.dialog;
      controls.hidden = !view.dialog;
      space.hidden = !/\bspace (?:to )?toggle\b/i.test(text);
      const search = view.rows.some(s => /^>\s*|type to search/i.test(s));
      setAnswerMode(view.typing);
      field.placeholder = view.typing ? 'Type your answer…' : !view.dialog || state.question ?
        state.placeholder : search ? 'Type to search…' : 'Keyboard input for ' + state.name;
      panel.hidden = false;
      if (state.question && opening) t.updateInput();
      if (view.dialog) renderOptions(body, view, tabs, send);
      else {
        body.textContent = text;
        state.before = null;
      }
    }

    function schedule() {
      if (!scheduled && isChat()) scheduled = setTimeout(update, 45);
    }

    // A selection comment can target a background terminal before the
    // scheduled screen read. Recheck at the point of submission as well.
    function awaitingInput() {
      return !!state?.dialog || !!questionView(t.kind, screen(t));
    }

    function start(command) {
      stop();
      if (!isChat()) return;
      const name = command.startsWith('/') ? command.split(' ')[0] : command;
      open(name, false);
      state.before = screen(t).rows;
      timeout = setTimeout(stop, 10000);
    }

    if (t.kind === 'codex') wireCodexLock(t, field, start, stop);
    t.term.onWriteParsed(schedule);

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
      if (state.question && state.draft == null && field.value) return;
      let data = keys[event.key];
      if (!space.hidden && event.key === ' ') data = ' ';
      if (event.key === 'Tab' && event.shiftKey) data = '\x1b[Z';
      if (event.ctrlKey && event.key === 's') data = '\x13';
      if (!data) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      if (!event.repeat || event.key.startsWith('Arrow')) send(data);
    }, true);
    field.addEventListener('beforeinput', event => {
      if (!state?.dialog || event.isComposing || !event.cancelable) return;
      if (state.question && state.draft == null && field.value) return;
      const data = {insertLineBreak:'\r', deleteContentBackward:'\x7f'}[event.inputType];
      if (!data) return;
      event.preventDefault();
      event.stopImmediatePropagation();
      send(data);
    }, true);
    field.addEventListener('input', event => {
      if (!state) return;
      if (!state.dialog) return stop();
      if (state.question && state.draft == null) return;
      event.stopImmediatePropagation();
      if (event.isComposing) return;
      const text = field.value.replace(/[\x00-\x1f\x7f-\x9f]/g, '');
      field.value = '';
      if (text) send(text.length === 1 ? text : '\x1b[200~' + text + '\x1b[201~');
    }, true);
    return {start, stop, schedule, awaitingInput, get active() { return !!state?.dialog; },
      get question() { return !!state?.question; }};
  }

  return {wire, isCommand, wirePanel};
})();
