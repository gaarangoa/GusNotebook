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
  const cloud = row => row?.kind === 's3';
  const bucket = () => el('kind').value !== 'local';
  let transfer, cursor;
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
    event = transfer = null;
    syncModals();
  }

  async function open(retrieval = null) {
    transfer = null;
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
      el('find').hidden = !sources.some(cloud);
      if (event || transfer) return exportForm(id);
      view('browser', 'Data catalog');
      const row = source(id) || source(selected) || preferred() || sources[0];
      if (!row) {
        el('tree').replaceChildren();
        el('location').textContent = '';
        el('files').replaceChildren();
        el('table').hidden = el('more').hidden = el('details').hidden = el('toolbar').hidden = true;
        el('content').hidden = false;
        el('status').textContent = 'Add a local folder, mounted drive or S3 bucket to browse your data.';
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
    el('kind').disabled = !!row || transfer?.direction === 'download';
    el('kind').value = cloud(row) ? row.endpoint ? 'compatible' : 's3' : transfer?.direction === 'upload' ? 's3' : 'local';
    el('kind').querySelector('option[value="local"]').disabled = transfer?.direction === 'upload';
    el('region').value = row?.region || '';
    el('endpoint').value = row?.endpoint || '';
    el('endpoint').readOnly = !!row;
    el('remove').hidden = !row;
    el('apply').textContent = row ? 'Save' : 'Add source';
    configure();
    el(row ? 'name' : 'path').focus();
  }

  async function configure() {
    const ticket = ++serial, custom = el('kind').value === 'compatible';
    error();
    el('connection').textContent = '';
    el('browse').hidden = bucket() || !!editing;
    el('cloud').hidden = !bucket();
    el('path-label').textContent = bucket() ? 'Bucket or prefix' : 'Folder on this computer';
    el('path').placeholder = bucket() ? 's3://my-bucket/research/' : '/path/to/data';
    el('endpoint').parentElement.hidden = !custom;
    el('endpoint').disabled = !custom;
    el('endpoint').required = custom;
    el('profile').required = custom;
    el('writable').checked = editing ? editing.writable : !bucket() && (!!event || !!transfer || !preferred());
    el('default').checked = !!editing?.default;
    checkMode();
    if (!bucket()) return;
    const dropdown = el('profile');
    dropdown.replaceChildren(new Option(custom ? 'Select a profile' : 'Default credentials', ''));
    if (editing?.profile) dropdown.add(new Option(editing.profile, editing.profile, true, true));
    try {
      const result = await get('profiles');
      if (serial !== ticket) return;
      for (const profile of result.profiles) {
        if (profile !== editing?.profile) dropdown.add(new Option(profile, profile));
      }
      if (custom && !result.profiles.length && !editing) error('Configure a dedicated AWS profile on this computer for this endpoint.');
    } catch (err) { if (ticket === serial) error(errText(err)); }
  }

  function checkMode() {
    const writable = el('writable').checked;
    const required = !bucket() && (!preferred() || editing?.default);
    el('default').disabled = !writable || !!required;
    el('default').checked = writable && (required || el('default').checked);
  }

  function settings() {
    return {kind:bucket() ? 's3' : 'local', path:el('path').value, name:el('name').value,
      writable:el('writable').checked, default:el('default').checked, profile:el('profile').value,
      region:el('region').value, endpoint:el('kind').value === 'compatible' ? el('endpoint').value : ''};
  }

  async function testConnection() {
    if (!el('source').reportValidity()) return;
    const ticket = serial, data = settings();
    el('check').disabled = true;
    el('connection').textContent = 'Checking…';
    error();
    try {
      await post('check', data);
      if (ticket === serial && JSON.stringify(data) === JSON.stringify(settings())) el('connection').textContent = 'Connected';
    } catch (err) {
      if (ticket === serial) { el('connection').textContent = ''; error(errText(err)); }
    } finally { el('check').disabled = false; }
  }

  async function manage(remove = false) {
    if (remove && !await askConfirm('Remove ' + editing.name + '?', 'The folder and its files will stay on disk.', 'Remove')) return;
    const ticket = ++serial;
    el('apply').disabled = el('remove').disabled = true;
    try {
      const row = await post('sources', {...settings(), action:remove ? 'remove' : editing ? 'edit' : 'add', id:editing?.id});
      if (ticket === serial) await refresh(remove ? null : row.id);
    } catch (err) { if (ticket === serial) error(errText(err)); }
    finally { el('apply').disabled = el('remove').disabled = false; }
  }

  function exportForm(id) {
    const upload = transfer?.direction === 'upload';
    const action = transfer ? upload ? 'Upload' : 'Download' : 'Save';
    view('export', transfer ? action + (upload ? ' to S3' : ' to local folder') : 'Save to catalog');
    el('save').textContent = action;
    el('origin').hidden = !transfer;
    el('origin').textContent = transfer?.absolute || '';
    el('output-label').textContent = transfer ? 'File name or relative path' : 'JSON file';
    const choices = sources.filter(row => row.writable && (!transfer || cloud(row) === upload));
    const first = choices.find(row => row.id === id) || choices.find(row => row.default) || choices[0];
    if (!choices.length) choices.push({id:'', name:upload ? 'Add a writable bucket' : 'Add a writable folder'});
    el('destination').replaceChildren(...choices.map(row => new Option(row.name, row.id)));
    el('destination').value = first?.id || '';
    preview();
    el(el('save').disabled ? 'new' : 'filename').focus();
  }

  function preview() {
    const dest = source(el('destination').value);
    el('preview').textContent = dest ? dest.path.replace(/\/$/, '') + '/' + el('filename').value : '';
    el('save').disabled = !dest;
  }

  async function save() {
    const ticket = ++serial, button = el('save'), label = button.textContent;
    if ((event || transfer).session !== currentSession) return error('Session changed.');
    const dest = el('destination').value, filename = el('filename').value;
    const fields = el('export').querySelectorAll('button, input, select');
    for (const field of fields) field.disabled = true;
    button.textContent = transfer ? transfer.direction === 'upload' ? 'Uploading…' : 'Downloading…' : 'Saving…';
    error();
    try {
      const saved = transfer
        ? await post('transfer', {source:transfer.source, path:transfer.path, etag:transfer.etag, destination:dest, filename})
        : await post('save', {retrieval:event.retrievals[0], source:dest, path:filename});
      if (ticket === serial) {
        if (transfer) {
          transfer = null;
          view('browser', 'Data catalog');
          select(saved.source, saved.path.split('/').slice(0,-1).join('/'));
        } else close();
      }
      flash('Saved ' + saved.absolute);
    } catch (err) { if (ticket === serial) error(errText(err)); else flash(errText(err)); }
    finally {
      for (const field of fields) field.disabled = false;
      button.textContent = label;
    }
  }

  function drawTree() {
    function branch(row, path, name) {
      const li = document.createElement('li');
      const line = document.createElement('div');
      line.className = 'dc-inline';
      const button = document.createElement('button');
      const current = selected === row.id && !el('search').value.trim();
      const expanded = current && (!path || folder === path || folder.startsWith(path + '/'));
      const glyph = path ? expanded ? 'folderOpen' : 'folder' : cloud(row) ? 'cloud' : 'database';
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
      cursor = '';
      el('files').replaceChildren();
      el('content').scrollTop = 0;
      el('table').hidden = true;
      drawTree();
    }
    el('more').hidden = true;
    el('status').textContent = 'Loading…';
    try {
      const params = q ? {q, offset:files.length} : {source:selected, path:folder, offset:files.length, cursor};
      const response = await get('list', params);
      if (ticket !== serial) return;
      cursor = response.cursor || '';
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
        tr.insertCell().textContent = item.modified == null ? '' : new Date(item.modified * 1000).toLocaleDateString(undefined, {dateStyle:'medium'});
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
      const meta = file.retrieval, remote = cloud(source(item.source));
      const direction = remote ? 'download' : 'upload';
      const copyLabel = remote ? 'Copy S3 URI' : 'Copy path';
      const canTransfer = remote || sources.some(s => cloud(s) && s.writable);
      const props = [['Size', file.size.toLocaleString() + ' bytes'], ['Modified', stamp(file.modified)],
        ['Object version', file.version], ['ETag', file.etag], ['Registered', file.registered && stamp(file.registered)], ['Note', file.note],
        ['Rows', file.rows?.toLocaleString()], ['Columns', file.column_count], ['Schema', file.schema_error],
        ['Connector', meta?.connector], ['Tool', meta?.tool], ['Dataset', meta?.dataset], ['Version', meta?.version],
        ['Retrieved', meta && stamp(meta.at)], ['SHA-256', meta?.sha256]];
      el('info').innerHTML = '<div class="dc-inline dc-actions"><h3>' + html(file.name) + '</h3>' +
        '<button class="strip-new" id="catalog-copy" aria-label="' + copyLabel + '" title="' + copyLabel + '">' + icon('copy') + '</button>' +
        (canTransfer ? '<button class="tb" id="catalog-transfer">' + icon(direction) + (remote ? 'Download' : 'Upload') + '</button>' : '') +
        '<button class="tb" id="catalog-insert">' + icon('notebook') + 'Insert into notebook</button></div>' +
        '<p>' + html(file.absolute) + '</p>' +
        (file.changed ? '<p>The file has changed since registration.</p>' : '') +
        '<dl>' + props.filter(([,v]) => v != null && v !== '').map(([k,v]) => '<dt>' + k + '</dt><dd>' + html(v) + '</dd>').join('') + '</dl>' +
        (meta ? '<details><summary>Original query</summary><pre>' + html(JSON.stringify(meta.arguments, null, 2)) + '</pre></details>' : '') +
        (file.columns ? '<h3>Schema</h3><dl>' + file.columns.map(c => '<dt>' + html(c.name) + '</dt><dd>' + html(c.type) + '</dd>').join('') +
          '</dl>' + (file.columns.length < file.column_count ? 'Showing the first 100 columns.' : '') : '');
      el('copy').onclick = () => copyText(file.absolute, remote ? 'S3 URI copied' : 'Path copied');
      if (canTransfer) el('transfer').onclick = () => {
        transfer = {source:file.source, path:file.path, absolute:file.absolute, etag:file.etag, direction, session:currentSession};
        el('filename').value = file.name;
        exportForm();
      };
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
      if (event || transfer) exportForm();
      else {
        view('browser', 'Data catalog');
        if (selected && !el('details').hidden) showList();
        if (selected && el('status').textContent === 'Loading…') list();
        el('add').focus();
      }
    } else if (transfer) {
      transfer = null;
      view('browser', 'Data catalog');
      showList();
    } else if (!el('browser').hidden && !el('details').hidden) el('return').click();
    else close();
  }

  el('refresh').onclick = () => refresh();
  el('add').onclick = el('new').onclick = () => edit(null);
  el('kind').onchange = () => { el('path').value = ''; configure(); };
  el('source').oninput = () => { el('connection').textContent = ''; error(); };
  el('check').onclick = testConnection;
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
  el('search').oninput = () => {
    ++serial;
    clearTimeout(timer);
    if (el('find').hidden || !el('search').value.trim()) timer = setTimeout(() => list(), 320);
  };
  el('find').onclick = () => { clearTimeout(timer); list(); };
  el('search').onkeydown = e => { if (e.key === 'Enter') el('find').click(); };
  el('more').onclick = () => list(true);
  return {open, close, escape};
})();
