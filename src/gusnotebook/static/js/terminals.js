/* The Claude Code / Codex / Pi / shell terminals, the column layout, and splitter.
 *
 * Last, because bootTerminals() runs on parse like boot() does, and the
 * splitter's mousedown handler needs #splitter to already be in the document. */

/* ---------- Agent terminals ----------
 * Several sessions, each an xterm bound to a server-side PTY rooted in a
 * directory of its choosing. None opens by default. Sessions outlive the page:
 * the server keeps draining the PTY, so a reload reattaches to a running
 * Claude rather than starting a new one. */
let terms = [];            // {id, cwd, label, alive, term, fit, ws, host}
let activeTerm = null;

// Start immediately with system metrics, then refit once the local font loads.
// Switching the option explicitly makes xterm remeasure its character grid.
let terminalFontFamily = "ui-monospace, 'SF Mono', Menlo, Consolas, monospace";
document.fonts.load('12px "IBM Plex Mono"').then(fonts => {
  if (!fonts.length) return;
  terminalFontFamily = '"IBM Plex Mono", ' + terminalFontFamily;
  for (const t of terms) t.term.options.fontFamily = terminalFontFamily;
  scheduleTerminalFit();
}).catch(() => {});

const AGENT_KIND_KEY = 'gusnotebook-agent-kind';
let preferredAgentKind = 'claude';

const agentIcons = new Map([['claude', 'agent'], ['codex', 'code'], ['pi', 'pi']]);
const agentNames = {claude:'Claude', codex:'Codex', pi:'Pi'};

function terminalFontSize(kind) {
  const size = AppAppearance.get().fontSize;
  return agentIcons.has(kind) ? Math.max(10, size - 1) : size;
}

// Build the header once, including on servers still serving the older tab strip.
const agentPane = document.getElementById('agent-pane');
const chatHeader = agentPane.querySelector('.chat-header') || document.createElement('div');
if (!chatHeader.isConnected) {
  chatHeader.className = 'chat-header';
  agentPane.querySelector('.bar')?.remove();
  agentPane.prepend(chatHeader);
  document.getElementById('toggle-terminal').innerHTML = icon('panel');
}
document.getElementById('sidebar-terminal')?.remove();
document.querySelector('#sidebar-rail #agent-history-button')?.remove();
chatHeader.innerHTML = `
  <div id="term-tabs" hidden>
    <button type="button" id="window-switcher" aria-haspopup="menu" aria-expanded="false" aria-controls="window-menu">
      <span class="window-kind"></span><span class="tn"></span>${icon('chevronDown')}
    </button>
    <button type="button" id="close-window" title="Close window">${icon('close')}</button>
  </div>
  <button type="button" id="new-chat" aria-label="New chat" title="New chat" aria-haspopup="menu"
          aria-expanded="false" aria-controls="agent-menu">${icon('robot')}</button>
  <button type="button" id="new-terminal" aria-label="New terminal in the directory shown in Files"
          title="New terminal in the directory shown in Files" aria-controls="terminal-stack">${icon('shell')}</button>
  <button type="button" id="agent-history-button" title="Agent session history" aria-label="Browse agent sessions"
          aria-haspopup="dialog" aria-controls="agent-history-back">${icon('history')}</button>
  <div class="term-menu" id="agent-menu" role="menu" aria-label="Choose an agent" hidden></div>
  <div class="term-menu" id="window-menu" role="menu" aria-label="Open windows" hidden></div>`;
const newChat = chatHeader.querySelector('#new-chat');
const windowSwitcher = chatHeader.querySelector('#window-switcher');
const closeWindowButton = chatHeader.querySelector('#close-window');
chatHeader.querySelector('#new-terminal').onclick = () => openTerminal(null, 'shell');
chatHeader.querySelector('#agent-history-button').onclick = () => AgentHistory.open();
closeWindowButton.onclick = () => closeTerminal(activeTerm);

try {
  const kind = localStorage.getItem(AGENT_KIND_KEY);
  if (agentIcons.has(kind)) preferredAgentKind = kind;
} catch (e) {}

function selectedAgentKind(t) {
  return t?.nextKind || (agentIcons.has(t?.kind) ? t.kind : preferredAgentKind);
}

function rememberAgentKind(kind) {
  preferredAgentKind = kind;
  try { localStorage.setItem(AGENT_KIND_KEY, kind); } catch (e) {}
}

function syncChatControls() {
  const t = activeAgentTerm();
  if (!t) return;
  const form = t.host.querySelector('.agent-input');
  if (!form) return;
  const kind = selectedAgentKind(t);
  if (!t.commandPanel?.active) form.querySelector('textarea').placeholder = 'Message ' + agentNames[kind] + '…';
  const note = form.querySelector('.handoff-note');
  note.hidden = !t.nextKind && !t.handoff;
  note.querySelector('span').textContent = note.hidden ? '' : 'Send shares recent messages with ' + agentNames[kind] + '.';
  t.updateInput();
}

const wsProto = location.protocol === 'https:' ? 'wss:' : 'ws:';

function findTerm(id) { return terms.find(t => t.id === id); }

// New windows in the same folder often share a title. Keep saved names intact.
function windowLabel(t) {
  const index = terms.filter(item => item.kind === t.kind && item.label === t.label).indexOf(t);
  return index > 0 ? `${t.label} (${index + 1})` : t.label;
}

function closeTermMenu(restore = false) {
  const menu = chatHeader.querySelector('.term-menu:not([hidden])');
  if (!menu) return;
  menu.hidden = true;
  menu._opener.setAttribute('aria-expanded', 'false');
  if (restore) menu._opener.focus({preventScroll:true});
  menu.replaceChildren();
}

function toggleTermMenu(opener) {
  const menu = document.getElementById(opener.getAttribute('aria-controls'));
  const opening = menu.hidden;
  closeTermMenu();
  if (!opening) return;
  const t = findTerm(activeTerm);
  if (opener === newChat) {
    const kinds = ['codex', 'pi', 'claude'];
    const choices = (action, list) => list.map(kind => `
      <button type="button" role="menuitem" tabindex="-1" data-action="${action}" data-kind="${kind}"
              aria-label="${action === 'new' ? 'New ' + agentNames[kind] + ' chat' : 'Continue with ' + agentNames[kind]}">
        ${icon(agentIcons.get(kind))}${agentNames[kind]}
      </button>`).join('');
    menu.innerHTML = '<div class="term-menu-title">New chat</div>' + choices('new', kinds);
    if (t?.alive && agentIcons.has(t.kind)) {
      menu.innerHTML += '<div class="term-menu-title">Continue this chat with</div>' +
        choices('continue', kinds.filter(kind => kind !== t.kind));
    }
  } else {
    menu.innerHTML = terms.map(item => {
      const name = agentNames[item.kind] || 'Terminal';
      const label = windowLabel(item);
      const active = item === t;
      return `<button type="button" role="menuitemradio" tabindex="-1" aria-checked="${active}"
                    data-window="${escapeAttr(item.id)}" data-kind="${escapeAttr(item.kind)}"
                    title="${escapeAttr(label)} · ${escapeAttr(item.cwd)}">
        ${icon(agentIcons.get(item.kind) || 'shell')}
        <span class="window-info"><strong>${escapeHtml(label)}</strong>
          <small>${name}${item.alive ? '' : ' · Ended'} · ${escapeHtml(item.cwd)}</small>
        </span>${active ? icon('check') : ''}
      </button>`;
    }).join('');
  }
  menu._opener = opener;
  opener.setAttribute('aria-expanded', 'true');
  menu.hidden = false;
  const selected = menu.querySelector('[aria-checked="true"]') || menu.querySelector('button');
  selected?.focus({preventScroll:true});
  selected?.scrollIntoView({block:'nearest'});
}

for (const opener of [newChat, windowSwitcher]) {
  opener.onclick = () => toggleTermMenu(opener);
  opener.onkeydown = e => {
    if (e.key !== 'ArrowDown') return;
    e.preventDefault();
    toggleTermMenu(opener);
  };
}
chatHeader.addEventListener('click', event => {
  const item = event.target.closest('.term-menu button');
  if (!item) return;
  const {window:id, action, kind} = item.dataset;
  closeTermMenu();
  if (id) return focusTerm(id);
  if (action === 'new') return startAgentChat(kind);
  const t = activeAgentTerm();
  if (!t) return;
  t.nextKind = kind;
  syncChatControls();
  if (!phoneView.matches) window.AgentChat?.focus(t);
});
chatHeader.addEventListener('keydown', event => {
  if (event.key === 'Escape' && chatHeader.querySelector('.term-menu:not([hidden])')) {
    event.preventDefault();
    event.stopPropagation();
    closeTermMenu(true);
  }
});
function dismissTermMenu(event) {
  const menu = chatHeader.querySelector('.term-menu:not([hidden])');
  if (menu && !menu.contains(event.target) && !menu._opener.contains(event.target)) closeTermMenu();
}
document.addEventListener('pointerdown', dismissTermMenu, true);
document.addEventListener('focusin', dismissTermMenu);

function renderTermTabs() {
  closeTermMenu();
  const t = findTerm(activeTerm);
  windowSwitcher.parentElement.hidden = !t;
  if (t) {
    const name = agentNames[t.kind] || 'Terminal';
    const label = windowLabel(t);
    windowSwitcher.dataset.kind = t.kind;
    windowSwitcher.querySelector('.window-kind').innerHTML = icon(agentIcons.get(t.kind) || 'shell');
    windowSwitcher.querySelector('.tn').textContent = label;
    windowSwitcher.classList.toggle('dead', !t.alive);
    windowSwitcher.title = name + ' · ' + label + ' · ' + t.cwd;
    windowSwitcher.setAttribute('aria-label', 'Switch window, ' + name + ' · ' + label);
    closeWindowButton.setAttribute('aria-label', 'Close ' + name + ' · ' + label);
  }
  for (const item of terms) item.updateInput?.();
  syncChatControls();
  window.AgentChat?.sync();
  window.Connectors?.sync();
}

/** The server infers project context from this directory, never the active tab. */
async function openTerminal(cwd, kind, project = null, resume = null, replaceTerminal = null) {
  const workspace = currentSession;
  const root = project?.path || cwd || (agentIcons.has(kind) && organizedSessionRoot()) || fileState.path;
  let data;
  try {
    data = await api('/api/terminals' + (isNotebookTab() ? nbq() : ''), {
      method: 'POST',
      body: JSON.stringify({...(root ? {cwd: root} : {}), kind, ...(project ? {project: project.id} : {}),
                            ...(resume ? {resume} : {}), ...(replaceTerminal ? {replace_terminal: replaceTerminal} : {})}),
    });
  } catch (err) {
    if (resume) throw err;
    if (kind === 'pi' && errCode(err) === 'pi_setup') {
      await openSettings('pi');
      return;
    }
    flash('Cannot open a terminal: ' + errText(err));
    return;
  }
  if (currentSession !== workspace) return;
  ensurePanel('terminal');
  const t = findTerm(data.id) || attachTerm(data, true);
  focusTerm(t.id);
  loadSessions();          // it belongs to this session now; show the count
  return t;
}

/** From the + menu — rooted in the folder you're browsing. */
function openTerminalHere(kind) {
  if (!fileState.path) { flash('The file panel has no directory open yet.'); return; }
  openTerminal(fileState.path, kind);
}

/** Build the xterm for a session and wire it to its PTY. */
function attachTerm(info, starting = false) {
  if (info.agent_session) info.label = AgentChat.promptLabel(info.label);
  const host = document.createElement('div');
  // The PTY must never paint or receive focus before Chat attaches.
  host.className = agentIcons.has(info.kind) ? 'term-host chatting' : 'term-host';
  host.dataset.kind = info.kind;
  host.id = 'term-host-' + info.id;
  document.getElementById('terminal-stack').appendChild(host);
  const context = document.createElement('div');
  context.className = 'term-context';
  context.hidden = true;
  const environment = document.createElement('span');
  environment.className = 'term-context-env';
  const user = document.createElement('span');
  user.className = 'term-context-user';
  const directory = document.createElement('span');
  directory.className = 'term-context-directory';
  context.append(environment, user, directory);
  host.appendChild(context);
  const screen = document.createElement('div');
  screen.className = 'term-screen';
  screen.inert = agentIcons.has(info.kind);
  host.appendChild(screen);

  const term = new window.Terminal({
    cursorBlink: true,
    cursorStyle: 'bar',
    cursorWidth: 3,
    fontSize: terminalFontSize(info.kind),
    fontFamily: terminalFontFamily,
    fontWeight: 400,
    fontWeightBold: 600,
    lineHeight: 1,
    theme: AppAppearance.terminalTheme(),
    // Agents can retain explicit ANSI/RGB colors when the app theme changes.
    // Keep both their output and newly typed text readable on those backgrounds.
    minimumContrastRatio: 4.5,
  });
  const fit = new window.FitAddon.FitAddon();
  term.loadAddon(fit);
  term.loadAddon(new window.WebLinksAddon.WebLinksAddon());
  term.open(screen);
  if (agentIcons.has(info.kind)) {
    import(BASE + '/static/js/terminal-compact.js').then(({CompactTerminalRows}) => {
      if (host.isConnected) term.loadAddon(new CompactTerminalRows());
    }).catch(error => console.warn('Compact terminal display unavailable:', error));
  }

  const t = {...info, term, fit, host, ws: null, piReady: !starting,
             startupDeadline: starting ? Date.now() + 3000 : 0};
  terms.push(t);
  wireTerminalClipboard(t);
  wireTerminalInput(t);
  // Shell prompt hooks emit context through OSC, so it follows cd/activation
  // and is also restored when the server replays scrollback after a reload.
  term.parser.registerOscHandler(777, data => {
    if (t.kind === 'pi' && data === 'gusnotebook;pi-ready') {
      t.piReady = true;
      return true;
    }
    if (t.kind !== 'shell' || !data.startsWith('gusnotebook;')) return false;
    const fields = data.split(';');
    if (fields.length !== 4) return true;
    let values;
    try { values = fields.slice(1).map(decodeURIComponent); } catch (e) { return true; }
    const [env, username, cwd] = values;
    environment.textContent = env ? '(' + env + ')' : '';
    environment.title = env;
    environment.hidden = !env;
    user.textContent = username;
    user.title = username;
    directory.textContent = cwd;
    directory.title = cwd;
    t.cwd = cwd;
    const first = context.hidden;
    context.hidden = false;
    if (first) scheduleTerminalFit();
    return true;
  });

  term.onData(d => { if (t.ws?.readyState === WebSocket.OPEN) t.ws.send(d); });
  connectTerminal(t);
  return t;
}

function connectTerminal(t) {
  if (!t.alive || !t.host.isConnected || (t.ws && t.ws.readyState !== WebSocket.CLOSED)) return;
  const reconnecting = !!t.ws;
  const wsQuery = currentSession
    ? '?' + new URLSearchParams({session: currentSession}) : '';
  const ws = new WebSocket(
    wsProto + '//' + location.host + BASE + '/ws/' + t.id + wsQuery);
  ws.binaryType = 'arraybuffer';
  t.ws = ws;
  t.updateInput();
  ws.onopen = () => {
    // The server replays scrollback on each attachment.
    if (reconnecting) t.term.reset();
    t.updateInput();
    if (claudeStarting(t)) restoreClaudeReadiness().catch(() => {});
    if (activeTerm === t.id) fitTerm();
  };
  ws.onmessage = (ev) => t.term.write(
    ev.data instanceof ArrayBuffer ? new Uint8Array(ev.data) : ev.data);
  ws.onclose = () => {
    if (t.ws !== ws) return;
    t.commandPanel?.stop();
    if (t.host.isConnected) t.updateInput();
  };
}

function focusTerm(id) {
  const t = findTerm(id);
  if (!t) return;
  activeTerm = id;
  for (const other of terms) other.host.classList.toggle('on', other.id === id);
  renderTermTabs();
  fitTerm();
  if (!phoneView.matches) {
    if (t.host.classList.contains('chatting')) window.AgentChat?.focus(t);
    else t.term.focus();
  }
}

function activeAgentTerm() {
  const t = findTerm(activeTerm);
  return t && agentIcons.has(t.kind) ? t : null;
}

function waitForTermSocket(t) {
  if (!t || !t.ws) return Promise.reject(new Error('No agent terminal is open'));
  if (t.ws.readyState === WebSocket.OPEN) return Promise.resolve(t);
  if (t.ws.readyState !== WebSocket.CONNECTING) return Promise.reject(new Error('Terminal disconnected'));
  return new Promise((resolve, reject) => {
    const done = () => {
      cleanup();
      resolve(t);
    };
    const fail = () => {
      cleanup();
      reject(new Error('Agent terminal is not connected'));
    };
    const cleanup = () => {
      clearTimeout(timer);
      t.ws.removeEventListener('open', done);
      t.ws.removeEventListener('close', fail);
      t.ws.removeEventListener('error', fail);
    };
    const timer = setTimeout(fail, 8000);
    t.ws.addEventListener('open', done);
    t.ws.addEventListener('close', fail);
    t.ws.addEventListener('error', fail);
  });
}

// Only fresh Pi launches need the startup signal. Replayed scrollback may
// have aged past that marker by the time a browser reconnects.
function waitForPiInput(t) {
  if (t.piReady) return;
  return new Promise((resolve, reject) => {
    const finish = () => {
      clearTimeout(timer);
      parsed.dispose();
      t.ws.removeEventListener('close', finish);
      if (t.ws.readyState === WebSocket.OPEN && t.piReady) resolve();
      else reject(new Error('Pi is not ready. Check the agent terminal and try again.'));
    };
    const parsed = t.term.onWriteParsed(() => {
      if (t.piReady) finish();
    });
    const timer = setTimeout(finish, 10000);
    t.ws.addEventListener('close', finish);
  });
}

function promptAgent(path) {
  const current = activeAgentTerm();
  const eligible = t => t?.alive && agentIcons.has(t.kind) &&
    (!t.project || ProjectWorkspace.ownsDocument(t.project, path));
  if (eligible(current)) return current;
  return terms.find(t => t.project && eligible(t)) || terms.find(eligible) || null;
}

function claudeStarting(t) {
  return t?.kind === 'claude' && t.alive && !t.agent_ready;
}

function markClaudeReady(t) {
  if (!claudeStarting(t)) return;
  t.agent_ready = true;
  if (t.conversation) t.conversation.manual = false;
  t.updateInput();
  window.AgentChat?.sync();
}

async function restoreClaudeReadiness() {
  // SessionStart may have arrived while the event stream was disconnected.
  const waiting = terms.filter(claudeStarting);
  if (!waiting.length) return;
  const data = await api('/api/terminals?session=mine');
  for (const t of waiting) {
    if (findTerm(t.id) === t && data.terminals.some(info => info.id === t.id && info.agent_ready)) {
      markClaudeReady(t);
    }
  }
}

async function waitForClaudeInput(t) {
  // The trust dialog itself enables paste mode. Only SessionStart (or an
  // accepted manual prompt) can unlock submission, never a timer or screen text.
  const deadline = Date.now() + 5000;
  while (t.alive && t.ws.readyState === WebSocket.OPEN && Date.now() < deadline) {
    // A reattached terminal can have rotated the original paste marker out
    // of scrollback. Its server-side readiness survives the reconnect.
    if (t.agent_ready && (!t.startupDeadline || t.term.modes.bracketedPasteMode)) {
      t.startupDeadline = 0;
      return;
    }
    if (t.setupRequired) break;
    await new Promise(resolve => setTimeout(resolve, 60));
  }
  const error = new Error('Finish Claude setup in the terminal, then send again.');
  error.terminal = t;
  throw error;
}

async function continueWithAgent(source, kind) {
  if (source.commandPanel?.awaitingInput()) throw new Error('Respond to the open menu first.');
  if (source.id !== activeTerm || source.nextKind !== kind || newChat.disabled) {
    throw new Error('Check the selected agent and try again.');
  }
  newChat.disabled = true;
  try {
    const history = await AgentChat.handoff(source, kind);
    if (source !== activeAgentTerm() || source.nextKind !== kind) throw new Error('The active chat changed.');
    const target = await openTerminal(source.cwd, kind);
    if (!target) return;
    source.nextKind = null;
    rememberAgentKind(kind);
    target.handoff = history;
    syncChatControls();
    return target;
  } finally {
    newChat.disabled = false;
  }
}

async function sendPromptToAgent(text, {terminal = promptAgent(active), cwd = null, direct = false,
                                       kind = selectedAgentKind(terminal)} = {}) {
  const path = active, workspace = currentSession;
  let t = terminal;
  if (t && t.kind !== kind) {
    t = await continueWithAgent(t, kind);
    if (!t) throw new Error('Finish setting up the selected agent and try again.');
  } else if (!t) {
    t = await openTerminal(cwd, kind || 'claude');
  }
  await waitForTermSocket(t);
  const socket = t.ws;
  if (claudeStarting(t) && !direct && workspace === currentSession && findTerm(t.id) === t) {
    ensurePanel('terminal');
    focusTerm(t.id);
  }
  if (t.kind === 'claude') await waitForClaudeInput(t);
  else if (t.kind === 'pi') await waitForPiInput(t);
  else if (t.startupDeadline) {
    // A fresh socket can connect before the CLI has switched its PTY to raw
    // input. Wait for bracketed paste, with a fallback for simpler clients.
    while (!t.term.modes.bracketedPasteMode && t.alive && Date.now() < t.startupDeadline) {
      await new Promise(resolve => setTimeout(resolve, 40));
    }
    t.startupDeadline = 0;
  }
  if (workspace !== currentSession || findTerm(t.id) !== t ||
      !t.alive || !agentIcons.has(t.kind) || t.ws !== socket || socket.readyState !== WebSocket.OPEN ||
      (direct ? activeTerm !== t.id :
        active !== path || (t.project && !ProjectWorkspace.ownsDocument(t.project, path)))) {
    throw new Error('The document or agent changed. Check the terminal and try again.');
  }
  if (!direct) {
    ensurePanel('terminal');
    focusTerm(t.id);
  }
  // Quoted document text must never be able to end a paste or send control keys.
  const command = direct && window.AgentCommands?.isCommand(text);
  // Native menus must receive the exact command. Reserve context for the first message.
  const prompt = !command && t.handoff ? text + t.handoff : text;
  const clean = prompt.replace(/\r\n?/g, '\n').replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, '');
  if (t.codexLocked) throw new Error('This Codex conversation is open in another app. Retry or fork it first.');
  if (t.commandPanel?.awaitingInput()) throw new Error('Respond to the open menu first.');
  if (command) t.commandPanel?.start(clean);
  else t.commandPanel?.stop();
  // Codex can absorb Return into a burst of keystrokes. Delimit the paste
  // explicitly for commands as well as messages.
  if (!command && window.DocumentData?.supported) {
    t.ws.send(JSON.stringify({type:'agent_prompt', path, text:clean}));
  } else {
    t.ws.send('\x1b[200~' + (command ? clean.trimEnd() : clean) + '\x1b[201~\r');
  }
  // Commands can open interactive pickers and never emit a prompt hook.
  if (!command) {
    if (t.handoff) {
      t.handoff = null;
      syncChatControls();
    }
    window.AgentChat?.sent(t, clean);
  }
  t.term.scrollToBottom();
  return t;
}

/** Close a session for good — this one does kill the Claude running in it. */
function detachTerminal(id) {
  const i = terms.findIndex(t => t.id === id);
  if (i === -1) return false;
  const t = terms[i];
  t.commandPanel?.stop();
  try { if (t.ws) t.ws.close(); } catch (e) {}
  t.term.dispose();
  t.host.remove();
  terms.splice(i, 1);
  if (activeTerm === id) {
    // Prefer the next live agent, then a shell. At the end, step back
    // through earlier windows. Leave exited sessions available for review.
    const nearby = [...terms.slice(i), ...terms.slice(0, i).reverse()];
    const next = nearby.find(item => item.alive && agentIcons.has(item.kind)) ||
      nearby.find(item => item.alive) || nearby[0];
    if (next) focusTerm(next.id);
    else {
      activeTerm = null;
      renderTermTabs();
      if (!agentPane.inert) newChat.focus({preventScroll:true});
    }
  } else {
    renderTermTabs();
  }
  return true;
}

async function closeTerminal(id, ev) {
  if (ev) ev.stopPropagation();
  if (!detachTerminal(id)) return;
  try {
    await api('/api/terminals/' + id, {method: 'DELETE'});
  } catch (err) { /* gone either way */ }
  loadSessions();
}

/** Reattach to sessions that were already running (page reload). */
async function bootTerminals() {
  const workspace = currentSession;
  try {
    // ?session=mine: another session's Claude keeps running server-side, but it
    // isn't this page's terminal and shouldn't appear in its tab strip.
    const data = await api('/api/terminals?session=mine');
    if (workspace !== currentSession) return;
    const saved = data.terminals || [];
    for (const info of saved) if (!findTerm(info.id)) attachTerm(info);
    // Restore once, without focusing each terminal while the page loads.
    const initial = findTerm(activeTerm) || terms.findLast(t => agentIcons.has(t.kind) && t.alive) || terms.at(-1);
    if (initial) return focusTerm(initial.id);
  } catch (err) { /* no terminals is the normal state */ }
  renderTermTabs();
}

/** Resize the visible terminal to its host box. */
function fitTerm() {
  const t = findTerm(activeTerm);
  if (!t || document.getElementById('agent-pane').inert) return;
  try { t.fit.fit(); } catch (e) { return; }
  if (t.ws && t.ws.readyState === WebSocket.OPEN) {
    t.ws.send(JSON.stringify({type: 'resize', cols: t.term.cols, rows: t.term.rows}));
  }
}
window.addEventListener('resize', fitTerm);
if (booted) bootTerminals();
else window.addEventListener('workspace-ready', bootTerminals, {once: true});

document.addEventListener('appearance-change', () => {
  for (const t of terms) {
    t.term.options.theme = AppAppearance.terminalTheme();
    t.term.options.fontSize = terminalFontSize(t.kind);
    t.updateInput();
  }
  scheduleTerminalFit();
});

// Both composers must preserve Shift+Enter and IME composition. Some mobile
// keyboards report a line break without a corresponding keydown.
function wireMessageEnter(form, field, completeCommand) {
  let shiftEnter = false;
  const enter = () => {
    if (!completeCommand?.()) form.requestSubmit();
  };
  field.addEventListener('keydown', event => {
    shiftEnter = event.key === 'Enter' && event.shiftKey;
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) enter();
  });
  field.addEventListener('beforeinput', event => {
    if (event.inputType !== 'insertLineBreak' || !event.cancelable || event.isComposing || shiftEnter) return;
    event.preventDefault();
    enter();
  });
  field.addEventListener('keyup', () => { shiftEnter = false; });
}

// A single native text field for desktop and touch keyboards. An agent's
// replies, tools and menus stay in its terminal.
function makeTerminalInput(agent, terminal) {
  const form = document.createElement('form');
  form.className = agent ? 'terminal-input agent-input' : 'terminal-input';
  form.autocomplete = 'off';
  form.innerHTML = `
    <div class="terminal-compose">
      <textarea class="terminal-draft" rows="1" aria-label="Terminal input" autocorrect="off" autocapitalize="off"
                spellcheck="false" enterkeyhint="send"></textarea>
      <button type="submit" disabled>Send</button>
    </div>`;
  const field = form.querySelector('textarea'), submit = form.querySelector('[type=submit]');
  if (agent) {
    field.setAttribute('aria-label', 'Message agent');
    field.title = 'Enter to send · Shift+Enter for a new line';
    submit.setAttribute('aria-label', 'Send message');
    submit.title = 'Send message (Enter)';
    submit.innerHTML = icon('up');
  }
  const resize = () => {
    const before = field.offsetHeight;
    if (!before) return;
    field.style.height = 'auto';
    field.style.height = (field.scrollHeight + (agent ? 0 : 2)) + 'px';
    if (before !== field.offsetHeight) scheduleTerminalFit();
  };
  field.addEventListener('input', resize);
  // A panel resize or phone rotation can rewrap a draft without an input
  // event. Ignore height-only changes caused by resizing the field itself.
  let width = 0;
  new ResizeObserver(([entry]) => {
    const next = entry.contentRect.width;
    if (next && next !== width && field.value) resize();
    width = next;
  }).observe(field);
  const completeCommand = agent ? window.AgentCommands?.wire(form, field, terminal) : null;
  wireMessageEnter(form, field, completeCommand);
  return {form, field, submit, resize};
}

// A robot-menu selection creates a fresh chat. No pre-launch composer.
async function startAgentChat(kind) {
  if (newChat.disabled || !agentIcons.has(kind)) return;
  const source = activeAgentTerm();
  rememberAgentKind(kind);
  newChat.disabled = true;
  try {
    const t = await openTerminal(null, kind);
    if (t && source) source.nextKind = null;
  } finally {
    newChat.disabled = false;
  }
}

/* Each terminal owns its unsent draft, including while input is hidden. */
function wireTerminalInput(t) {
  const agent = agentIcons.has(t.kind);
  const {form, field, submit, resize} = makeTerminalInput(agent, t);
  if (agent) {
    t.commandPanel = window.AgentCommands?.wirePanel?.(t, field);
    form.querySelector('.terminal-compose').insertAdjacentHTML('beforebegin',
      '<div class="handoff-note" role="status" hidden><span></span><button type="button">Cancel</button></div>');
    form.querySelector('.handoff-note button').onclick = () => {
      t.nextKind = t.handoff = null;
      syncChatControls();
      field.focus();
    };
  }
  form.insertAdjacentHTML('afterbegin', `
    <div class="terminal-keys">
      <button type="button" data-key="esc">Esc</button>
      <button type="button" data-key="tab">Tab</button>
      <button type="button" data-key="up" aria-label="Up arrow">↑</button>
      <button type="button" data-key="down" aria-label="Down arrow">↓</button>
      <button type="button" data-key="interrupt">Ctrl+C</button>
      <button type="button" data-key="enter">Enter</button>
    </div>
    <div class="terminal-connection" role="status" hidden>
      <span></span><button type="button" hidden>Reconnect</button>
      <button class="review-setup" type="button" hidden>Review setup</button>
    </div>`);
  t.host.appendChild(form);
  const status = form.querySelector('.terminal-connection');
  const reconnect = status.querySelector('button');
  const review = status.querySelector('.review-setup');
  review.onclick = () => window.AgentChat.reveal(t);
  if (claudeStarting(t)) {
    const watch = t.term.onWriteParsed(() => {
      if (!claudeStarting(t) || t.setupRequired) return watch.dispose();
      const b = t.term.buffer.active;
      let text = '';
      for (let row = 0; row < t.term.rows; row++) {
        text += b.getLine(b.baseY + row)?.translateToString(true) || '';
      }
      if (/Quicksafetycheck:|Yes,Itrustthisfolder|Yes,Iaccept|Entertoconfirm/i.test(text.replace(/\s+/g, ''))) {
        t.setupRequired = true;
        t.updateInput();
      }
    });
  }
  const keys = {esc:'\x1b', tab:'\t', up:'\x1b[A', down:'\x1b[B', interrupt:'\x03', enter:'\r'};
  let busy = false;
  field.placeholder = agent ? 'Message ' + agentNames[t.kind] + '…' : 'Type a command';
  const canSend = () => t.alive && t.ws?.readyState === WebSocket.OPEN;
  const updateSubmit = () => {
    submit.disabled = busy || !!t.commandPanel?.question ||
      (!t.nextKind && (!canSend() || claudeStarting(t) || !!t.codexLocked)) ||
      !(agent ? field.value.trim() : field.value);
  };
  t.updateInput = () => {
    const connected = canSend();
    if (agent) form.hidden = !t.alive;
    field.disabled = !t.nextKind && (!t.alive || !!t.codexLocked);
    // Avoid summoning a second soft keyboard over xterm's invisible input.
    const nativeInput = agent && !t.host.classList.contains('chatting');
    t.term.textarea.inputMode = phoneView.matches && !nativeInput ? 'none' : 'text';
    updateSubmit();
    for (const key of form.querySelectorAll('[data-key]')) key.disabled = !connected;
    const setup = connected && claudeStarting(t) && !t.commandPanel?.question;
    review.hidden = !setup || !t.setupRequired;
    status.hidden = connected && !setup;
    reconnect.hidden = !t.alive || t.ws?.readyState !== WebSocket.CLOSED;
    status.querySelector('span').textContent = !t.alive ? 'Terminal closed' :
      setup ? (t.setupRequired ? 'Claude needs your decision.' : 'Starting Claude…') :
      connected ? '' : reconnect.hidden ? 'Connecting…' : 'Disconnected';
    if (activeTerm === t.id) scheduleTerminalFit();
  };
  reconnect.onclick = () => connectTerminal(t);
  field.addEventListener('input', updateSubmit);
  field.addEventListener('keydown', event => {
    if (!agent && event.key === 'Escape' && !event.isComposing && !phoneView.matches) t.term.focus();
  });
  form.addEventListener('click', event => {
    const key = event.target.dataset.key;
    if (key && canSend() && t.id === activeTerm) t.ws.send(keys[key]);
  });
  form.onsubmit = async event => {
    event.preventDefault();
    if (!submit.disabled) await t.sendDraft();
  };
  t.sendDraft = async initial => {
    if (busy || t.id !== activeTerm) return;
    if (initial !== undefined) {
      field.value = initial;
      resize();
    }
    const text = field.value;
    if (!phoneView.matches && !claudeStarting(t)) field.focus({preventScroll:true});
    busy = true;
    updateSubmit();
    try {
      if (t.nextKind) {
        const target = await continueWithAgent(t, t.nextKind);
        if (!target) return;
        // Move the draft before waiting for the new CLI. Trust and setup screens
        // can delay submission, and the draft must still be editable afterwards.
        if (field.value === text) field.value = '';
        return await target.sendDraft(text);
      }
      if (agent) await sendPromptToAgent(text, {terminal:t, direct:true, kind:t.kind});
      else {
        if (!canSend()) return;
        t.term.paste(text);
        t.ws.send('\r');
        t.term.scrollToBottom();
      }
      if (field.value === text) field.value = '';
      resize();
    } catch (err) {
      if (!claudeStarting(err.terminal)) flash('Could not send. ' + errText(err));
    } finally {
      busy = false;
      updateSubmit();
    }
  };
}

function resumePhoneTerminal() {
  if (document.hidden || !phoneView.matches) return;
  const current = findTerm(activeTerm);
  if (current) connectTerminal(current);
  scheduleTerminalFit();
}
document.addEventListener('visibilitychange', resumePhoneTerminal);
window.addEventListener('online', resumePhoneTerminal);
window.addEventListener('pageshow', resumePhoneTerminal);
phoneView.addEventListener('change', () => { for (const t of terms) t.updateInput(); });
