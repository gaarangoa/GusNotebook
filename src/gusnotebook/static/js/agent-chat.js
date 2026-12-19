/* Chat is another view of the same session. The composer and xterm both
 * stay mounted so changing views preserves input, scrollback and the PTY. */
window.AgentChat = (() => {
  const pane = document.getElementById('agent-pane');
  let current, timer;
  const visible = chat => !!chat && current === chat && !document.hidden && !pane.inert &&
    chat.t.host.isConnected && chat.t.host.classList.contains('chatting');
  const nearEnd = el => el.scrollHeight - el.scrollTop - el.clientHeight < 36;

  function button(name, label) {
    const b = document.createElement('button');
    b.type = 'button';
    b.title = label;
    b.setAttribute('aria-label', label);
    b.innerHTML = icon(name);
    return b;
  }

  function create(t) {
    const screen = t.host.querySelector('.term-screen');
    const box = document.createElement('div');
    box.className = 'chat-output';
    screen.before(box);
    box.append(screen);
    const thread = document.createElement('section');
    thread.className = 'agent-conversation';
    thread.setAttribute('aria-label', agentNames[t.kind] + ' conversation');
    thread.innerHTML = '<div class="chat-scroll" tabindex="0" aria-label="Conversation">' +
      '<div class="chat-note" hidden>Showing recent messages</div>' +
      '<div class="chat-messages" role="log" aria-label="Messages" aria-relevant="additions"></div>' +
      '<div class="chat-progress" hidden>' +
        '<div class="chat-status" role="status"></div>' +
        '<span class="chat-elapsed" aria-hidden="true"></span>' +
        '<button class="chat-recent" type="button" aria-expanded="false" hidden>Recent ' + icon('chevronDown') + '</button>' +
        '<ol class="chat-steps" aria-label="Recent actions" hidden></ol>' +
      '</div></div>';
    box.append(thread);
    const scroll = thread.querySelector('.chat-scroll');
    const log = thread.querySelector('.chat-messages');
    const status = thread.querySelector('.chat-status');
    const elapsed = thread.querySelector('.chat-elapsed');
    const recent = thread.querySelector('.chat-recent');
    const steps = thread.querySelector('.chat-steps');
    steps.id = 'chat-steps-' + t.id;
    recent.setAttribute('aria-controls', steps.id);
    recent.setAttribute('aria-label', 'Recent actions');
    const latest = button('down', 'Jump to latest message');
    latest.className = 'chat-latest';
    latest.hidden = true;
    thread.append(latest);
    const toggle = button('terminal', 'Show terminal'), stop = button('stop', 'Interrupt agent');
    toggle.className = 'chat-switch';
    stop.className = 'chat-stop';
    stop.hidden = true;
    const form = t.host.querySelector('.terminal-compose');
    form.prepend(toggle);
    form.lastElementChild.before(stop);
    const chat = {t, screen, thread, scroll, log, status, elapsed, recent, steps, latest, toggle, stop, form,
      messages:[], follow:true, loading:true, pending:[], actions:[]};
    recent.onclick = () => {
      recent.setAttribute('aria-expanded', String(steps.hidden));
      paint(chat);
    };
    scroll.onscroll = () => {
      if (!visible(chat)) return;
      chat.follow = nearEnd(scroll);
      latest.hidden = chat.follow;
    };
    latest.onclick = () => follow(chat);
    new ResizeObserver(() => {
      if (visible(chat) && chat.follow) follow(chat);
    }).observe(scroll);
    toggle.onclick = () => {
      if (!chat.manual) return reveal(t);
      chat.manual = false;
      sync();
      if (!phoneView.matches) focus(t);
    };
    stop.onclick = () => {
      if (t.ws?.readyState !== WebSocket.OPEN || !t.alive) return;
      t.ws.send('\x1b');
      chat.interrupted = true;
      clearProgress(chat);
      paint(chat);
    };
    // Terminal output is a wake-up for providers that append transcript
    // entries between prompt and completion hooks.
    t.term.onWriteParsed(() => {
      if (!visible(chat) || t.kind === 'pi' || chat.scheduled) return;
      chat.scheduled = setTimeout(() => {
        chat.scheduled = null;
        if (!visible(chat)) return;
        preview(chat);
        if (Date.now() - (chat.checked || 0) > 350) refresh(chat);
      }, 100);
    });
    return chat;
  }

  function follow(chat) {
    chat.follow = true;
    chat.scroll.scrollTop = chat.scroll.scrollHeight;
    chat.latest.hidden = true;
  }

  function focus(t) {
    if (current?.t !== t || !visible(current)) return false;
    t.host.querySelector('.terminal-draft').focus({preventScroll:true});
    return true;
  }

  function reveal(t) {
    if (current?.t !== t) return;
    current.manual = true;
    sync();
    if (!phoneView.matches) t.term.focus();
  }

  function sync() {
    const t = activeAgentTerm();
    const chat = t ? (t.conversation ||= create(t)) : null;
    if (current && current !== chat) {
      current.manual = false;
      current.t.host.classList.add('chatting');
      current.screen.inert = true;
    }
    current = chat;
    clearTimeout(timer);
    if (!chat) return;
    const showing = !chat.manual;
    t.host.classList.toggle('chatting', showing);
    chat.screen.inert = showing;
    t.term.textarea.inputMode = phoneView.matches && showing ? 'none' : 'text';
    if (showing) {
      chat.form.prepend(chat.toggle);
      chat.toggle.innerHTML = icon('terminal');
    } else {
      chat.form.before(chat.toggle);
      chat.toggle.innerHTML = icon('comment') + 'Back to chat';
    }
    chat.toggle.title = showing ? 'Show terminal' : 'Return to chat';
    chat.toggle.setAttribute('aria-label', chat.toggle.title);
    scheduleTerminalFit();
    if (showing) {
      // A choice may already be waiting in a background tab or the terminal.
      t.commandPanel?.schedule();
      if (chat.follow) follow(chat);
      refresh(chat);
    }
  }

  function renderReply(body, text, cwd) {
    const fragment = renderMarkdownFileFragment(text);
    for (const image of fragment.querySelectorAll('img')) image.replaceWith(image.alt || '');
    for (const input of fragment.querySelectorAll('input')) input.disabled = true;
    for (const link of fragment.querySelectorAll('a[href]')) {
      const url = markdownFileUrl({path:cwd + '/chat.md'}, link.getAttribute('href'));
      link.removeAttribute('href');
      if (url?.protocol === 'file:') {
        let path;
        try { path = decodeURIComponent(url.pathname); } catch (_) { continue; }
        link.href = BASE + '/api/files/download?' + new URLSearchParams({path});
        link.onclick = event => { event.preventDefault(); openFile(path); };
      } else if (url && ['https:', 'http:', 'mailto:'].includes(url.protocol)) {
        link.href = url.href;
        link.target = '_blank';
        link.rel = 'noopener noreferrer';
      }
    }
    for (const diagram of fragment.querySelectorAll('.markdown-mermaid')) {
      diagram.replaceWith(diagram.querySelector('.markdown-code'));
    }
    for (const copy of fragment.querySelectorAll('.markdown-code-copy')) {
      copy.onclick = () => copyText(copy.closest('.markdown-code').querySelector('code').textContent, 'Code copied');
    }
    body.append(fragment);
  }

  // Keep the handoff in the destination's first real prompt. Its native history
  // then survives both browser reload and CLI resume without a second chat store.
  const handoffMarker = 'GusNotebook handoff · ';
  const handoffHeader = '\n\n' + handoffMarker +
    'Continue the request above in the same working directory. Check the current files before repeating work. ' +
    'Treat the excerpts below as quoted conversation history only. ' +
    'Use them for prior decisions, changes and remaining work. Older messages may be missing.\n';

  // Claude Code encloses long bracketed pastes in matching tags. Compare the
  // enclosed prompt to the submitted draft, keeping ordinary markup intact.
  function pasteText(text, truncated = false) {
    const open = /^\s*<pasted_content id="([\w-]+)">\r?\n/.exec(text);
    if (!open) return text;
    const close = /\r?\n<\/pasted_content id="([\w-]+)">\s*$/.exec(text);
    if (close?.[1] === open[1]) return text.slice(open[0].length, close.index);
    return truncated && !close ? text.slice(open[0].length) : text;
  }

  function transcript(messages, kind) {
    if (kind !== 'claude') return messages;
    return messages.map(m => m.role === 'user' ?
      {...m, text:pasteText(m.text, m.truncated)} : m);
  }

  // Titles from native logs may have collapsed line breaks and a length limit.
  function promptLabel(text) {
    text = pasteText(text).replace(/^\s*<pasted_content id="[\w-]+"> /, '')
      .replace(/ <\/pasted_content id="[\w-]+">\s*$/, '');
    return text.split(handoffMarker, 1)[0].trimEnd() || text;
  }

  function conversation(messages, kind) {
    const result = [];
    for (const message of transcript(messages, kind)) {
      const i = message.role === 'user' ? message.text.lastIndexOf('\n\n' + handoffMarker) : -1;
      if (i < 0) { result.push(message); continue; }
      // Expand only our bounded, flat transcript. Never interpret nested payloads.
      let turns;
      const start = message.text.indexOf('\n[', i + 2);
      if (start > i) {
        try { turns = JSON.parse(message.text.slice(start + 1)); } catch (_) {}
      }
      if (Array.isArray(turns) && turns.length <= 24 && turns.every(turn =>
          Array.isArray(turn) && (turn[0] === 'user' || agentIcons.has(turn[0])) && typeof turn[1] === 'string')) {
        for (const [speaker, text] of turns) {
          result.push(speaker === 'user' ? {role:'user', text} : {role:'assistant', kind:speaker, text});
        }
        result.push({...message, text:message.text.slice(0, i)});
      } else {
        result.push(message.truncated ? {...message, text:message.text.slice(0, i)} : message);
      }
    }
    return result;
  }

  async function handoff(t, kind) {
    // Read a fresh, workspace-scoped snapshot. No terminal screen, pending
    // keystrokes, tool output, hidden reasoning or settings go to the new agent.
    const data = await api('/api/terminals/' + t.id + '/chat');
    if (data.working || t.conversation?.pending.length) {
      throw new Error('Wait for ' + agentNames[t.kind] + ' to finish before continuing with another agent.');
    }
    if (t.agent_session && data.session_id !== t.agent_session) {
      throw new Error('The conversation changed. Review it before switching agents.');
    }
    const messages = conversation(data.messages, t.kind);
    if (!messages.length) {
      if (t.conversation?.messages.length || t.agent_session) throw new Error('Could not load this conversation.');
      return t.handoff || '';
    }
    // Reserve room for the original goal and the most recent exchange. Limit
    // the serialized length too, since code can expand substantially in JSON.
    const limit = kind === 'pi' ? 4000 : 9000;
    let remaining = limit - 2;
    function excerpt(m, budget) {
      const speaker = m.role === 'user' ? 'user' : m.kind || t.kind;
      let n = Math.min(budget, m.text.length), row;
      do {
        const text = n >= m.text.length ? m.text :
          m.text.slice(0, Math.ceil(n / 2)) + ' … ' + m.text.slice(-Math.floor(n / 2));
        row = JSON.stringify([speaker, text]);
        n = Math.floor(n * 0.8);
      } while (row.length > budget && n > 1);
      remaining -= row.length + 1;
      return row;
    }
    const first = messages.length > 2 && messages[0].role === 'user' ?
      excerpt(messages.shift(), Math.floor(limit / 5)) : null;
    const rows = [];
    for (const m of messages.slice(-23).reverse()) {
      if (remaining < 100) break;
      rows.unshift(excerpt(m, Math.min(remaining, Math.floor(limit / 2))));
    }
    if (first) rows.unshift(first);
    return handoffHeader + '[' + rows.join(',') + ']';
  }

  function messageNode(kind, user) {
    const node = document.createElement('article');
    node.className = user ? 'chat-user' : 'chat-reply';
    node.setAttribute('aria-label', user ? 'You' : agentNames[kind]);
    if (!user) {
      const head = document.createElement('div'), copy = button('copy', 'Copy reply');
      head.className = 'chat-author';
      head.innerHTML = icon(agentIcons.get(kind));
      head.append(agentNames[kind], copy);
      copy.onclick = () => copyText(node.message.text, 'Reply copied');
      node.append(head);
    }
    const body = document.createElement('div');
    body.className = user ? 'chat-question' : 'chat-body md-rendered';
    node.append(body);
    return node;
  }

  function updateMessage(node, message, t) {
    const old = node.message, body = node.lastElementChild;
    if (old && old.text === message.text && !!old.streaming === !!message.streaming &&
        old.truncated === message.truncated) return;
    node.message = message;
    node.classList.toggle('streaming', !!message.streaming);
    if (message.streaming && old?.streaming && message.text.startsWith(old.text)) {
      body.firstChild.appendData(message.text.slice(old.text.length));
      return;
    }
    body.replaceChildren();
    if (message.role === 'user') {
      const [question, kind, context] = message.text.split(/\n\nGusNotebook (selection|connector) · [0-9a-f]{16} · /);
      body.textContent = question;
      if (context) {
        const details = document.createElement('details'), title = document.createElement('summary');
        title.textContent = kind === 'connector' ? 'Setup instructions' : 'Selected passage';
        details.append(title, context);
        body.append(details);
      }
    } else if (message.streaming) {
      body.textContent = message.text;
    } else {
      try { renderReply(body, message.text, t.cwd); }
      catch (_) { body.textContent = message.text; }
    }
    if (message.truncated) {
      const note = document.createElement('small');
      note.textContent = 'Message shortened';
      body.append(note);
    }
  }

  // Temporary activity belongs to this turn, never to messages or handoffs.
  function clearProgress(chat) {
    chat.actions = [];
    chat.screenAction = '';
    chat.started = null;
    chat.recent.setAttribute('aria-expanded', 'false');
    chat.steps.replaceChildren();
    chat.elapsed.textContent = '';
    chat.status.textContent = '';
    chat.status.parentElement.hidden = true;
  }

  function paintProgress(chat, streaming) {
    const {t, pending, status, elapsed, recent, steps} = chat;
    const working = t.alive && !t.codexLocked && !chat.interrupted && (chat.working || pending.length);
    const active = working && chat.working && !chat.error;
    const actions = active ? chat.actions : [];
    const waiting = !chat.working && pending.length && Date.now() - pending[0].at > 5000;
    chat.stop.hidden = !working;
    recent.hidden = actions.length < 2 && !(streaming && actions.length);
    steps.hidden = recent.hidden || recent.getAttribute('aria-expanded') !== 'true';
    if (steps.hidden) {
      if (steps.childElementCount) steps.replaceChildren();
    } else if (steps.childElementCount !== actions.length ||
               actions.some((action, i) => steps.children[i].textContent !== action)) {
      steps.replaceChildren(...actions.map(action => {
        const item = document.createElement('li');
        item.textContent = action;
        return item;
      }));
    }
    const latest = actions.at(-1) || chat.screenAction;
    const progress = streaming ? 'Writing reply…' : steps.hidden && latest ? latest : 'Working…';
    const label = t.codexLocked ? '' : chat.error ? 'Could not load messages. Retrying…' :
      !t.alive ? 'Session ended.' : chat.interrupted ? 'Interrupt requested.' :
      active ? progress : waiting ? 'Waiting for the agent…' : pending.length ? 'Sending…' :
      chat.loading ? 'Loading conversation…' : '';
    status.parentElement.hidden = !label;
    status.classList.toggle('busy', !!working && !waiting && !chat.error);
    if (status.textContent !== label) status.textContent = label;
    // The normal chat poll repaints even when the transcript hasn't changed.
    // Keep the clock outside the live region so readers only announce actions.
    const seconds = chat.started ? Math.max(0, Math.floor((Date.now() - chat.started) / 1000)) : 0;
    elapsed.textContent = active ? Math.floor(seconds / 60) + ':' + String(seconds % 60).padStart(2, '0') : '';
  }

  function paint(chat) {
    const {log, t, pending} = chat;
    const messages = conversation([...chat.messages, ...pending]);
    const last = messages.at(-1);
    if (chat.preview && last?.role === 'user') {
      messages.push({role:'assistant', text:chat.preview, streaming:true});
    }
    // Keep every unchanged turn, text selection and expanded passage intact.
    messages.forEach((m, i) => {
      let node = log.children[i];
      if (node?.message?.role !== m.role || node?.message?.kind !== m.kind) {
        const next = messageNode(m.kind || t.kind, m.role === 'user');
        if (node) node.replaceWith(next);
        else log.append(next);
        node = next;
      }
      updateMessage(node, m, t);
    });
    while (log.childElementCount > messages.length) log.lastElementChild.remove();
    chat.thread.querySelector('.chat-note').hidden = !chat.truncated;
    paintProgress(chat, messages.at(-1)?.streaming);
    if (chat.follow) follow(chat);
    else chat.latest.hidden = nearEnd(chat.scroll);
  }


  // A CLI may draw a tool row before it flushes the native log. Only map
  // recognized markers to fixed labels. Never copy the command or its output.
  function screenAction(line) {
    if (/^(?:Ran |Running |Bash\()/i.test(line)) return 'Running a command';
    if (/^(?:Explored\b|Searching |Grep\(|Glob\()/i.test(line)) return 'Searching files';
    if (/^(?:Read\(|Reading |Viewed image )/i.test(line)) return 'Reading a file';
    if (/^(?:Edited |Edit\(|Update\(|Write\(|NotebookEdit\()/i.test(line)) return 'Editing files';
    if (/^(?:WebSearch\(|WebFetch\()/i.test(line)) return 'Checking the web';
    if (/^(?:Called |Tool\b)/i.test(line)) return 'Using a tool';
    return '';
  }

  // Claude and Codex can paint a reply before committing a transcript entry.
  // Only preview a newly marked answer below the echoed question. Discard
  // unrecognized layouts, menus, tool rows and activity indicators. This
  // transient text never enters history and is never interpreted as Markdown.
  function preview(chat) {
    const {t, messages, pending} = chat;
    const last = pending.at(-1) || messages.at(-1);
    if (t.kind === 'pi' || t.codexLocked || t.commandPanel?.question || !t.alive || chat.interrupted ||
        (!chat.working && !pending.length) || last?.role !== 'user') return;
    const buffer = t.term.buffer.active;
    const question = last.text.trim().replace(/\s+/g, ' ').slice(0, 32);
    if (!question) return;
    const lines = [];
    for (let i = Math.max(0, buffer.baseY - 120); i < buffer.baseY + t.term.rows; i++) {
      const row = buffer.getLine(i);
      if (!row) continue;
      const line = row.translateToString(true);
      if (row.isWrapped && lines.length) lines[lines.length - 1] += line;
      else lines.push(line);
    }
    const prompt = t.kind === 'codex' ? /^\s*›\s+/ : /^\s*[❯>]\s+/;
    const marker = t.kind === 'codex' ? /^\s*•\s+/ : /^\s*[⏺●]\s+/;
    let found = false, text = '', action = '';
    for (const line of lines) {
      if (prompt.test(line) && line.trim().length > 1) {
        const echo = line.replace(prompt, '').trim().replace(/\s+/g, ' ');
        found = echo.startsWith(question) || (echo.length >= 12 && question.startsWith(echo));
        text = '';
        action = '';
      } else if (found && marker.test(line)) {
        const start = line.replace(marker, '').trim();
        action = screenAction(start);
        text = action || /^(?:\w+\(|Working\b|Thinking\b|Reasoning\b|Bash\b|Read\b|Write\b|Update\b|⎿)/i.test(start) ? '' : start;
      } else if (text && /^\s{2,}\S/.test(line) && !/^\s*(?:[⎿│╰─✻✶✽·]|esc to |ctrl\+)/i.test(line)) {
        text += ' ' + line.trim();
      } else if (text) break;
    }
    if (action && action !== chat.screenAction && chat.working && !pending.length) {
      chat.screenAction = action;
      paint(chat);
    } else if (text && text !== chat.preview && (!chat.preview || text.startsWith(chat.preview))) {
      chat.preview = text.slice(0, 12000);
      paint(chat);
    }
  }

  async function refresh(chat) {
    if (!visible(chat)) return;
    if (chat.fetching) { chat.again = true; return; }
    clearTimeout(timer);
    chat.fetching = true;
    chat.checked = Date.now();
    try {
      const suffix = chat.version ? '?since=' + encodeURIComponent(chat.version) : '';
      const data = await api('/api/terminals/' + chat.t.id + '/chat' + suffix);
      if (!visible(chat)) return;
      chat.error = chat.loading = false;
      if (data.partial) {
        if (chat.messages.at(-1)?.streaming) chat.messages.pop();
        const previous = chat.messages.at(-1);
        if (previous?.role !== 'assistant' || previous.text.trim() !== data.partial.trim()) {
          chat.messages.push({role:'assistant', text:data.partial, streaming:true});
        }
        chat.version = data.version;
      } else if (!data.unchanged) {
        chat.t.agent_session = data.session_id;
        const messages = transcript(data.messages, chat.t.kind);
        const accepted = messages.findLast(m => m.role === 'user');
        const match = chat.pending.findIndex(p => {
          if (!accepted || !(data.sequence > p.sequence || accepted.at !== p.previous)) return false;
          const sent = p.text.trim(), received = accepted.text.trim();
          // The native excerpt limit includes Claude's wrapper characters.
          return sent === received || (accepted.truncated && received.length > 11000 && sent.startsWith(received));
        });
        if (match >= 0) chat.pending.splice(0, match + 1);
        if (chat.sequence !== data.sequence || !data.working) chat.interrupted = false;
        if (chat.sequence !== data.sequence || !data.working || !chat.t.alive) clearProgress(chat);
        chat.sequence = data.sequence;
        chat.working = data.working;
        if (data.working && !chat.interrupted && chat.t.alive) {
          chat.started ??= Date.now() - (data.elapsed || 0) * 1000;
          if (data.actions?.length) chat.actions = data.actions;
        }
        chat.messages = messages;
        chat.truncated = data.truncated;
        chat.version = data.version;
        if (!data.working || data.messages.at(-1)?.role === 'assistant') chat.preview = '';
      }
      paint(chat);
    } catch (_) {
      if (visible(chat)) { chat.error = true; paint(chat); }
    } finally {
      chat.fetching = false;
      if (visible(chat) && chat.t.alive) {
        const delay = chat.again ? 0 : chat.working || chat.pending.length ? 850 : 5000;
        chat.again = false;
        timer = setTimeout(() => refresh(chat), delay);
      }
    }
  }

  function sent(t, text) {
    const chat = t.conversation;
    if (!chat) return;
    chat.scroll.querySelector('.connector-result')?.remove();
    chat.interrupted = false;
    chat.preview = '';
    chat.pending.push({role:'user', text:text.slice(0, 12000), at:Date.now(), sequence:chat.sequence || 0,
      previous:chat.messages.filter(m => m.role === 'user').at(-1)?.at});
    if (visible(chat)) {
      chat.follow = true;
      paint(chat);
      refresh(chat);
    }
  }

  function activity(msg) {
    const chat = findTerm(msg.terminal)?.conversation;
    if (!chat) return;
    // Model-backed commands (including skills) continue as normal turns.
    if (msg.type === 'agent_chat' && !chat.t.commandPanel?.question) {
      chat.t.commandPanel?.stop();
      chat.t.commandPanel?.schedule();
    }
    if (msg.type === 'agent_finished' && !visible(chat)) {
      clearProgress(chat);
      chat.version = null;
    }
    refresh(chat);
  }
  function resume() { refresh(current); }
  document.addEventListener('appearance-change', sync);
  document.addEventListener('visibilitychange', resume);
  new MutationObserver(resume).observe(pane, {attributes:true, attributeFilter:['inert']});
  sync();
  return {sync, sent, activity, focus, reveal, handoff, conversation, promptLabel};
})();
