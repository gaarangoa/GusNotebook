/* Environment creation, installation progress, and installed package metadata. */
const environmentState = {view: 'create', session: null, job: null, timer: null,
  info: null, available: false, generation: 0, inspection: 0, opener: null};
const envElement = name => document.getElementById('environment-' + name);
const environmentBusy = () => environmentState.job &&
  ['creating', 'installing', 'inspecting'].includes(environmentState.job.status);
const environmentHeaders = () => ({'X-Session-Id': environmentState.session});

// Read saved metadata only. Package inspection is explicit and runs the selected Python.
window.EnvironmentCatalog = (() => {
  const endpoint = '/api/environments/catalog';
  let data = {environments:[]}, sequence = 0, visible = false;
  const list = envElement('list');
  const label = python => data.environments.find(row => row.python === python)?.label;

  function markActive(python) {
    for (const button of list.querySelectorAll('[data-python]')) {
      const current = button.dataset.python === python;
      button.classList.toggle('active', current);
      button.setAttribute('aria-current', String(current));
    }
  }

  function render(result) {
    data = result;
    const path = envElement('root');
    path.textContent = data.location.length > 27 ? '…/' + data.location.split('/').pop() : data.location || 'Session folder';
    path.title = data.location;
    list.replaceChildren();
    if (!data.environments.length) {
      list.innerHTML = '<div class="connector-empty">' + icon('environment') +
        '<strong>No environments yet</strong><p>Create one or add an existing Python environment.</p></div>';
    }
    for (const row of data.environments) {
      const item = document.createElement('div');
      item.className = 'env-entry';
      const button = document.createElement('button');
      button.type = 'button';
      button.className = 'env-open';
      button.dataset.python = row.python;
      button.title = row.python;
      const detail = row.available ? 'Python ' + (row.version || '') + (row.ipykernel === false ? ' · No kernel' : '') : 'Unavailable';
      button.innerHTML = icon('environment') + '<span><strong>' + escapeHtml(row.label) +
        '</strong><small>' + escapeHtml(detail) + '</small>' +
        (row.description ? '<small>' + escapeHtml(row.description) + '</small>' : '') + '</span>';
      button.onclick = () => openEnvironments('packages', row.python);
      const edit = document.createElement('button');
      edit.className = 'strip-new';
      edit.type = 'button';
      edit.title = 'Edit ' + row.label;
      edit.setAttribute('aria-label', edit.title);
      edit.innerHTML = icon('edit');
      edit.onclick = () => openEnvironments('existing', null, row);
      item.append(button, edit);
      list.append(item);
    }
    refreshVenvBtn();
  }

  async function refresh() {
    const ticket = ++sequence;
    try {
      const result = await api(endpoint);
      if (ticket === sequence) render(result);
    } catch (error) {
      if (ticket === sequence) list.textContent = errText(error);
    }
  }

  async function save(body) {
    const result = await api(endpoint, {method:'POST', body:JSON.stringify(body)});
    ++sequence;
    render(result);
  }

  function sync() {
    const open = layoutPrefs.sidebarSection === 'environments' && filesVisible();
    if (open && !visible) refresh();
    visible = open;
  }
  window.addEventListener('workspace-ready', refresh, {once:true});
  return {refresh, save, sync, markActive, label, get location() { return data.location; }};
})();

async function browseCatalogPath(storage) {
  const field = envElement(storage ? 'home' : 'path');
  const path = await openDirPicker(EnvironmentCatalog.location || fileState.path, storage
    ? {mode:'directory', title:'Choose the environments folder'} : {title:'Select an existing environment'});
  if (!path) return;
  field.value = path;
  if (!storage && !envElement('alias').value.trim()) envElement('alias').value = venvLabel(path);
}

async function saveEnvironmentSettings(remove = false) {
  const {editing, generation, view} = environmentState;
  if (remove && !await askConfirm('Remove ' + editing.label + ' from the catalog?',
      'The environment stays on disk and notebooks keep their interpreter.', 'Remove')) return;
  if (generation !== environmentState.generation) return;
  const body = view === 'storage' ? {action:'location', location:envElement('home').value.trim()} :
    {action: remove ? 'remove' : editing ? 'edit' : 'add', id:editing?.id,
      name:envElement('alias').value.trim(), description:envElement('note').value.trim(),
      python:envElement('path').value.trim()};
  envElement('save').disabled = envElement('remove').disabled = true;
  environmentError();
  try {
    await EnvironmentCatalog.save(body);
    if (generation === environmentState.generation) closeEnvironments();
  } catch (error) {
    if (generation === environmentState.generation) environmentError(errText(error));
  } finally {
    if (generation === environmentState.generation) envElement('save').disabled = envElement('remove').disabled = false;
  }
}

function environmentError(message = '') {
  envElement('error').textContent = message;
  envElement('error').hidden = !message;
}

function environmentDestination(name = '', location = '') {
  envElement('name').value = name;
  envElement('location').textContent = location;
  envElement('leaf').textContent = name ? (location.endsWith('/') ? '' : '/') + name : '';
}

function environmentControls() {
  const busy = !!environmentBusy();
  envElement('fields').disabled = busy || !environmentState.available;
  envElement('submit').hidden = environmentState.view !== 'create';
  envElement('submit').disabled = busy || !environmentState.available;
  envElement('submit').textContent = busy ? 'Creating…' : 'Create environment';
  envElement('cancel').hidden = !busy;
  envElement('save').hidden = !['storage', 'existing'].includes(environmentState.view);
  envElement('save').textContent = environmentState.view === 'existing' && !environmentState.editing ? 'Add environment' : 'Save';
  envElement('remove').hidden = !environmentState.editing;
  const notebook = activeTab();
  envElement('use').hidden = environmentState.view !== 'packages' || !environmentState.info ||
    !notebook || notebook.kind !== 'notebook';
  envElement('use').disabled = !environmentState.info || !environmentState.info.ipykernel;
  envElement('use').textContent = notebook ? `Use for ${notebook.name}` : 'Use for this notebook';
  envElement('use').title = environmentState.info && !environmentState.info.ipykernel
    ? 'This environment needs ipykernel to run notebooks' : 'Switch this notebook to the selected environment';
}

function environmentView(view) {
  environmentState.view = view;
  environmentError();
  envElement('storage').hidden = view !== 'storage';
  for (const name of ['create', 'existing', 'packages']) {
    envElement(name).hidden = name !== view;
    envElement(name + '-tab').setAttribute('aria-selected', String(name === view));
  }
  environmentControls();
  if (view === 'create' && environmentState.creationError) environmentError(environmentState.creationError);
  if (view === 'create' && environmentState.job?.status === 'ready') {
    envElement('progress').hidden = true;
    loadEnvironmentDestination();
  }
  if (view === 'packages' && !environmentState.info && envElement('select').value) {
    inspectEnvironment(envElement('select').value);
  }
}

function setEnvironmentDestination(data) {
  environmentState.creationError = data.location_error || (data.uv_available ? '' :
    'Install uv on the machine running GusNotebook to create environments.');
  environmentState.available = !environmentState.creationError;
  environmentDestination(data.suggested_name, data.location);
  if (environmentState.view === 'create') environmentError(environmentState.creationError);
}

async function loadEnvironmentDestination() {
  const generation = environmentState.generation;
  environmentState.available = false;
  environmentControls();
  try {
    const data = await api('/api/environments', {headers: environmentHeaders()});
    if (generation !== environmentState.generation) return;
    setEnvironmentDestination(data);
    environmentControls();
  } catch (error) {
    if (generation === environmentState.generation) environmentError(errText(error));
  }
}

async function openEnvironments(view = 'create', python = null, editing = null) {
  closeVenvMenu();
  const previous = environmentBusy() ? environmentState.job : null;
  const generation = ++environmentState.generation;
  environmentState.inspection++;
  environmentState.session = currentSession;
  environmentState.editing = editing;
  envElement('title').textContent = editing ? 'Edit environment' : view === 'storage' ? 'Environments folder' : 'Environments';
  envElement('tabs').hidden = !!editing || view === 'storage';
  envElement('save').disabled = envElement('remove').disabled = false;
  envElement('alias').value = editing?.label || '';
  envElement('note').value = editing?.description || '';
  envElement('path').value = editing?.python || '';
  envElement('path').readOnly = !!editing;
  envElement('trust').hidden = envElement('existing-browse').hidden = !!editing;
  if (view === 'create' && !previous) {
    for (const id of ['name','description','requirements','repositories','python']) envElement(id).value = '';
    envElement('editable').checked = true;
  }
  environmentState.opener = document.activeElement;
  environmentState.available = false;
  environmentState.creationError = '';
  environmentState.info = null;
  environmentState.job = null;
  clearTimeout(environmentState.timer);
  envElement('select').replaceChildren();
  envElement('package-rows').replaceChildren();
  envElement('package-info').textContent = '';
  envElement('package-count').textContent = '';
  envElement('filter').value = '';
  envElement('progress').hidden = true;
  environmentError();
  envElement('back').classList.add('on');
  environmentView(view);
  if (editing) return envElement('alias').focus();
  if (view === 'storage') {
    envElement('save').disabled = true;
    await EnvironmentCatalog.refresh();
    if (generation !== environmentState.generation) return;
    envElement('home').value = EnvironmentCatalog.location || '';
    envElement('save').disabled = false;
    return envElement('home').focus();
  }
  environmentDestination();
  try {
    const data = await api('/api/environments', {headers: environmentHeaders()});
    if (generation !== environmentState.generation) return;
    setEnvironmentDestination(data);
    envElement('python').placeholder = 'Default: ' + data.default_python;
    for (const environment of data.environments) environmentOption(environment);
    const selected = python || (activeTab() || {}).python || data.default_python;
    if (![...envElement('select').options].some(option => option.value === selected)) {
      environmentOption({python: selected, prefix: selected, label: 'Selected environment'});
    }
    envElement('select').value = selected;
    const job = data.jobs.find(job => ['creating', 'installing', 'inspecting'].includes(job.status)) ||
      (previous && data.jobs.find(job => job.id === previous.id));
    if (job && view === 'create') showEnvironmentJob(job);
    environmentControls();
    if (environmentState.view === 'packages' && !environmentState.info) await inspectEnvironment(selected);
    else if (!job && environmentState.view === 'create') envElement('python').focus();
  } catch (error) {
    if (generation === environmentState.generation) environmentError(errText(error));
  }
}

function closeEnvironments() {
  envElement('back').classList.remove('on');
  clearTimeout(environmentState.timer);
  environmentState.generation++;
  environmentState.inspection++;
  if (environmentState.opener && environmentState.opener.isConnected) environmentState.opener.focus();
}

async function browseEnvironmentRepository() {
  const path = await openDirPicker(fileState.path || envElement('location').textContent,
    {mode: 'directory', title: 'Choose a local Python repository'});
  if (path) {
    const repositories = envElement('repositories').value.trim().split('\n').filter(Boolean);
    if (!repositories.includes(path)) repositories.push(path);
    envElement('repositories').value = repositories.join('\n');
  }
}

async function createEnvironment() {
  if (environmentBusy() || envElement('submit').disabled) return;
  environmentError();
  const generation = environmentState.generation;
  envElement('submit').disabled = true;
  envElement('fields').disabled = true;
  try {
    const job = await api('/api/environments', {method: 'POST', headers: environmentHeaders(),
      body: JSON.stringify({description: envElement('description').value.trim(),
        python: envElement('python').value.trim(),
        packages: envElement('requirements').value, repositories: envElement('repositories').value,
        editable: envElement('editable').checked})});
    if (generation === environmentState.generation) showEnvironmentJob(job);
  } catch (error) {
    if (generation === environmentState.generation) environmentError(errText(error));
  } finally {
    if (generation === environmentState.generation) environmentControls();
  }
}

function showEnvironmentJob(job) {
  environmentState.job = job;
  environmentDestination(job.name, job.path.slice(0, -job.name.length - 1) || '/');
  envElement('progress').hidden = false;
  const labels = {creating: 'Creating the Python environment…', installing: 'Installing packages…',
    inspecting: 'Reading installed packages…', ready: 'Environment ready', failed: 'Creation failed', cancelled: 'Creation cancelled'};
  envElement('status').textContent = `${labels[job.status]} · ${job.path}`;
  const log = envElement('log');
  const atEnd = log.scrollHeight - log.scrollTop - log.clientHeight < 40;
  log.textContent = job.log || 'Starting uv…';
  if (atEnd) log.scrollTop = log.scrollHeight;
  envElement('log-details').open = job.status !== 'ready';
  environmentControls();
  clearTimeout(environmentState.timer);
  if (environmentBusy()) {
    const generation = environmentState.generation;
    environmentState.timer = setTimeout(() => pollEnvironmentJob(job.id, generation), 700);
  } else if (job.status === 'ready') {
    environmentState.inspection++;
    environmentError();
    showEnvironmentPackages(job.environment);
    environmentView('packages');
  } else if (job.error) {
    environmentError(job.error);
  }
}

async function pollEnvironmentJob(id, generation) {
  try {
    const job = await api('/api/environments/jobs/' + id, {headers: environmentHeaders()});
    if (generation === environmentState.generation) showEnvironmentJob(job);
  } catch (error) {
    if (generation !== environmentState.generation) return;
    environmentError('Cannot read installation progress: ' + errText(error));
    environmentState.timer = setTimeout(() => pollEnvironmentJob(id, generation), 2000);
  }
}

async function cancelEnvironmentCreation() {
  if (!environmentBusy()) return;
  try {
    await api('/api/environments/jobs/' + environmentState.job.id,
      {method: 'DELETE', headers: environmentHeaders()});
  } catch (error) { environmentError(errText(error)); }
}

function environmentOption(info) {
  const select = envElement('select');
  if (![...select.options].some(option => option.value === info.python)) {
    select.add(new Option(`${info.label} · ${info.prefix}`, info.python));
  }
}

async function inspectEnvironment(python) {
  if (!python) return;
  const inspection = ++environmentState.inspection;
  environmentState.info = null;
  environmentError();
  envElement('package-info').textContent = 'Reading installed packages…';
  envElement('package-count').textContent = '';
  envElement('package-rows').replaceChildren();
  environmentControls();
  try {
    const info = await api('/api/environments/packages?' + new URLSearchParams({python}));
    if (inspection === environmentState.inspection) showEnvironmentPackages(info);
  } catch (error) {
    if (inspection !== environmentState.inspection) return;
    envElement('package-info').textContent = '';
    environmentError(errText(error));
  }
}

function showEnvironmentPackages(info) {
  environmentState.info = info;
  environmentOption(info);
  envElement('select').value = info.python;
  envElement('package-info').textContent = `Python ${info.version}\n${info.python}` +
    (info.ipykernel ? '' : '\nipykernel is not installed in this environment.');
  renderEnvironmentPackageRows();
  environmentControls();
}

function renderEnvironmentPackageRows() {
  const packages = environmentState.info ? environmentState.info.packages : [];
  const query = envElement('filter').value.trim().toLowerCase();
  const visible = packages.filter(p => `${p.name} ${p.version} ${p.local_path || ''}`.toLowerCase().includes(query));
  envElement('package-count').textContent = query ? `${visible.length} of ${packages.length} packages` : `${packages.length} installed packages`;
  envElement('package-rows').innerHTML = visible.length ? visible.map(p => `<tr>
    <td>${escapeHtml(p.name)}</td><td>${escapeHtml(p.version)}</td>
    <td>${escapeHtml(p.local_path || '')}${p.editable ? ' (editable)' : ''}</td></tr>`).join('')
    : '<tr><td colspan="3">No packages found.</td></tr>';
}

function refreshEnvironmentPackages() { return inspectEnvironment(envElement('select').value); }

async function browseInstalledEnvironment() {
  const chosen = await openDirPicker(EnvironmentCatalog.location || fileState.path);
  if (chosen) await inspectEnvironment(chosen);
}

async function useInspectedEnvironment() {
  const info = environmentState.info, notebook = activeTab();
  if (!info || !notebook || notebook.kind !== 'notebook') return;
  envElement('use').disabled = true;
  try {
    await flushNotebook(notebook);
    if (activeTab() !== notebook) throw new Error('The active notebook changed; choose it again.');
    if (await setVenv(info.python)) closeEnvironments();
  } catch (error) { environmentError(errText(error)); }
  finally { environmentControls(); }
}

document.addEventListener('keydown', event => {
  if (!envElement('back').classList.contains('on')) return;
  if (event.key === 'Escape' && !document.getElementById('ask-back').classList.contains('on')) {
    event.preventDefault(); event.stopImmediatePropagation();
    if (document.getElementById('dirpick-back').classList.contains('on')) dirPickCancel();
    else closeEnvironments();
  }
}, true);
