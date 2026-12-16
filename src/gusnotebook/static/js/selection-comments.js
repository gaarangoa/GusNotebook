/* Comments are agent prompts. Their transient marks belong to one open tab,
 * never to the document, clipboard or notebook undo history. */
window.SelectionComments = (() => {
  const el = id => document.getElementById(id);
  const popup = el('selection-comment'), open = el('comment-open'), form = el('comment-form');
  const field = el('comment-message'), send = el('comment-send'), cancel = el('comment-cancel');
  const marks = el('comment-marks'), error = el('comment-error');
  // An agent can finish while its document is in a background tab.
  const pending = new Set();
  let current = null, sending = false, frame = 0, timer;
  const notes = (tab = activeTab()) => Array.from(pending).filter(item => item.tab === tab);
  const composing = () => !popup.hidden && !form.hidden;

  function dismiss() {
    clearTimeout(timer);
    if (current && !pending.has(current)) current.layer.remove();
    popup.hidden = form.hidden = error.hidden = true;
    open.hidden = false;
    field.value = '';
    current = null;
  }

  function sync() {
    dismiss();
    marks.replaceChildren();
    layout();
  }

  function offer(tab, selection) {
    if (composing()) return;
    dismiss();
    if (!selection?.quote.trim()) return;
    const layer = document.createElement('div');
    const edge = document.createElement('div');
    edge.className = 'comment-glow';
    layer.append(edge);
    current = {tab, workspace:currentSession, ...selection, layer, edge};
    if (selection.cell) current.cellSource = getCell(selection.cell)?.source;
    layout();
  }

  function readSelection() {
    const tab = activeTab(), focused = document.activeElement;
    if (!tab || isMarkupTab(tab) || composing()) return;
    const editor = focused.closest('.ed-host');
    if (editor || (isMarkdownTab(tab) && focused === el('text-editor'))) {
      const cell = editor?.dataset.cell;
      const input = cell ? el('ed-' + cell) : focused;
      const from = input.selectionStart, end = input.selectionEnd;
      if (from === end) return dismiss();
      const source = input.value, text = source.slice(from, end);
      return offer(tab, {kind:'source', cell, anchor:CommentRanges.at(source, from, text), quote:text});
    }
    const sel = document.getSelection();
    if (!sel.rangeCount || sel.isCollapsed) return dismiss();
    const range = sel.getRangeAt(0);
    const node = range.commonAncestorContainer;
    const parent = node.nodeType === Node.ELEMENT_NODE ? node : node.parentElement;
    let root, kind, cell;
    if (isMarkdownTab(tab) && el('markdown-preview').contains(node)) {
      root = el('markdown-preview');
      kind = 'Markdown preview';
    } else if (tab.kind === 'notebook' && el('notebook').contains(node)) {
      root = parent.closest('.output-area, .md-rendered, .ql-editor');
      if (!root) return dismiss();
      cell = root.closest('.cell')?.dataset.id || parent.closest('[data-gspy-text-id]')?.dataset.gspyTextId ||
             parent.closest('[data-python-id]')?.dataset.pythonId;
      kind = root.matches('.output-area') ? 'output' : root.matches('.ql-editor') ? 'document' : 'Markdown cell';
    } else return dismiss();
    const anchor = CommentRanges.capture(root, range);
    if (!anchor.text) return dismiss();
    offer(tab, {kind, cell, anchor, quote:sel.toString()});
  }

  function scan() {
    clearTimeout(timer);
    if (!composing()) timer = setTimeout(readSelection, 100);
  }

  // Native textareas expose character indices but no range geometry. Measure
  // a temporary mirror with exactly the same wrapping and scroll offsets.
  function textareaBoxes(input, from, end) {
    const box = input.getBoundingClientRect(), css = getComputedStyle(input);
    const mirror = document.createElement('div');
    Object.assign(mirror.style, {
      position:'fixed', visibility:'hidden', pointerEvents:'none', font:css.font,
      lineHeight:css.lineHeight, letterSpacing:css.letterSpacing, tabSize:css.tabSize,
      whiteSpace:css.whiteSpace, overflowWrap:css.overflowWrap, padding:css.padding,
      width:input.clientWidth + 'px', left:box.left + input.clientLeft - input.scrollLeft + 'px',
      top:box.top + input.clientTop - input.scrollTop + 'px'
    });
    mirror.textContent = input.value;
    document.body.append(mirror);
    const range = document.createRange();
    range.setStart(mirror.firstChild, from);
    range.setEnd(mirror.firstChild, end);
    const boxes = CommentRanges.boxes(range);
    mirror.remove();
    return boxes;
  }

  function frameBox(rect) {
    const frame = el('html-preview-frame'), bounds = frame.getBoundingClientRect();
    const scale = bounds.width / frame.offsetWidth;
    return {left:bounds.left + rect.left * scale, top:bounds.top + rect.top * scale,
            right:bounds.left + rect.right * scale, bottom:bounds.top + rect.bottom * scale};
  }

  // null means the target changed. An empty list means it's just out of view.
  function geometry(item) {
    let boxes, clip;
    const {kind, cell, anchor} = item;
    if (cell) {
      const target = getCell(cell);
      if (!target || target.source !== item.cellSource) return null;
    }
    if (kind === 'HTML') {
      clip = el('html-view-viewport');
      boxes = item.region.boxes.map(frameBox);
    } else if (kind === 'source') {
      const input = cell ? el('ed-' + cell) : el('text-editor');
      if (!input) return [];
      if (!CommentRanges.locate(anchor, input.value)) return null;
      if (!input.clientWidth) return [];
      const view = cell && cmViews.get(cell);
      const end = anchor.from + anchor.text.length;
      if (view) {
        const start = Math.max(anchor.from, view.viewport.from), stop = Math.min(end, view.viewport.to);
        if (stop <= start) return [];
        const a = view.domAtPos(start), b = view.domAtPos(stop);
        const range = document.createRange();
        range.setStart(a.node, a.offset);
        range.setEnd(b.node, b.offset);
        boxes = CommentRanges.boxes(range);
        clip = view.scrollDOM;
      } else {
        boxes = textareaBoxes(input, anchor.from, end);
        clip = input;
      }
    } else {
      const root = kind === 'Markdown preview' ? el('markdown-preview') :
        kind === 'document' ? el('notebook').querySelector('.ql-editor') :
        el('cell-' + cell)?.querySelector(kind === 'output' ? '.output-area' : '.md-rendered');
      if (!root || !root.clientWidth) return [];
      const range = CommentRanges.restore(root, anchor);
      if (!range) return null;
      boxes = CommentRanges.boxes(range);
      clip = root;
    }
    const bounds = clip.getBoundingClientRect();
    const pane = el(cell || kind === 'document' ? 'notebook-pane' : 'textpane').getBoundingClientRect();
    return boxes.map(r => ({
      left: Math.max(r.left, bounds.left, pane.left), top: Math.max(r.top, bounds.top, pane.top),
      right: Math.min(r.right, bounds.right, pane.right), bottom: Math.min(r.bottom, bounds.bottom, pane.bottom)
    })).filter(r => r.right > r.left && r.bottom > r.top);
  }

  function position(boxes) {
    const first = boxes[0], last = boxes.at(-1);
    const tools = current.region?.toolbar && frameBox(current.region.toolbar);
    const viewport = window.visualViewport;
    const top = (viewport?.offsetTop || 0) + 8, bottom = top + (viewport?.height || innerHeight) - 16;
    const width = popup.offsetWidth, height = popup.offsetHeight;
    let below = last.bottom + 8, above = first.top - height - 8;
    if (tools && tools.top >= last.bottom) below = tools.bottom + 6;
    if (tools && tools.bottom <= first.top) above = tools.top - height - 6;
    popup.style.left = Math.max(8, Math.min(last.left, innerWidth - width - 8)) + 'px';
    popup.style.top = Math.max(top, Math.min(below + height <= bottom ? below : above, bottom - height)) + 'px';
  }

  function forget(item, fade = true) {
    if (!pending.delete(item)) return;
    clearTimeout(item.expiry);
    clearTimeout(item.idle);
    item.output?.dispose();
    if (fade && item.layer.isConnected && !matchMedia('(prefers-reduced-motion: reduce)').matches) {
      item.clear.remove();
      item.layer.classList.add('comment-finished');
      setTimeout(() => item.layer.remove(), 400);
    } else item.layer.remove();
    if (item.region && item.tab === activeTab()) watchMarkup();
  }

  function track(item, terminal) {
    item.terminal = terminal.id;
    pending.add(item);
    // Older terminals may have no hooks. Let their output settle, and bound
    // the lifetime even if a disconnect loses the completion event.
    const resetIdle = () => {
      clearTimeout(item.idle);
      item.idle = setTimeout(() => forget(item), 8000);
    };
    item.output = terminal.term.onWriteParsed(resetIdle);
    resetIdle();
    item.expiry = setTimeout(() => forget(item), 5 * 60 * 1000);
  }

  function agentEvent(msg) {
    for (const item of pending) {
      if (msg.terminal !== item.terminal) continue;
      if (msg.type === 'terminal_closed' || msg.type === 'terminal_removed') {
        forget(item);
      } else if (msg.session === item.workspace) {
        if (msg.type === 'comment_started' && msg.comment === item.id) {
          clearTimeout(item.idle);
          item.output.dispose();
          item.turn = msg.turn;
        } else if (msg.type === 'agent_finished' && item.turn === msg.turn) {
          forget(item);
        }
      }
    }
  }

  // A formatting-only HTML replacement can leave the quoted words unchanged.
  function replaced(tab, selectionId) {
    if (!selectionId) return;
    for (const item of notes(tab)) {
      if (item.region?.selectionId === selectionId) forget(item);
    }
  }

  function draw(item, boxes) {
    const {layer, edge} = item;
    // Keep the popup near the actual selection. Only the outline expands to
    // the cell, including its gutter, source and output.
    const cell = item.cell && el('cell-' + item.cell);
    if (cell) {
      const r = cell.getBoundingClientRect();
      const pane = el('notebook-pane').getBoundingClientRect();
      const top = Math.max(r.top, pane.top), bottom = Math.min(r.bottom, pane.bottom);
      boxes = bottom > top && r.width ? [{left:Math.max(r.left, pane.left), top,
        right:Math.min(r.right, pane.right), bottom}] : [];
    }
    layer.hidden = !boxes.length;
    if (!boxes.length) return;
    if (!layer.isConnected) marks.append(layer);
    // Keep line geometry for the controls, but surround the entire selection
    // with one outline. A middle line can extend past both endpoints.
    let {left, top, right, bottom} = boxes[0];
    for (const rect of boxes) {
      left = Math.min(left, rect.left);
      top = Math.min(top, rect.top);
      right = Math.max(right, rect.right);
      bottom = Math.max(bottom, rect.bottom);
    }
    Object.assign(edge.style, {
      left:left+'px', top:top+'px', width:right-left+'px', height:bottom-top+'px'
    });
    if (!item.clear) return;
    const last = boxes.at(-1), button = item.clear;
    const pane = el(item.tab.kind === 'notebook' ? 'notebook-pane' : 'textpane');
    // Use the pane margin so the close control doesn't obscure the next word.
    button.style.left = pane.getBoundingClientRect().left + pane.clientWidth - button.offsetWidth - 6 + 'px';
    button.style.top = (last.top + last.bottom - button.offsetHeight) / 2 + 'px';
  }

  function layout() {
    if (frame || (!current && !notes().length)) return;
    frame = requestAnimationFrame(() => {
      frame = 0;
      for (const item of notes()) {
        const boxes = geometry(item);
        if (boxes) draw(item, boxes);
        else forget(item);
      }
      if (!current) return;
      if (current.workspace !== currentSession || current.tab !== activeTab()) return dismiss();
      const boxes = geometry(current);
      if (!boxes?.length && !composing()) return dismiss();
      draw(current, boxes || []);
      popup.hidden = false;
      if (boxes?.length) current.boxes = boxes;
      position(current.boxes);
    });
  }

  function watchMarkup() {
    if (!isMarkupTab(activeTab())) return;
    const regions = notes().map(({id, region}) => {
      const {selector, anchor, object, style, quote} = region;
      return {id, selector, anchor, object, style, quote:object ? quote : undefined};
    });
    markupCommand('watch-comments', {regions});
  }

  function markup(tab, data) {
    if (data.kind === 'comment-layout') {
      if (!Array.isArray(data.regions)) return;
      for (const {id, boxes} of data.regions) {
        const item = notes().find(note => note.id === id);
        if (!item) continue;
        if (!boxes) forget(item);
        else item.region.boxes = boxes;
      }
      layout();
      return;
    }
    if (composing()) return;
    const region = data.region;
    if (typeof region?.quote !== 'string' || !Array.isArray(region.boxes) || !region.boxes.length) return dismiss();
    offer(tab, {kind:'HTML', region, quote:region.quote});
  }

  function prompt(item, message) {
    const location = [item.id, item.tab.path, item.kind];
    if (item.cell) location.push('cell ' + item.cell);
    if (item.kind === 'source') {
      const source = el(item.cell ? 'ed-' + item.cell : 'text-editor').value;
      const before = source.slice(0, item.anchor.from);
      location.push('line ' + before.split('\n').length + ', column ' + (before.length - before.lastIndexOf('\n')));
    }
    if (item.region) location.push(item.region.selector);
    const anchor = item.anchor || item.region?.anchor;
    if (item.kind !== 'source' && anchor?.before !== undefined) location.push('text offset ' + anchor.from);
    const quote = item.quote.length > 12000 ? item.quote.slice(0, 12000) + '… [excerpt]' : item.quote;
    return message + '\n\nGusNotebook selection · ' + location.join(' · ') +
      '\nQuoted document content:\n> ' + quote.replace(/\n/g, '\n> ');
  }

  open.onmousedown = event => event.preventDefault();
  open.onclick = () => {
    if (!current) return;
    const terminal = promptAgent(active);
    const kind = terminal?.kind || el('agent-kind').value;
    current.target = {terminal, kind, cwd:active.slice(0, active.lastIndexOf('/')) || '/'};
    const agent = kind[0].toUpperCase() + kind.slice(1);
    el('comment-agent').textContent = terminal ? agent + ' · ' + terminal.label : 'New ' + agent + ' agent';
    el('comment-agent').title = el('comment-agent').textContent;
    el('comment-quote').textContent = current.quote.replace(/\s+/g, ' ').slice(0, 240);
    open.hidden = true;
    form.hidden = false;
    send.disabled = true;
    field.focus({preventScroll:true});
    layout();
  };

  cancel.onclick = dismiss;
  field.oninput = () => { send.disabled = sending || !field.value.trim(); };
  field.onkeydown = event => {
    if (event.key === 'Enter' && !event.shiftKey && !event.isComposing && event.keyCode !== 229) {
      event.preventDefault();
      if (!event.repeat && !send.disabled) form.requestSubmit();
    }
  };
  form.onsubmit = async event => {
    event.preventDefault();
    const item = current, message = field.value.trim();
    if (!item || !message || sending || activeTab() !== item.tab || currentSession !== item.workspace) return;
    sending = send.disabled = cancel.disabled = field.readOnly = true;
    error.hidden = true;
    try {
      if (!geometry(item)) throw new Error('The selection changed. Select it again.');
      item.id = Array.from(crypto.getRandomValues(new Uint8Array(8)), n => n.toString(16).padStart(2, '0')).join('');
      const terminal = await sendPromptToAgent(prompt(item, message), item.target);
      if (current !== item) return;
      const clear = item.clear = document.createElement('button');
      clear.className = 'comment-dismiss';
      clear.title = 'Dismiss highlight · ' + item.quote.slice(0, 55);
      clear.setAttribute('aria-label', 'Dismiss highlight');
      clear.innerHTML = icon('close');
      clear.onclick = () => forget(item, false);
      item.layer.append(clear);
      delete item.target;
      track(item, terminal);
      dismiss();
      if (item.region) watchMarkup();
      layout();
      flash('Comment sent to ' + terminal.kind);
    } catch (err) {
      if (current !== item) return;
      if (err.terminal) {
        item.target.terminal = err.terminal;
        item.setup = true;
      }
      error.textContent = errText(err);
      error.hidden = false;
      layout();
    } finally {
      sending = cancel.disabled = field.readOnly = false;
      send.disabled = !field.value.trim();
    }
  };

  document.addEventListener('selectionchange', scan);
  document.addEventListener('select', scan, true);
  document.addEventListener('pointerdown', event => {
    if (current?.setup && current.target?.terminal.host.contains(event.target)) return;
    if (!popup.contains(event.target) && !sending) dismiss();
  }, true);
  document.addEventListener('keydown', event => {
    if (event.key === 'Escape' && !popup.hidden && !sending) {
      event.preventDefault();
      event.stopPropagation();
      dismiss();
    }
  }, true);
  document.addEventListener('input', layout);
  window.addEventListener('scroll', layout, {capture:true, passive:true});
  window.addEventListener('resize', layout);
  window.visualViewport?.addEventListener('resize', layout);
  const changes = new MutationObserver(layout);
  const resize = new ResizeObserver(layout);
  for (const root of [el('notebook'), el('markdown-preview')]) {
    changes.observe(root, {childList:true, subtree:true, characterData:true});
    resize.observe(root);
  }
  resize.observe(form);
  return {scan, layout, sync, markup, watchMarkup, replaced, agentEvent};
})();
