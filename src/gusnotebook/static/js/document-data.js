/* Each document owns a set of references. Opening the picker never registers new sources. */
window.DocumentData = (() => {
  const el = id => document.getElementById('inputs-' + id);
  const endpoint = path => '/api/data/document?' + new URLSearchParams({path});
  const leaf = path => path.split('/').pop() || '/';
  const parent = path => path.slice(0, path.lastIndexOf('/')) || '/';
  const join = (root, path) => path ? root.replace(/\/$/, '') + '/' + path : root;
  let target, session, sources, folder, entries, chosen, next, revision = 0, badge = 0, supported = false;
  const source = () => sources.find(s => s.id === el('source').value);

  function showCount(button, count) {
    const number = button.querySelector('b');
    number.textContent = count || '';
    number.hidden = !count;
    button.classList.toggle('has-inputs', !!count);
    button.title = count ? 'Agent data · ' + count + ' selected' : 'Choose data for the agent';
    button.setAttribute('aria-label', count ? 'Data, ' + count + ' selected' : 'Data');
  }

  async function sync() {
    const seq = ++badge, tab = activeTab();
    const html = tab?.kind === 'text' && ['htm','html'].includes(tab.language);
    document.getElementById('html-data').hidden = !html;
    if (!html && tab?.kind !== 'notebook') return;
    const button = document.getElementById(html ? 'html-data' : 'nb-data');
    showCount(button, tab.dataCount);
    try {
      const response = await api(endpoint(tab.path) + '&count=1');
      supported = true;
      if (seq === badge && tab === activeTab()) showCount(button, tab.dataCount = response.count);
    } catch (err) {
      if (seq === badge) button.title = errText(err);
    }
  }

  function error(message = '') {
    el('error').hidden = !message;
    el('error').textContent = message;
  }

  function close() {
    revision++;
    el('back').classList.remove('on');
    syncModals();
  }

  async function open() {
    const seq = ++revision;
    target = active;
    session = currentSession;
    sources = [];
    chosen = new Map();
    folder = null;
    entries = [];
    el('title').textContent = 'Data · ' + leaf(target);
    el('source').replaceChildren();
    el('path').value = el('filter').value = '';
    el('list').textContent = 'Loading…';
    el('save').disabled = el('current').disabled = el('up').disabled = el('go').disabled = true;
    error();
    selections();
    el('back').classList.add('on');
    syncModals();
    try {
      const [settings, catalog] = await Promise.all([api(endpoint(target)), api('/api/data/sources')]);
      if (seq !== revision) return;
      supported = true;
      chosen = new Map(settings.inputs.map(item => [item.path, item]));
      selections();
      sources = catalog.sources;
      const group = document.createElement('optgroup');
      group.label = 'Data catalog';
      for (const row of sources) {
        const option = new Option(row.name, row.id);
        option.title = row.path;
        group.append(option);
      }
      if (sources.length) el('source').append(group);
      el('source').add(new Option('Browse this computer', ''));
      const first = sources.find(s => s.default) || sources[0];
      el('source').value = first?.id || '';
      el('save').disabled = el('go').disabled = false;
      el('source').focus();
      navigate(first?.path || parent(target));
    } catch (err) { if (seq === revision) { el('list').textContent = ''; error(errText(err)); } }
  }

  function covered(path) {
    return [...chosen.values()].some(row => row.folder && path !== row.path &&
      path.startsWith(row.path.replace(/\/$/, '') + '/'));
  }

  function toggle(item) {
    if (chosen.has(item.path)) chosen.delete(item.path);
    else chosen.set(item.path, item);
    selections();
    checks();
  }

  function selections() {
    el('clear').hidden = !chosen.size;
    el('count').textContent = chosen.size ? 'Only selected data · ' + chosen.size : 'No data restrictions';
    const list = el('selected');
    list.replaceChildren();
    const names = new Map();
    for (const path of chosen.keys()) names.set(leaf(path), (names.get(leaf(path)) || 0) + 1);
    for (const item of chosen.values()) {
      const button = document.createElement('button');
      button.className = 'di-chip';
      button.title = item.path;
      button.setAttribute('aria-label', 'Remove ' + item.path);
      const label = document.createElement('span');
      label.textContent = names.get(leaf(item.path)) > 1 ? item.path : leaf(item.path);
      button.innerHTML = icon(item.folder ? 'folder' : 'text');
      button.append(label);
      button.insertAdjacentHTML('beforeend', icon('close'));
      button.onclick = () => toggle(item);
      list.append(button);
    }
  }

  function checks() {
    for (const control of el('dialog').querySelectorAll('input[type=checkbox]')) {
      const path = control.dataset.path;
      const inherited = path && covered(path);
      control.disabled = !path || !!inherited;
      control.checked = !!inherited || chosen.has(path);
      control.title = inherited ? 'Included in a selected folder' : '';
    }
  }

  function ref(path, folder) {
    const item = {path, folder};
    if (source()) item.source = source().id;
    return item;
  }

  async function navigate(path, more = false) {
    const seq = ++revision, root = source();
    error();
    el('current').disabled = el('up').disabled = true;
    el('current').dataset.path = '';
    folder = null;
    el('path').value = path;
    if (!more) {
      el('filter').value = '';
      entries = [];
      el('list').scrollTop = 0;
    }
    el('list').textContent = 'Loading…';
    try {
      let above;
      if (root) {
        if (path !== root.path && !path.startsWith(root.path.replace(/\/$/, '') + '/'))
          throw new Error('Choose a folder in this source, or select Browse this computer.');
        const params = {source:root.id, path:path.slice(root.path.length).replace(/^\//,''), offset:entries.length};
        if (more && next) params.cursor = next;
        const page = await api('/api/data/list?' + new URLSearchParams(params));
        if (seq !== revision) return;
        entries.push(...page.items.map(row => ({...row, path:join(root.path, row.path)})));
        next = page.more ? page.cursor || true : false;
        above = path !== root.path && parent(path);
      } else {
        const data = await api('/api/files?' + new URLSearchParams({path}));
        if (seq !== revision) return;
        path = data.path;
        above = data.parent;
        entries = data.entries.map(row => ({...row, folder:row.kind === 'dir'}));
        next = false;
      }
      folder = path;
      el('path').value = path;
      el('path').scrollLeft = el('path').scrollWidth;
      el('up').disabled = !above;
      el('up').onclick = () => navigate(above);
      el('current').dataset.path = path;
      el('current').onchange = () => toggle(ref(path, true));
      draw();
    } catch (err) {
      if (seq === revision) { el('list').textContent = ''; error(errText(err)); }
    }
  }

  function draw() {
    if (!folder) return;
    const list = el('list'), query = el('filter').value.trim().toLowerCase();
    list.replaceChildren();
    for (const entry of entries) {
      if (!entry.name.toLowerCase().includes(query)) continue;
      const row = document.createElement('div');
      row.className = 'di-row';
      const check = document.createElement('input');
      check.type = 'checkbox';
      check.dataset.path = entry.path;
      check.setAttribute('aria-label', 'Select ' + entry.name);
      check.onchange = () => toggle(ref(entry.path, entry.folder));
      const button = document.createElement('button');
      button.title = entry.path;
      button.innerHTML = icon(entry.folder ? 'folder' : 'text') + '<span>' + escapeHtml(entry.name) +
        '</span>' + (entry.folder ? icon('chevron') : '<small>' + fmtSize(entry.size) + '</small>');
      button.onclick = () => entry.folder ? navigate(entry.path) : check.click();
      row.append(check, button);
      list.append(row);
    }
    if (!list.childElementCount) list.textContent = query ? 'No matches in this folder.' : 'Empty folder';
    if (next) {
      const more = document.createElement('button');
      more.className = 'tb';
      more.textContent = 'Show more';
      more.onclick = () => navigate(folder, true);
      list.append(more);
    }
    checks();
  }

  async function save() {
    const seq = ++revision;
    if (currentSession !== session || active !== target) return error('The active document changed. Reopen Data.');
    el('save').disabled = true;
    try {
      await api(endpoint(target), {method:'POST', body:JSON.stringify({inputs:[...chosen.values()]})});
      if (seq === revision) { close(); sync(); }
    } catch (err) { error(errText(err)); }
    finally { el('save').disabled = false; }
  }

  el('source').onchange = () => navigate(source()?.path || parent(target));
  el('go').onclick = () => navigate(el('path').value.replace(/\/+$/, '') || '/');
  el('path').onkeydown = e => { if (e.key === 'Enter') el('go').click(); };
  el('filter').oninput = draw;
  el('clear').onclick = () => { chosen.clear(); selections(); checks(); };
  el('save').onclick = save;
  return {open, close, sync, get supported() { return supported; }};
})();
