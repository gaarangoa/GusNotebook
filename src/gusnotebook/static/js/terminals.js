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
}

/** The server infers project context from this directory, never the active tab. */
async function openTerminal(cwd, kind, project = null, resume = null) {
  const root = project?.path || cwd || fileState.path;
  let data;
  try {
    data = await api('/api/terminals' + (isNotebookTab() ? nbq() : ''), {
      method: 'POST',
      body: JSON.stringify({...(root ? {cwd: root} : {}), kind, ...(project ? {project: project.id} : {}), ...(resume ? {resume} : {})}),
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

  const wsQuery = currentSession
    ? '?' + new URLSearchParams({session: currentSession}) : '';
  const ws = new WebSocket(
    wsProto + '//' + location.host + BASE + '/ws/' + info.id + wsQuery);
  ws.binaryType = 'arraybuffer';
  t.ws = ws;
  ws.onopen = () => {
    fitTerm();
  };
  ws.onmessage = (ev) => term.write(
    ev.data instanceof ArrayBuffer ? new Uint8Array(ev.data) : ev.data);
  term.onData(d => { if (ws.readyState === WebSocket.OPEN) ws.send(d); });

  focusTerm(info.id);
  return t;
}

function focusTerm(id) {
  const t = findTerm(id);
  if (!t) return;
  activeTerm = id;
  for (const other of terms) other.host.classList.toggle('on', other.id === id);
  renderTermTabs();
  fitTerm();
  t.term.focus();
}

function activeAgentTerm() {
  const t = findTerm(activeTerm);
  return t && agentIcons.has(t.kind) ? t : null;
}

function waitForTermSocket(t) {
  if (!t || !t.ws) return Promise.reject(new Error('No agent terminal is open'));
  if (t.ws.readyState === WebSocket.OPEN) return Promise.resolve(t);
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

async function sendPromptToAgent(text) {
  let t = activeAgentTerm();
  // A notebook/HTML request must not go to an unrelated project's agent just
  // because that terminal happens to be selected on the right.
  if (t?.project && !ProjectWorkspace.ownsDocument(t.project, active)) {
    t = terms.find(candidate => candidate.alive && !candidate.project &&
      agentIcons.has(candidate.kind)) || null;
  }
  if (!t) {
    const kind = document.getElementById('agent-kind').value || 'claude';
    t = await openTerminal(null, kind);
  }
  await waitForTermSocket(t);
  if (t.kind === 'pi') await waitForPiInput(t);
  focusTerm(t.id);
  t.ws.send('\x1b[200~' + text + '\x1b[201~\r');
  return t;
}

/** Close a session for good — this one does kill the Claude running in it. */
async function closeTerminal(id, ev) {
  if (ev) ev.stopPropagation();
  const i = terms.findIndex(t => t.id === id);
  if (i === -1) return;
  const t = terms[i];
  try { if (t.ws) t.ws.close(); } catch (e) {}
  t.term.dispose();
  t.host.remove();
  terms.splice(i, 1);
  try {
    await api('/api/terminals/' + id, {method: 'DELETE'});
  } catch (err) { /* gone either way */ }
  if (activeTerm === id) {
    const visible = terms;
    const next = visible[Math.min(i, visible.length - 1)];
    activeTerm = next ? next.id : null;
    if (next) focusTerm(next.id); else renderTermTabs();
  } else {
    renderTermTabs();
  }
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
