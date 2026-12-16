/* Ordinary report/notebook tabs, with versioning in the existing Git panel. */
window.ProjectWorkspace = (() => {
  const $ = id => document.getElementById('project-' + id);
  let projects = [], project = null, timer = null, loading = null, opening = null;
  const post = (path, body = {}) => api(path, {method:'POST', body:JSON.stringify(body)});
  const endpoint = suffix => `/api/projects/${project.id}${suffix}`;
  const act = async fn => { try { return await fn(); } catch (error) { flash(errText(error)); } };
  // Running servers may still serve the old project bar from the template cache.
  const setup = $('setup') || $('links');
  setup.id = 'project-setup';
  setup.removeAttribute('aria-label');
  setup.innerHTML = `
    <span id="project-job" role="status"></span>
    <button class="files-btn" id="project-cancel" hidden>Cancel setup</button>`;
  function closeCreate() { $('create-back').classList.remove('on'); }
  async function catalog() { projects = (await api('/api/projects')).projects; }
  async function open() {
    await catalog();
    $('existing').replaceChildren(new Option('New project', ''), ...projects.map(p => new Option(p.name, p.id)));
    $('existing').value = ''; $('existing').onchange();
    $('location').value = fileState.path || '';
    $('create-error').textContent = '';
    $('create-back').classList.add('on');
  }
  async function openProject(id, terminal = null) {
    if (opening === id) return;
    opening = id;
    try {
      await catalog();
      const data = await api('/api/projects/' + id);
      const term = terminal && findTerm(terminal);
      if (term) term.project = id;
      closeCreate();
      // Existing tabs and editors are the entire workspace, including the normal
      // notebook kernel picker, HTML source, visual tools, zoom and pan.
      await openFile(data.notebook, {quiet:true});
      await openFile(data.report);
      await browse(data.path);
      project = data; render(); ensurePanel('terminal');
      if (terminal && findTerm(terminal)) focusTerm(terminal);
      else renderTermTabs();
    } finally { opening = null; }
  }
  async function sync() {
    const owner = projects.filter(p => active?.startsWith(p.path + '/')).sort((a,b) => b.path.length - a.path.length)[0];
    if (project?.id === owner?.id) return;
    clearTimeout(timer);
    setup.hidden = true;
    project = owner ? {...owner, runs:[]} : null;
    await refresh();
  }
  async function refresh() {
    if (!project) return;
    const id = project.id;
    if (loading === id) return;
    loading = id;
    try {
      const data = await api('/api/projects/' + id);
      if (project?.id !== id) return;
      project = data; render();
    } finally { if (loading === id) loading = null; }
  }
  async function openProducingNotebook(run) {
    await openFile(`${project.path}/results/runs/${run.id}/notebook.ipynb`);
  }
  function render() {
    const running = project.job?.status === 'running';
    const failed = project.job?.status === 'failed';
    const invalid = project.data_access?.status === 'invalid';
    setup.hidden = !running && !failed && !invalid;
    $('cancel').hidden = !running;
    $('job').classList.toggle('failed', failed || invalid);
    $('job').textContent = running ? 'Preparing environment…' : failed ? 'Environment setup failed'
      : invalid ? 'Check data/access.yaml' : '';
    $('job').title = project.job?.error || project.data_access?.error || '';
    clearTimeout(timer);
    timer = setTimeout(() => act(refresh), running ? 1200 : 5000);
  }
  $('existing').onchange = () => {
    const existing = !!$('existing').value; $('create-fields').hidden = existing;
    $('name').required = $('location').required = !existing;
    $('create-submit').textContent = existing ? 'Open project' : 'Create project';
  };
  $('create').onsubmit = async event => {
    event.preventDefault(); $('create-submit').disabled = true;
    try {
      const existing = $('existing').value;
      const data = await post(existing ? `/api/projects/${existing}/open` : '/api/projects', existing ? {} : {name:$('name').value.trim(), location:$('location').value.trim()});
      await openProject(data.id);
    } catch (error) { $('create-error').textContent = errText(error); }
    finally { $('create-submit').disabled = false; }
  };
  $('cancel').onclick = () => act(async () => { await post(endpoint('/cancel')); await refresh(); });
  window.addEventListener('message', event => {
    const frame = document.getElementById('html-preview-frame');
    if (!project || event.source !== frame.contentWindow || event.origin !== activeTab()?.previewOrigin || event.data?.type !== 'gusproject-analysis') return;
    const run = project.runs.find(r => r.id === event.data.run && r.analysis_id === event.data.analysis);
    if (run) act(() => openProducingNotebook(run));
  });
  const init = () => act(async () => { await catalog(); await sync(); });
  if (booted) init(); else window.addEventListener('workspace-ready', init, {once:true});
  return {open:() => act(open), closeCreate, sync:() => act(sync),
    ownsDocument:(id,path) => projects.some(p => p.id === id && path?.startsWith(p.path + '/')),
    openProject:(id,terminal) => act(() => openProject(id,terminal)),
    changed:id => { if (project?.id === id) { clearTimeout(timer); timer = setTimeout(() => act(refresh),150); } }};
})();
