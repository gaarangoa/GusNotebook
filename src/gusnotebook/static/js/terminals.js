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

const agentIcons = new Map([['claude', 'agent'], ['codex', 'code'], ['pi', 'pi']]);

function terminalFontSize(kind) {
  const size = AppAppearance.get().fontSize;
  return agentIcons.has(kind) ? Math.max(10, size - 1) : size;
}

function rememberAgentKind() {
  const kind = document.getElementById('agent-kind').value;
  try { localStorage.setItem(AGENT_KIND_KEY, kind); } catch (e) {}
}

function restoreAgentKind() {
  let kind = 'claude';
  try { kind = localStorage.getItem(AGENT_KIND_KEY) || kind; } catch (e) {}
  if (agentIcons.has(kind)) {
    document.getElementById('agent-kind').value = kind;
  }
}

function openSelectedAgent() {
  openTerminal(null, document.getElementById('agent-kind').value);
}

const wsProto = location.protocol === 'https:' ? 'wss:' : 'ws:';

function findTerm(id) { return terms.find(t => t.id === id); }

function renderTermTabs() {
  const visible = terms;
  document.getElementById('term-tabs').innerHTML = visible.map(t => `
    <div role="tab" data-kind="${escapeAttr(t.kind)}" tabindex="${t.id === activeTerm ? 0 : -1}" aria-selected="${t.id === activeTerm}" class="tterm ${t.id === activeTerm ? 'active' : ''} ${t.alive ? '' : 'dead'}"
         onclick="focusTerm('${t.id}')" title="${escapeAttr(t.cwd)}">
      <span class="ti">${icon(agentIcons.get(t.kind) || 'terminal')}</span>
      <span class="tn">${escapeHtml(t.label)}</span>
      <span class="tx" role="button" tabindex="0" aria-label="Close ${escapeAttr(t.label)} terminal" onclick="closeTerminal('${t.id}', event)">${icon('close')}</span>
    </div>`).join('');
  document.getElementById('term-empty').classList.toggle('off', visible.length > 0);
  if (phoneView.matches) {
    document.querySelector('#term-tabs .active')?.scrollIntoView({block:'nearest', inline:'nearest'});
  }
  for (const t of visible) t.updateInput?.();
}

/** The server infers project context from this directory, never the active tab. */
async function openTerminal(cwd, kind, project = null, resume = null, replaceTerminal = null) {
  const root = project?.path || cwd || fileState.path;
  const workspace = currentSession;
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
  const host = document.createElement('div');
  host.className = 'term-host';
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

  const t = {...info, term, fit, host, ws: null, piReady: !starting};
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
  focusTerm(info.id);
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
    if (activeTerm === t.id) fitTerm();
  };
  ws.onmessage = (ev) => t.term.write(
    ev.data instanceof ArrayBuffer ? new Uint8Array(ev.data) : ev.data);
  ws.onclose = () => { if (t.host.isConnected) t.updateInput(); };
}

function focusTerm(id) {
  const t = findTerm(id);
  if (!t) return;
  activeTerm = id;
  for (const other of terms) other.host.classList.toggle('on', other.id === id);
  renderTermTabs();
  fitTerm();
  if (!phoneView.matches) t.term.focus();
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

async function sendPromptToAgent(text, {terminal = promptAgent(active), cwd = null,
                                       kind = document.getElementById('agent-kind').value} = {}) {
  const path = active, workspace = currentSession;
  let t = terminal;
  if (!t) {
    t = await openTerminal(cwd, kind || 'claude');
  }
  await waitForTermSocket(t);
  if (t.kind === 'pi') await waitForPiInput(t);
  else if (!terminal) {
    // A fresh socket can connect before the CLI has switched its PTY to raw
    // input. Wait for bracketed paste, with a fallback for simpler clients.
    const deadline = Date.now() + 3000;
    while (!t.term.modes.bracketedPasteMode && t.alive && Date.now() < deadline) {
      await new Promise(resolve => setTimeout(resolve, 40));
    }
  }
  if (workspace !== currentSession || active !== path || findTerm(t.id) !== t ||
      !t.alive || !agentIcons.has(t.kind) || t.ws.readyState !== WebSocket.OPEN ||
      (t.project && !ProjectWorkspace.ownsDocument(t.project, path))) {
    throw new Error('The document or agent changed. Check the terminal and try again.');
  }
  ensurePanel('terminal');
  focusTerm(t.id);
  // Quoted document text must never be able to end a paste or send control keys.
  const clean = text.replace(/\r\n?/g, '\n').replace(/[\x00-\x08\x0b-\x1f\x7f-\x9f]/g, '');
  t.ws.send('\x1b[200~' + clean + '\x1b[201~\r');
  t.term.scrollToBottom();
  return t;
}

/** Close a session for good — this one does kill the Claude running in it. */
function detachTerminal(id) {
  const i = terms.findIndex(t => t.id === id);
  if (i === -1) return false;
  const t = terms[i];
  try { if (t.ws) t.ws.close(); } catch (e) {}
  t.term.dispose();
  t.host.remove();
  terms.splice(i, 1);
  if (activeTerm === id) {
    const visible = terms;
    const next = visible[Math.min(i, visible.length - 1)];
    activeTerm = next ? next.id : null;
    if (next) focusTerm(next.id); else renderTermTabs();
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
  try {
    // ?session=mine: another session's Claude keeps running server-side, but it
    // isn't this page's terminal and shouldn't appear in its tab strip.
    const data = await api('/api/terminals?session=mine');
    for (const info of data.terminals || []) attachTerm(info);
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
restoreAgentKind();
if (booted) bootTerminals();
else window.addEventListener('workspace-ready', bootTerminals, {once: true});

document.addEventListener('appearance-change', () => {
  for (const t of terms) {
    t.term.options.theme = AppAppearance.terminalTheme();
    t.term.options.fontSize = terminalFontSize(t.kind);
  }
  scheduleTerminalFit();
});

/* A native input for phone keyboards. Each terminal owns its unsent draft. */
function wireTerminalInput(t) {
  const form = document.createElement('form');
  form.className = 'terminal-input';
  form.autocomplete = 'off';
  form.innerHTML = `
    <div class="terminal-keys">
      <button type="button" data-key="esc">Esc</button>
      <button type="button" data-key="tab">Tab</button>
      <button type="button" data-key="up" aria-label="Up arrow">↑</button>
      <button type="button" data-key="down" aria-label="Down arrow">↓</button>
      <button type="button" data-key="interrupt">Ctrl+C</button>
      <button type="button" data-key="enter">Enter</button>
    </div>
    <div class="terminal-compose">
      <textarea class="terminal-draft" rows="1" aria-label="Terminal input" autocorrect="off" autocapitalize="off"
                spellcheck="false" enterkeyhint="send"></textarea>
      <button type="submit">Send</button>
    </div>
    <div class="terminal-connection" role="status" hidden>
      <span></span><button type="button" hidden>Reconnect</button>
    </div>`;
  t.host.appendChild(form);
  const field = form.querySelector('textarea');
  const submit = form.querySelector('[type=submit]');
  const status = form.querySelector('.terminal-connection');
  const reconnect = status.querySelector('button');
  const keys = {esc:'\x1b', tab:'\t', up:'\x1b[A', down:'\x1b[B', interrupt:'\x03', enter:'\r'};
  let busy = false, shiftEnter = false;
  field.placeholder = t.kind === 'shell' ? 'Type a command' : 'Message ' + t.label;
  const resize = () => {
    field.style.height = 'auto';
    field.style.height = (field.scrollHeight + 2) + 'px';
    if (activeTerm === t.id) scheduleTerminalFit();
  };
  const canSend = () => t.alive && t.ws?.readyState === WebSocket.OPEN;
  t.updateInput = () => {
    const connected = canSend();
    field.disabled = !t.alive;
    // Avoid summoning a second soft keyboard over xterm's invisible input.
    t.term.textarea.inputMode = phoneView.matches ? 'none' : 'text';
    submit.disabled = busy || !connected || !field.value;
    for (const key of form.querySelectorAll('[data-key]')) key.disabled = busy || !connected;
    status.hidden = connected;
    reconnect.hidden = !t.alive || t.ws?.readyState !== WebSocket.CLOSED;
    status.querySelector('span').textContent = !t.alive ? 'Terminal closed' :
      connected ? '' : reconnect.hidden ? 'Connecting…' : 'Disconnected';
    if (activeTerm === t.id && phoneView.matches) scheduleTerminalFit();
  };
  reconnect.onclick = () => connectTerminal(t);
  field.addEventListener('input', () => {
    submit.disabled = busy || !canSend() || !field.value;
    resize();
  });
  field.addEventListener('keydown', event => {
    shiftEnter = event.key === 'Enter' && event.shiftKey;
    if (event.key !== 'Enter' || event.shiftKey || event.isComposing || event.keyCode === 229) return;
    event.preventDefault();
    if (!event.repeat) form.requestSubmit();
  });
  // Some mobile IMEs report a line break without a corresponding keydown.
  field.addEventListener('beforeinput', event => {
    if (event.inputType !== 'insertLineBreak' || !event.cancelable || event.isComposing) return;
    if (shiftEnter) return;
    event.preventDefault();
    form.requestSubmit();
  });
  field.addEventListener('keyup', () => { shiftEnter = false; });
  form.addEventListener('click', event => {
    const key = event.target.dataset.key;
    if (key && !busy && canSend() && t.id === activeTerm) t.ws.send(keys[key]);
  });
  form.onsubmit = async event => {
    event.preventDefault();
    const text = field.value, socket = t.ws;
    if (!text || busy || !canSend() || t.id !== activeTerm) return;
    busy = true;
    t.updateInput();
    try {
      if (t.kind === 'pi') await waitForPiInput(t);
      if (!canSend() || t.ws !== socket || t.id !== activeTerm || !t.host.isConnected) return;
      // Honor the shell's paste mode. Agents expect one bracketed message,
      // including pasted newlines, followed by one explicit Return.
      if (t.kind === 'shell') t.term.paste(text);
      else socket.send('\x1b[200~' + text.replaceAll('\x1b', '') + '\x1b[201~');
      socket.send('\r');
      if (field.value === text) field.value = '';
      t.term.scrollToBottom();
      resize();
    } catch (err) {
      flash('Could not send. ' + errText(err));
    } finally {
      busy = false;
      t.updateInput();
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
