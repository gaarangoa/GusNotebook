/* View-only navigation. Scale the isolated iframe, never the authored HTML. */
const MARKUP_ZOOM_STEPS = [.01, .02, .05, .1, .25, .33, .5, .67, .75, .9, 1, 1.1, 1.25, 1.5, 1.75, 2, 2.5, 3];
let markupPanDrag = null;
let markupFitSerial = 0;

// Share the real project and file controls with the other editors. Only move
// their toolbars, never the iframe (reparenting it would reload the document).
const markupTools = (() => {
  const root = document.createElement('div');
  root.id = 'document-tools';
  root.innerHTML = `
    <button type="button" id="document-tools-toggle" aria-label="Document tools"
            aria-expanded="false" aria-controls="document-tools-panel">${icon('grid')}</button>
    <div id="document-tools-panel" role="group" aria-label="Document tools" hidden></div>`;
  document.getElementById('html-preview').prepend(root);
  const toggle = root.querySelector('button');
  const panel = root.querySelector('#document-tools-panel');
  const project = document.getElementById('project-links');
  const toolbar = document.querySelector('#textpane .thead');
  const projectHome = document.createComment('Project shortcuts');
  project.before(projectHome);
  const insert = document.getElementById('html-insert-card');
  insert.textContent = 'Insert card';
  document.getElementById('html-view-controls').after(insert);

  let timer;
  function show(open) {
    clearTimeout(timer);
    panel.hidden = !open;
    toggle.setAttribute('aria-expanded', String(open));
    if (!open && panel.contains(document.activeElement)) toggle.focus({preventScroll: true});
  }
  root.addEventListener('pointerenter', event => {
    clearTimeout(timer);
    if (event.pointerType === 'mouse' && panel.hidden) timer = setTimeout(() => show(true), 140);
  });
  root.addEventListener('pointerleave', event => {
    clearTimeout(timer);
    if (event.pointerType === 'mouse' && !root.matches(':has(:focus-visible)')) {
      timer = setTimeout(() => show(false), 180);
    }
  });
  toggle.addEventListener('click', () => {
    toggle.focus({preventScroll: true});
    show(panel.hidden);
  });
  panel.addEventListener('click', event => {
    const button = event.target.closest('button');
    if (button && !button.id.startsWith('html-zoom-')) show(false);
  });
  function dismissOutside(event) {
    if (!panel.hidden && !root.contains(event.target)) show(false);
  }
  document.addEventListener('pointerdown', dismissOutside, true);
  document.addEventListener('focusin', dismissOutside);
  // A tap in the isolated preview moves focus into another window.
  window.addEventListener('blur', () => show(false));
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !panel.hidden) {
      event.preventDefault();
      event.stopPropagation();
      show(false);
    }
  }, true);

  const status = document.getElementById('text-status');
  new MutationObserver(() => {
    const state = status.textContent;
    toggle.classList.toggle('attention', /failed|changed on disk|Preview only/.test(state));
    toggle.classList.toggle('unsaved', state === 'unsaved' || state === 'saving…');
    toggle.setAttribute('aria-description', state);
  }).observe(status, {childList: true});

  return {
    toggle,
    sync(markup) {
      show(false);
      if (markup === panel.contains(toolbar)) return;
      if (markup) panel.append(project, toolbar);
      else {
        projectHome.after(project);
        document.getElementById('textpane').prepend(toolbar);
      }
    },
  };
})();

function rememberMarkupCanvas(t = activeTab()) {
  const viewport = document.getElementById('html-view-viewport');
  if (isMarkupTab(t) && viewport.dataset.path === t.path) {
    t.markupCanvasScroll = {x: viewport.scrollLeft, y: viewport.scrollTop};
  }
}

function syncMarkupViewControls() {
  const t = activeTab();
  const markup = isMarkupTab(t);
  document.getElementById('html-view-controls').hidden = !markup;
  const preview = document.getElementById('html-preview');
  const viewport = document.getElementById('html-view-viewport');
  const switched = viewport.dataset.path !== (markup ? t.path : '');
  if (switched) {
    rememberMarkupCanvas(tabs.find(item => item.path === viewport.dataset.path));
    markupTools.sync(markup);
    viewport.dataset.path = markup ? t.path : '';
  }
  // A fixed-size slide can be wider than the phone. Keep it fitted when
  // rotating the screen until the user deliberately changes the zoom.
  if (markup && t.markupFitMode === 'phone' && t.markupCanvasSize && preview.clientWidth) {
    t.markupZoom = Math.min(1, preview.clientWidth / t.markupCanvasSize.width);
  }
  const zoom = markup ? t.markupZoom || 1 : 1;
  const stage = document.getElementById('html-view-stage');
  const frame = document.getElementById('html-preview-frame');
  // Keep the iframe's layout viewport independent of zoom. Resizing it by
  // 1/zoom makes vw/vh units, percentage widths, and responsive charts cancel
  // the visual scaling. Only the outer scrollable canvas changes with zoom.
  const width = (markup && t.markupCanvasSize?.width) || Math.max(1, preview.clientWidth);
  const height = (markup && t.markupCanvasSize?.height) || Math.max(1, preview.clientHeight);
  preview.style.setProperty('--markup-zoom', zoom);
  window.SelectionComments?.layout();
  frame.style.width = width + 'px'; frame.style.height = height + 'px';
  stage.style.width = width * zoom + 'px'; stage.style.height = height * zoom + 'px';
  if (switched) {
    viewport.scrollLeft = t?.markupCanvasScroll?.x || 0;
    viewport.scrollTop = t?.markupCanvasScroll?.y || 0;
  }
  document.getElementById('html-zoom-reset').textContent = Math.round(zoom * 100) + '%';
  document.getElementById('html-zoom-out').disabled = zoom <= MARKUP_ZOOM_STEPS[0];
  document.getElementById('html-zoom-in').disabled = zoom >= MARKUP_ZOOM_STEPS.at(-1);
  const pan = markup && !!t.markupPan;
  document.getElementById('html-pan-toggle').setAttribute('aria-pressed', String(pan));
  document.getElementById('html-pan-surface').hidden = !pan;
  if (!pan || markupPanDrag?.path !== t?.path) endMarkupPan();
}

function setMarkupZoom(value) {
  const t = activeTab();
  if (!isMarkupTab(t) || !Number.isFinite(value)) return;
  const viewport = document.getElementById('html-view-viewport');
  const previous = t.markupZoom || 1;
  const stage = document.getElementById('html-view-stage');
  const viewRect = viewport.getBoundingClientRect(), before = stage.getBoundingClientRect();
  const center = {x: (viewRect.left + viewport.clientWidth / 2 - before.left) / previous,
    y: (viewRect.top + viewport.clientHeight / 2 - before.top) / previous};
  t.markupFitRequest = null;
  t.markupFitMode = null;
  t.markupZoom = Math.max(MARKUP_ZOOM_STEPS[0], Math.min(MARKUP_ZOOM_STEPS.at(-1), value));
  syncMarkupViewControls();
  const after = stage.getBoundingClientRect();
  viewport.scrollLeft += after.left + center.x * t.markupZoom - viewRect.left - viewport.clientWidth / 2;
  viewport.scrollTop += after.top + center.y * t.markupZoom - viewRect.top - viewport.clientHeight / 2;
  rememberMarkupCanvas(t);
}

function resetMarkupZoom() {
  const t = activeTab();
  if (!isMarkupTab(t)) return;
  // Keep the measured document viewport: shrinking it here would crop a
  // fixed-size, centered report again even though the zoom reads 100%.
  setMarkupZoom(1);
}

function stepMarkupZoom(direction) {
  const zoom = activeTab()?.markupZoom || 1;
  const steps = direction > 0 ? MARKUP_ZOOM_STEPS : [...MARKUP_ZOOM_STEPS].reverse();
  const next = steps.find(value => direction > 0 ? value > zoom + .001 : value < zoom - .001);
  if (next !== undefined) setMarkupZoom(next);
}

function fitMarkupWidth() { fitMarkupView('width'); }
function fitMarkupPage() { fitMarkupView('page'); }

function fitMarkupView(mode) {
  const t = activeTab();
  if (!isMarkupTab(t)) return;
  // Fit can explicitly expand the canvas for a fixed-size document. Regular
  // zooming then scales that canvas without reflowing the page again.
  t.markupCanvasSize = null;
  setMarkupZoom(1);
  t.markupFitMode = mode;
  t.markupFitRequest = ++markupFitSerial;
  markupCommand('reset-view');
  markupCommand('measure-view', {request: t.markupFitRequest});
}

function acceptMarkupViewSize(t, data) {
  if (!t.markupFitRequest || data.request !== t.markupFitRequest ||
      !Number.isFinite(data.width) || data.width <= 0 ||
      !Number.isFinite(data.height) || data.height <= 0) return;
  const preview = document.getElementById('html-preview');
  if (t.markupFitMode === 'phone') {
    t.markupFitRequest = null;
    if (data.width > preview.clientWidth + 2) {
      t.markupCanvasSize = {width: data.width, height: data.height};
      syncMarkupViewControls();
    }
    return;
  }
  t.markupCanvasSize = {width: Math.max(preview.clientWidth, data.width),
    height: Math.max(preview.clientHeight, data.height)};
  const widthScale = Math.max(1, preview.clientWidth - 24) / t.markupCanvasSize.width;
  const heightScale = t.markupFitMode === 'page'
    ? Math.max(1, preview.clientHeight - 24) / t.markupCanvasSize.height : 1;
  setMarkupZoom(Math.min(1, widthScale, heightScale));
  const viewport = document.getElementById('html-view-viewport');
  viewport.scrollLeft = viewport.scrollTop = 0;
  rememberMarkupCanvas(t);
  markupCommand('reset-view');
}

function toggleMarkupPan(enabled) {
  const t = activeTab();
  if (!isMarkupTab(t)) return;
  t.markupPan = enabled === undefined ? !t.markupPan : enabled;
  syncMarkupViewControls();
  if (t.markupPan) document.getElementById('html-pan-surface').focus({preventScroll: true});
}

function endMarkupPan() {
  const surface = document.getElementById('html-pan-surface');
  if (markupPanDrag && surface.hasPointerCapture(markupPanDrag.id)) {
    surface.releasePointerCapture(markupPanDrag.id);
  }
  markupPanDrag = null;
  surface.classList.remove('dragging');
}

const markupPanSurface = document.getElementById('html-pan-surface');
function markupPanPoint(event) {
  const rect = document.getElementById('html-preview-frame').getBoundingClientRect();
  const zoom = activeTab()?.markupZoom || 1;
  return {x: (event.clientX - rect.left) / zoom,
    y: (event.clientY - rect.top) / zoom};
}

function panMarkupView(data) {
  const viewport = document.getElementById('html-view-viewport');
  const zoom = activeTab()?.markupZoom || 1;
  const x = viewport.scrollLeft, y = viewport.scrollTop;
  viewport.scrollLeft += data.dx * zoom;
  viewport.scrollTop += data.dy * zoom;
  // Move the magnified canvas first, then any remaining distance inside the
  // document (including its nested scrollers).
  markupCommand('pan-view', {...data, dx: data.dx - (viewport.scrollLeft - x) / zoom,
    dy: data.dy - (viewport.scrollTop - y) / zoom});
  rememberMarkupCanvas();
}

markupPanSurface.addEventListener('pointerdown', event => {
  if (event.button !== 0) return;
  event.preventDefault();
  markupPanSurface.focus({preventScroll: true});
  markupPanDrag = {id: event.pointerId, x: event.clientX, y: event.clientY, dx: 0, dy: 0, path: active};
  markupPanSurface.setPointerCapture(event.pointerId);
  markupPanSurface.classList.add('dragging');
  panMarkupView({...markupPanPoint(event), start: true, dx: 0, dy: 0});
});
markupPanSurface.addEventListener('pointermove', event => {
  if (!markupPanDrag || event.pointerId !== markupPanDrag.id) return;
  const zoom = activeTab()?.markupZoom || 1;
  // Round the total displacement, avoiding cumulative subpixel scroll drift.
  const dx = Math.round((markupPanDrag.x - event.clientX) / zoom);
  const dy = Math.round((markupPanDrag.y - event.clientY) / zoom);
  panMarkupView({dx: dx - markupPanDrag.dx, dy: dy - markupPanDrag.dy});
  markupPanDrag.dx = dx;
  markupPanDrag.dy = dy;
});
['pointerup', 'pointercancel', 'lostpointercapture'].forEach(kind => {
  markupPanSurface.addEventListener(kind, endMarkupPan);
});
markupPanSurface.addEventListener('wheel', event => {
  // Leave browser zoom shortcuts available.
  if (event.ctrlKey || event.metaKey) return;
  event.preventDefault();
  const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? markupPanSurface.clientHeight : 1;
  const zoom = activeTab()?.markupZoom || 1;
  panMarkupView({...markupPanPoint(event), start: true,
    dx: (event.shiftKey && !event.deltaX ? event.deltaY : event.deltaX) * unit / zoom,
    dy: (event.shiftKey && !event.deltaX ? 0 : event.deltaY) * unit / zoom});
}, {passive: false});
markupPanSurface.addEventListener('keydown', event => {
  if (event.key === 'Escape') {
    event.preventDefault();
    toggleMarkupPan(false);
    markupTools.toggle.focus({preventScroll: true});
    return;
  }
  const moves = {ArrowLeft: [-80, 0], ArrowRight: [80, 0], ArrowUp: [0, -80], ArrowDown: [0, 80]};
  const move = moves[event.key];
  if (!move || event.ctrlKey || event.metaKey || event.altKey) return;
  event.preventDefault();
  const zoom = activeTab()?.markupZoom || 1;
  const rect = markupPanSurface.getBoundingClientRect();
  panMarkupView({start: true, ...markupPanPoint({clientX: rect.left + rect.width / 2,
    clientY: rect.top + rect.height / 2}), dx: move[0] / zoom, dy: move[1] / zoom});
});

document.getElementById('html-view-viewport').addEventListener('scroll', () => rememberMarkupCanvas(), {passive:true});
new ResizeObserver(() => {
  if (isMarkupTab(activeTab())) syncMarkupViewControls();
}).observe(document.getElementById('html-preview'));
