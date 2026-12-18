/* Local activity across the notebook, saved agent conversations and Git. */
window.Timeline = (() => {
  const el = id => document.getElementById('timeline-' + id);
  const html = escapeHtml;
  const leaf = path => path.split('/').pop() || '/';
  const shortPath = path => path.length <= 54 ? path : '…/' + path.split('/').slice(-3).join('/');
  const date = e => e.at ? new Date(e.at * 1000).toLocaleDateString(undefined,
    {weekday: 'short', month: 'short', day: 'numeric', year: 'numeric'}) : 'Time unavailable';
  const time = e => e.at ? new Date(e.at * 1000).toLocaleTimeString(undefined, {hour12: false}) : '—';
  const cellLabel = e => e.cell ? 'Cell ' + (e.number || e.cell) : '';
  const join = parts => parts.filter(Boolean).join(' · ');
  const glyphs = new Map([['You','account'], ['Kernel','play'], ['Git','git'], ['MCP','plug'], ['Pi','pi'],
    ['Codex','code'], ['Project','folder'], ['Unknown','eye'], ['Observed','eye']]);
  const actor = e => '<span class="tl-actor">' + icon(glyphs.get(e.actor) || 'agent') + html(e.actor) + '</span>';
  const sessionName = sid => data.sessions.find(s => s.id === sid)?.name;
  const documentLabel = e => e.document ? join([leaf(e.document), cellLabel(e)]) : '';
  const pressed = (id, key, value) => {
    for (const button of el(id).querySelectorAll('button')) {
      button.setAttribute('aria-pressed', String(button.dataset[key] === value));
    }
  };
  let mode, order, scope, data, selected, opener, serial = 0;
  let visible = [];

  function open(connector = '') {
    opener = document.activeElement;
    mode = connector ? 'session' : 'folder';
    order = 'time';
    scope = {connector, folder: fileState.path || '', session: currentSession, document: active || ''};
    selected = null;
    el('cell').replaceChildren();
    el('back').classList.add('on');
    syncModals();
    el('mode').querySelector('button').focus();
    refresh();
  }

  function close() {
    ++serial;
    el('back').classList.remove('on');
    data = selected = null;
    visible = [];
    el('events').replaceChildren();
    el('detail').replaceChildren();
    syncModals();
    if (opener?.isConnected && opener.getClientRects().length) opener.focus();
    else document.getElementById('workspace-more').focus();
  }

  function updateScopes() {
    scope.folder = data.folder;
    const select = el('scope');
    let options;
    if (mode === 'session') options = data.sessions.map(s => new Option(s.name, s.id));
    else {
      const paths = mode === 'folder' ? data.folders : data.documents;
      options = paths.map(path => {
        const option = new Option(shortPath(path), path);
        option.title = path;
        return option;
      });
    }
    select.replaceChildren(...options);
    if (!options.length) select.add(new Option('No documents', ''));
    select.value = scope[mode];
    select.title = select.selectedOptions[0]?.title || select.selectedOptions[0]?.text || '';
    select.disabled = !options.length;
    const cells = new Map(data.events.filter(e => e.cell).map(e => [e.cell, cellLabel(e)]));
    const prev = el('cell').value;
    el('cell').replaceChildren(new Option('All cells', ''),
      ...Array.from(cells, ([id, label]) => new Option(label, id)));
    if (cells.has(prev)) el('cell').value = prev;
    el('cell').hidden = mode !== 'document' || !cells.size;
  }

  async function refresh() {
    const ticket = ++serial;
    el('events').setAttribute('aria-busy', 'true');
    pressed('mode', 'mode', mode);
    pressed('order', 'order', order);
    el('context').textContent = {folder:'Includes subfolders', session:'Across folders and agents',
      document:'Across sessions'}[mode];
    el('scope').disabled = true;
    el('cell').hidden = true;
    el('events').replaceChildren();
    el('detail').replaceChildren();
    el('count').textContent = 'Loading history…';
    el('status').textContent = '';
    const query = new URLSearchParams({mode, folder: scope.folder});
    if (mode !== 'folder') query.set(mode, scope[mode]);
    try {
      const result = await api('/api/timeline?' + query);
      if (ticket !== serial) return;
      data = result;
      if (scope.connector) {
        selected = data.events.findLast(e => e.connector === scope.connector);
        scope.connector = '';
      }
      updateScopes();
      el('status').textContent = data.warnings.join(' ') ||
        'Showing available records. Colored dots mark steps in the selected request.';
      render();
    } catch (err) {
      if (ticket !== serial) return;
      data = null;
      el('count').textContent = 'History unavailable';
      el('status').textContent = errText(err);
      el('scope').disabled = false;
    } finally {
      if (ticket === serial) el('events').removeAttribute('aria-busy');
    }
  }

  function switchMode(next, full = false) {
    if (next === mode && !full) return;
    const e = selected;
    if (next === 'document') {
      const paths = data?.documents || [];
      scope.document = [e?.document, active, scope.document].find(p => paths.includes(p)) || paths[0] || '';
    }
    if (next === 'session') {
      scope.session = data?.sessions.some(s => s.id === e?.session) ? e.session : currentSession;
    }
    if (full) order = 'request';
    mode = next;
    el('cell').value = '';
    refresh();
  }

  function row(e) {
    const related = e.group && e.group === selected.group;
    const target = documentLabel(e) || e.conversation || e.origins[0];
    return '<button class="tl-event' + (related ? ' tl-linked' : '') + '" data-event="' + e.id +
      '" aria-pressed="' + (selected === e) + '"><time>' + html(time(e)) + '</time>' +
      '<span class="tl-node"></span>' + actor(e) + '<span class="tl-description"><strong>' +
      html(e.title) + '</strong><small>' + html(join([target, mode === 'session' && e.folder && leaf(e.folder)])) +
      '</small></span></button>';
  }

  function render(restoreFocus = false) {
    if (!data) return;
    const cell = mode === 'document' && el('cell').value;
    visible = data.events.filter(e => !cell || e.cell === cell);
    selected = visible.find(e => e.id === selected?.id) || visible.at(-1);
    el('count').textContent = visible.length + (visible.length === 1 ? ' event' : ' events');
    const list = el('events');
    if (!visible.length) {
      list.innerHTML = '<p class="tl-empty">No recorded activity in this ' + mode + '.</p>';
      el('detail').innerHTML = '<p class="tl-empty">Try another ' + mode +
        ' or switch views. History shows saved evidence only.</p>';
      return;
    }
    const groups = new Map();
    for (const event of visible) {
      const key = order === 'request' && event.group || event.id;
      if (!groups.has(key)) groups.set(key, []);
      groups.get(key).push(event);
    }
    const blocks = [];
    let day;
    for (const steps of groups.values()) {
      const first = steps[0];
      if (date(first) !== day) {
        day = date(first);
        blocks.push('<h3 class="tl-day">' + html(day) + '</h3>');
      }
      if (order === 'request' && first.group) {
        blocks.push('<div class="tl-group"><div class="tl-row"><b>Agent request</b><span>' +
          steps.length + (steps.length === 1 ? ' step' : ' steps') + '</span></div>' +
          steps.map(row).join('') + '</div>');
      } else blocks.push(row(first));
    }
    list.innerHTML = blocks.join('');
    const chosen = list.querySelector('[aria-pressed=true]');
    if (restoreFocus) chosen.focus({preventScroll:true});
    chosen.scrollIntoView({block:'nearest'});
    details();
  }

  // Parse in an inert template. Only static content is shown inside an isolated
  // frame. No scripts, navigation, forms, network access or live document URLs.
  function parsePreview(source) {
    const template = document.createElement('template');
    template.innerHTML = source;
    const content = template.content;
    content.querySelectorAll('script,link,meta,base,iframe,frame,object,embed,form,template,noscript,foreignObject')
      .forEach(node => node.remove());
    for (const node of content.querySelectorAll('*')) {
      for (const attr of [...node.attributes]) {
        if (/^on|href|src|action|poster|background|ping|autofocus/i.test(attr.name)) node.removeAttribute(attr.name);
      }
    }
    return template;
  }

  function showPreview(e, version) {
    const versions = [parsePreview(e.before), parsePreview(e.after)];
    const slides = versions.map(t => [...t.content.querySelectorAll('section.slide, article.slide, [data-slide-id]')]);
    const count = Math.max(...slides.map(list => list.length));
    const selector = el('slide');
    if (count && !selector.options.length) {
      for (let i = 0; i < count; ++i) {
        const changed = slides[0][i]?.outerHTML !== slides[1][i]?.outerHTML;
        selector.add(new Option('Slide ' + (i + 1) + (changed ? ' · changed' : ''), i));
      }
      selector.selectedIndex = Math.max(0, [...selector.options].findIndex(o => o.text.endsWith('changed')));
      selector.hidden = false;
    }
    const side = version === 'before' ? 0 : 1;
    const template = versions[side];
    if (count) {
      const index = selector.selectedIndex;
      if (!slides[side][index]) {
        el('preview').textContent = 'This slide is absent in this version.';
        return;
      }
      slides[side].forEach((slide, i) => { if (i !== index) slide.remove(); });
    }
    const frame = document.createElement('iframe');
    frame.title = 'Static HTML revision';
    frame.setAttribute('sandbox', '');
    frame.referrerPolicy = 'no-referrer';
    frame.srcdoc = '<!doctype html><meta http-equiv="Content-Security-Policy" content="default-src ' +
      "'none'; style-src 'unsafe-inline'; form-action 'none'; base-uri 'none'" +
      '"><style>body{font:15px system-ui;margin:18px;overflow-wrap:anywhere}svg{max-width:100%}</style>' +
      template.innerHTML + (count ? '<style>body{counter-reset:slide ' + selector.selectedIndex + '}</style>' : '');
    el('preview').replaceChildren(frame);
  }

  function showVersion(e, version) {
    const htmlFile = /\.html?$/i.test(e.document);
    const code = version === 'before' ? e.before : e.after;
    if (el('versions')) pressed('versions', 'version', version);
    const box = el('preview');
    if (version === 'diff') {
      box.innerHTML = '<pre>' + e.diff.split('\n').map(line => '<span class="' +
        (line.startsWith('+') ? 'tl-add' : line.startsWith('-') ? 'tl-del' : '') + '">' +
        html(line) + '</span>').join('\n') + '</pre>';
    } else if (htmlFile && code && !e.shortened) showPreview(e, version);
    else {
      const pre = document.createElement('pre');
      pre.textContent = code || 'Empty revision';
      box.replaceChildren(pre);
    }
  }

  function related(e) {
    const links = new Map();
    function link(other, label) {
      if (other && other !== e && !links.has(other.id)) links.set(other.id, {other, label});
    }
    const sameDocument = visible.filter(x => e.document && x.document === e.document && x.cell === e.cell);
    for (const other of visible) {
      if (e.retrievals?.some(id => other.retrievals?.includes(id))) link(other, 'Same MCP retrieval');
      if (e.snapshot && e.snapshot === other.snapshot && e.cell === other.cell && e.document === other.document)
        link(other, 'Output receipt');
      if (e.run && e.run === other.run &&
          ((e.document && e.document === other.document) || (e.project && e.project === other.project)))
        link(other, 'Same execution');
      if (e.recording && e.recording === other.recording) link(other, 'Same recording');
      if (e.group && e.group === other.group) link(other, 'Same request');
    }
    const pos = sameDocument.indexOf(e);
    if (pos >= 0) {
      link(sameDocument[pos-1], 'Previous activity');
      link(sameDocument[pos+1], 'Next activity');
    }
    return [...links.values()].map(({other, label}) =>
      '<button class="tl-link" data-event="' + other.id + '">' + icon(other.kind === 'run' ? 'play' : 'history') +
      '<span><small>' + label + ' · ' + html(time(other)) + '</small><strong>' + html(other.title) +
      '</strong></span>' + icon('chevron') + '</button>').join('');
  }

  function retrievalDetails(e) {
    let source;
    try { source = JSON.parse(e.body); } catch { return '<p class="tl-body">' + html(e.body) + '</p>'; }
    const row = (label, value) => value ? '<dt>' + label + '</dt><dd>' + html(value) + '</dd>' : '';
    return '<dl class="tl-retrieval">' +
      row('Dataset', source.dataset) + row('Version', source.version) + row('Endpoint', source.endpoint) +
      row('Arguments', JSON.stringify(source.arguments, null, 2)) + row('SHA-256', source.sha256) + '</dl>';
  }

  function details() {
    const e = selected, panel = el('detail');
    const links = related(e);
    const missingReply = e.kind === 'request' && !visible.some(other =>
      e.group && e.group === other.group && other.kind === 'reply');
    const full = (e.group || e.recording) && mode !== 'session' && data.sessions.some(s => s.id === e.session);
    const target = e.destination && data.documents.includes(e.destination);
    const actions = links || full || target ? '<div class="tl-links"><h3>Related activity</h3>' + links +
      (target ? '<button class="tl-full" data-destination>View history of ' + html(leaf(e.destination)) + ' ↗</button>' : '') +
      (full ? '<button class="tl-full" data-full>View in ' + html(sessionName(e.session)) + ' ↗</button>' : '') +
      '</div>' : '';
    const versions = e.before !== undefined && (e.before || e.after);
    const compare = versions && (e.before || e.kind === 'edit' || e.kind === 'comparison');
    const controls = compare ? '<div class="tl-switch" id="timeline-versions" role="group" aria-label="Compare versions">' +
      '<button data-version="before">Before</button><button data-version="after">After</button>' +
      (e.diff ? '<button data-version="diff">Diff</button>' : '') + '</div>' : '';
    const evidence = [e.origins.join(' + '), e.conversation, e.snapshot && 'Snapshot ' + e.snapshot, e.run && 'Run ' + e.run,
      e.kind === 'mcp' ? 'Recorded by the connector in this session. Arguments may be redacted or shortened.' :
      e.retrievals?.length ? 'Linked by a saved MCP receipt. Downstream references are inferred from Python variable use.' :
      e.kind === 'comparison' ? 'The recording shows changes between observations. It does not establish authorship.' :
      e.group ? 'Grouped using a recorded request or a turn in the agent conversation.' :
      'No verified request link. This activity is shown separately.'].filter(Boolean);
    panel.innerHTML = '<div class="tl-row">' + actor(e) + '<small>' + html(join([date(e), time(e)])) + '</small></div>' +
      '<h2>' + html(e.title) + '</h2><p class="tl-trail" title="' + html(e.document || e.folder) + '">' +
      html(join([sessionName(e.session), shortPath(e.document || e.folder), cellLabel(e)])) + '</p>' +
      (e.kind === 'mcp' ? retrievalDetails(e) :
        e.body && e.body !== e.title ? '<p class="tl-body">' + html(e.body) + '</p>' : '') +
      (e.kind === 'mcp' && e.saved ? '<button data-import-result>' + icon('notebook') + 'Send to notebook</button>' +
        '<button data-save-result>' + icon('database') + 'Save to catalog</button>' :
        e.kind === 'mcp' && e.status === 'completed' ? '<p class="tl-trail">Metadata only. Enable Save results in Connectors before retrieving again.</p>' : '') +
      (missingReply ? '<p class="tl-trail">No saved reply is linked to this request in this view.</p>' : '') +
      (versions ? '<div class="tl-row"><h3>' + (e.kind === 'run' ? 'Executed source' : 'Revision') +
        '</h3>' + controls + '</div><select id="timeline-slide" aria-label="Slide by position" hidden></select>' +
        '<div id="timeline-preview"></div>' : '') +
      (e.shortened ? '<p>Shortened for display.</p>' : '') + actions +
      '<details><summary>How this was linked</summary>' + evidence.map(t => '<p>' + html(t) + '</p>').join('') + '</details>';
    const save = panel.querySelector('[data-save-result]');
    if (save) save.onclick = () => DataCatalog.open(e);
    const send = panel.querySelector('[data-import-result]');
    if (send) send.onclick = async () => {
      const notebook = activeTab(), path = active, session = currentSession;
      if (!notebook || !isNotebookTab()) { flash('Open a notebook first.'); return; }
      send.disabled = true;
      try {
        await flushNotebook(notebook);
        if (path !== active || session !== currentSession || e.session !== currentSession) throw new Error('Session changed.');
        const cell = await api('/api/connectors/activity/' + encodeURIComponent(e.retrievals[0]) + '/import' + nbq(),
          {method:'POST', body:JSON.stringify({})});
        if (path !== active || session !== currentSession) return;
        close();
        requestCellFocus(cell.id, 'center');
        await load();
        flash('Run the new cell to load ' + cell.variable);
      } catch (err) { flash(errText(err)); }
      finally { send.disabled = false; }
    };
    if (versions) {
      showVersion(e, e.diff && !/\.html?$/i.test(e.document) ? 'diff' : 'after');
      el('slide').onchange = () => showVersion(e, panel.querySelector('[data-version="before"][aria-pressed=true]') ? 'before' : 'after');
    }
    panel.scrollTop = 0;
  }

  el('scope').onchange = event => {
    scope[mode] = event.target.value;
    el('cell').value = '';
    refresh();
  };
  el('cell').onchange = () => render();
  el('back').addEventListener('click', event => {
    const button = event.target.closest('button');
    if (!button) return;
    const key = button.dataset;
    if (key.mode) switchMode(key.mode);
    if (key.order) {
      order = key.order;
      pressed('order', 'order', order);
      if (!el('events').hasAttribute('aria-busy')) render();
    }
    if (key.event) {
      selected = visible.find(e => e.id === key.event);
      render(true);
    }
    if (key.version) showVersion(selected, key.version);
    if ('destination' in key) {
      scope.document = selected.destination;
      mode = 'document';
      el('cell').value = '';
      refresh();
    }
    if ('full' in key) switchMode('session', true);
  });
  return {open, close, refresh};
})();
