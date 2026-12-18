/* The tree is populated only as folders open. File contents never enter the listing. */
window.DataCatalog = (() => {
  const el = id => document.getElementById('catalog-' + id);
  const get = (action, query = {}) => api('/api/data/' + action + '?' + new URLSearchParams(query));
  const post = (action, body) => api('/api/data/' + action, {method: 'POST', body: JSON.stringify(body)});
  const html = escapeHtml;
  const stamp = seconds => new Date(seconds * 1000).toLocaleString(undefined, {dateStyle:'medium', timeStyle:'short'});
  const children = new Map();
  const key = (id, path) => id + '/' + path;
  const source = id => sources.find(s => s.id === id);
  const preferred = () => sources.find(s => s.default);
  let sources = [], selected, folder = '', files = [], editing, event, serial = 0, timer;

  function error(message = '') {
    el('error').hidden = !message;
    el('error').textContent = message;
  }

  function view(id, title) {
    ++serial;
    clearTimeout(timer);
    error();
    for (const pane of ['browser', 'source', 'export']) el(pane).hidden = id !== pane;
    el('dialog').classList.toggle('dc-wide', id === 'browser');
    el('add').hidden = el('refresh').hidden = id !== 'browser';
    el('title').textContent = title;
  }

  function close() {
    ++serial;
    clearTimeout(timer);
    el('back').classList.remove('on');
    event = null;
    syncModals();
  }

  async function open(retrieval = null) {
    event = retrieval;
    if (event && event.session !== currentSession) {
      flash('Switch to the original session to save this result.');
      return;
    }
    selected = null;
    folder = '';
    el('search').value = '';
    view(event ? 'export' : 'browser', event ? 'Save to catalog' : 'Data catalog');
    el('tree').replaceChildren();
    el('files').replaceChildren();
    el('details').hidden = el('toolbar').hidden = el('table').hidden = el('more').hidden = true;
    el('content').hidden = false;
    el('status').textContent = 'Loading…';
    el('destination').replaceChildren();
    el('preview').textContent = '';
    el('save').disabled = true;
    el('back').classList.add('on');
    if (event) el('filename').value = 'incoming/' + event.connector + '-' + event.retrievals[0] + '.json';
    syncModals();
    await refresh();
  }

  async function refresh(id) {
    const ticket = ++serial;
    error();
    try {
      const result = await get('sources');
      if (ticket !== serial) return;
      sources = result.sources;
      children.clear();
      if (event) return exportForm(id);
      view('browser', 'Data catalog');
      const row = source(id) || source(selected) || preferred() || sources[0];
      if (!row) {
        el('tree').replaceChildren();
        el('location').textContent = '';
        el('files').replaceChildren();
        el('table').hidden = el('more').hidden = el('details').hidden = el('toolbar').hidden = true;
        el('content').hidden = false;
        el('status').textContent = 'Add a local folder or mounted drive to browse your data.';
        el('add').focus();
        return;
      }
      el('toolbar').hidden = false;
      if (row.id === selected && !id) list();
      else select(row.id, '');
    } catch (err) { if (ticket === serial) error(errText(err)); }
  }

  function edit(row) {
    editing = row;
    view('source', row ? 'Edit source' : 'Add source');
    el('path').value = row?.path || '';
    el('path').readOnly = !!row;
    el('name').value = row?.name || '';
    el('browse').hidden = !!row;
    el('remove').hidden = !row;
    el('apply').textContent = row ? 'Save' : 'Add source';
    el('writable').checked = row ? row.writable : !!event || !preferred();
    el('default').checked = !!row?.default;
    checkMode();
    el(row ? 'name' : 'path').focus();
  }

  function checkMode() {
    const writable = el('writable').checked;
    const required = !preferred() || editing?.default;
    el('default').disabled = !writable || !!required;
    el('default').checked = writable && (required || el('default').checked);
  }

  async function manage(remove = false) {
    if (remove && !await askConfirm('Remove ' + editing.name + '?', 'The folder and its files will stay on disk.', 'Remove')) return;
    const ticket = ++serial;
    el('apply').disabled = el('remove').disabled = true;
    try {
      const row = await post('sources', {action: remove ? 'remove' : editing ? 'edit' : 'add',
        id:editing?.id, path:el('path').value, name:el('name').value, writable:el('writable').checked,
        default:el('default').checked});
      if (ticket === serial) await refresh(remove ? null : row.id);
    } catch (err) { if (ticket === serial) error(errText(err)); }
    finally { el('apply').disabled = el('remove').disabled = false; }
  }

  function exportForm(id) {
    view('export', 'Save to catalog');
    const choices = sources.filter(row => row.writable);
    if (!choices.length) choices.push({id:'', name:'Add a writable folder'});
    el('destination').replaceChildren(...choices.map(row => new Option(row.name, row.id)));
    el('destination').value = source(id)?.writable ? id : preferred()?.id || '';
    preview();
    el(el('save').disabled ? 'new' : 'filename').focus();
  }

  function preview() {
    const dest = source(el('destination').value);
    el('preview').textContent = dest ? dest.path.replace(/\/$/, '') + '/' + el('filename').value : '';
    el('save').disabled = !dest;
  }

  async function save() {
    const ticket = ++serial;
    if (event.session !== currentSession) return error('Session changed.');
    el('save').disabled = true;
    try {
      const saved = await post('save', {retrieval:event.retrievals[0], source:el('destination').value, path:el('filename').value});
      if (ticket !== serial) return;
      close();
      flash('Saved ' + saved.absolute);
    } catch (err) { if (ticket === serial) error(errText(err)); }
    finally { el('save').disabled = false; }
  }

  function drawTree() {
    function branch(row, path, name) {
      const li = document.createElement('li');
      const line = document.createElement('div');
      line.className = 'dc-inline';
      const button = document.createElement('button');
      const current = selected === row.id && !el('search').value.trim();
      const expanded = current && (!path || folder === path || folder.startsWith(path + '/'));
      const glyph = !path ? 'database' : expanded ? 'folderOpen' : 'folder';
      button.className = 'agent-folder-overview';
      button.title = path || row.path + (row.writable ? '' : ' · Read-only');
      button.setAttribute('aria-pressed', current && folder === path);
      button.innerHTML = icon(glyph) + '<span class="agent-folder-name">' + html(name) + '</span>';
      if (!path && row.default) button.innerHTML += '<span title="Default save location" aria-label="Default save location">' + icon('star') + '</span>';
      if (!path && !row.writable) button.innerHTML += '<small>Read-only</small>';
      button.onclick = () => select(row.id, path);
      line.append(button);
      if (!path) {
        const more = document.createElement('button');
        more.className = 'strip-new';
        more.title = 'Edit ' + name;
        more.setAttribute('aria-label', more.title);
        more.innerHTML = icon('more');
        more.onclick = () => edit(row);
        line.append(more);
      }
      li.append(line);
      if (expanded) {
        const list = document.createElement('ul');
        const folders = children.get(key(row.id, path)) || [];
        const next = folder.slice(path ? path.length + 1 : 0).split('/')[0];
        if (path !== folder && next && !folders.some(f => f.name === next)) {
          list.append(branch(row, path ? path + '/' + next : next, next));
        }
        for (const item of folders) list.append(branch(row, item.path, item.name));
        if (list.childElementCount) li.append(list);
      }
      return li;
    }
    el('tree').replaceChildren(...sources.map(s => branch(s, '', s.name)));
  }

  function select(id, path) {
    clearTimeout(timer);
    selected = id;
    folder = path;
    el('search').value = '';
    list();
  }

  function showList() {
    el('details').hidden = true;
    el('content').hidden = el('toolbar').hidden = false;
    const location = el('location');
    location.textContent = el('search').value.trim() ? 'All sources' : [source(selected).name, folder].filter(Boolean).join(' / ');
    location.title = el('search').value.trim() ? '' : [source(selected).path, folder].filter(Boolean).join('/');
  }

  async function list(more = false) {
    const ticket = ++serial;
    const q = el('search').value.trim();
    error();
    showList();
    if (!more) {
      files = [];
      el('files').replaceChildren();
      el('content').scrollTop = 0;
      el('table').hidden = true;
      drawTree();
    }
    el('more').hidden = true;
    el('status').textContent = 'Loading…';
    try {
      const response = await get('list', q ? {q, offset:files.length} : {source:selected, path:folder, offset:files.length});
      if (ticket !== serial) return;
      files.push(...response.items);
      if (!q) {
        children.set(key(selected, folder), files.filter(f => f.folder));
        drawTree();
      }
      el('table').hidden = !files.length;
      for (const item of response.items) {
        const tr = el('files').insertRow();
        const name = document.createElement('button');
        const parent = item.path.slice(0, -item.name.length);
        name.innerHTML = icon(item.folder ? 'folder' : 'text') + '<span>' + html(item.name) +
          (q ? '<small>' + html((source(item.source)?.name || '') + ' / ' + parent) + '</small>' : '') + '</span>';
        name.title = item.path;
        name.onclick = () => item.folder ? select(item.source, item.path) : details(item, name);
        tr.insertCell().append(name);
        tr.insertCell().textContent = item.folder ? 'Folder' : item.name.includes('.') ? item.name.split('.').pop().toUpperCase() : 'File';
        tr.insertCell().textContent = fmtSize(item.size);
        tr.insertCell().textContent = new Date(item.modified * 1000).toLocaleDateString(undefined, {dateStyle:'medium'});
      }
      el('more').hidden = !response.more;
      el('status').textContent = [
        !files.length && (q ? 'No matching names.' : 'This folder is empty.'),
        response.truncated && 'Search limit reached. Some matches may be missing.',
        response.skipped && 'Some folders or files are unavailable.'
      ].filter(Boolean).join(' ');
    } catch (err) {
      if (ticket === serial) { el('status').textContent = ''; error(errText(err)); }
    }
  }

  async function details(item, opener) {
    const ticket = ++serial;
    error();
    const pane = el('details');
    el('toolbar').hidden = el('content').hidden = true;
    pane.hidden = false;
    pane.innerHTML = '<button class="tb" id="catalog-return">← Files</button><div id="catalog-info">Loading…</div>';
    el('return').onclick = () => { ++serial; error(); showList(); opener.focus(); };
    el('return').focus();
    try {
      const file = await get('info', {source:item.source, path:item.path});
      if (ticket !== serial) return;
      const meta = file.retrieval;
      const props = [['Size', file.size.toLocaleString() + ' bytes'], ['Modified', stamp(file.modified)],
        ['Registered', file.registered && stamp(file.registered)], ['Note', file.note],
        ['Rows', file.rows?.toLocaleString()], ['Columns', file.column_count], ['Schema', file.schema_error],
        ['Connector', meta?.connector], ['Tool', meta?.tool], ['Dataset', meta?.dataset], ['Version', meta?.version],
        ['Retrieved', meta && stamp(meta.at)], ['SHA-256', meta?.sha256]];
      el('info').innerHTML = '<div class="dc-inline"><h3>' + html(file.name) + '</h3>' +
        '<button class="strip-new" id="catalog-copy" aria-label="Copy path" title="Copy path">' + icon('copy') + '</button>' +
        '<button class="tb" id="catalog-insert">' + icon('notebook') + 'Insert into notebook</button></div>' +
        '<p>' + html(file.absolute) + '</p>' +
        (file.changed ? '<p>The file has changed since registration.</p>' : '') +
        '<dl>' + props.filter(([,v]) => v != null && v !== '').map(([k,v]) => '<dt>' + k + '</dt><dd>' + html(v) + '</dd>').join('') + '</dl>' +
        (meta ? '<details><summary>Original query</summary><pre>' + html(JSON.stringify(meta.arguments, null, 2)) + '</pre></details>' : '') +
        (file.columns ? '<h3>Schema</h3><dl>' + file.columns.map(c => '<dt>' + html(c.name) + '</dt><dd>' + html(c.type) + '</dd>').join('') +
          '</dl>' + (file.columns.length < file.column_count ? 'Showing the first 100 columns.' : '') : '');
      el('copy').onclick = () => copyText(file.absolute, 'Path copied');
      el('insert').onclick = () => insert(item, ticket);
    } catch (err) { if (ticket === serial) { el('info').textContent = ''; error(errText(err)); } }
  }

  async function insert(item, ticket) {
    const notebook = activeTab(), path = active, session = currentSession;
    if (!notebook || !isNotebookTab()) return error('Open a notebook first.');
    const button = el('insert');
    button.disabled = true;
    try {
      await flushNotebook(notebook);
      if (ticket !== serial || path !== active || session !== currentSession) return;
      const cell = await post('insert' + nbq(), {source:item.source, path:item.path});
      if (ticket !== serial || path !== active || session !== currentSession) return;
      close();
      requestCellFocus(cell.id, 'center');
      await load();
      flash('Run the new cell to load ' + cell.variable);
    } catch (err) { if (ticket === serial) error(errText(err)); else flash(errText(err)); }
    finally { button.disabled = false; }
  }

  function escape() {
    if (!el('source').hidden) {
      if (event) exportForm();
      else {
        view('browser', 'Data catalog');
        if (selected && !el('details').hidden) showList();
        if (selected && el('status').textContent === 'Loading…') list();
        el('add').focus();
      }
    } else if (!el('browser').hidden && !el('details').hidden) el('return').click();
    else close();
  }

  el('refresh').onclick = () => refresh();
  el('add').onclick = el('new').onclick = () => edit(null);
  el('writable').onchange = checkMode;
  el('browse').onclick = async () => {
    const picked = await openDirPicker(el('path').value || fileState.path, {mode:'directory', title:'Choose data folder'});
    if (picked) el('path').value = picked;
  };
  el('cancel').onclick = escape;
  el('remove').onclick = () => manage(true);
  el('source').onsubmit = e => { e.preventDefault(); manage(); };
  el('export').onsubmit = e => { e.preventDefault(); save(); };
  el('destination').onchange = el('filename').oninput = preview;
  el('search').oninput = () => { ++serial; clearTimeout(timer); timer = setTimeout(() => list(), 320); };
  el('more').onclick = () => list(true);
  return {open, close, escape};
})();
