// One native editing host owns the caret, selection, IME and undo stack.
// Source spans still protect syntax the browser cannot see. Adjacent prose
// shares a span so the browser can split, join or replace whole paragraphs.
export function connectMarkdownDocument(content, source, fields, update) {
  const original = new WeakMap(), owners = new WeakMap(), breaks = new WeakMap();
  const regions = [];
  const tail = content.querySelector('.md-append, .md-empty');
  const lineStart = pos => source.lastIndexOf('\n', pos - 1) + 1;
  for (const field of fields) {
    field.node.classList.add('md-edit');
    original.set(field.node, field);
  }

  function protect(parent) {
    for (const child of parent.children) {
      if (original.has(child)) continue;
      if (child.matches('.markdown-code, .markdown-mermaid')) {
        child.contentEditable = 'false';
        const code = child.querySelector('pre .md-edit');
        if (code) code.contentEditable = 'plaintext-only';
      } else if (child.querySelector('.md-edit')) protect(child);
      else child.contentEditable = 'false';
    }
  }
  protect(content);
  content.contentEditable = 'true';
  content.setAttribute('role', 'textbox');
  content.setAttribute('aria-label', 'Edit Markdown');
  content.setAttribute('aria-multiline', 'true');

  // Enter on an empty item splits its list into two lists with a paragraph
  // between them. Track ordinary lists at the document level so all three
  // nodes stay in the same source range, even next to a protected block.
  const lists = new WeakMap();
  for (const list of content.querySelectorAll(':scope > ul, :scope > ol')) {
    const items = Array.from(list.children, li => original.get(li));
    if (items.length && items.every((item, i) =>
      item && (!i || !source.slice(items[i - 1].to, lineStart(item.from)).trim()))) {
      lists.set(list, items[0]);
    }
  }
  for (const field of fields.sort((a, b) => a.from - b.from)) {
    const {node, from, to} = field;
    const block = field.block = lists.has(node.parentElement) ? node.parentElement : node;
    const parent = block.parentElement;
    const kind = parent === content ? 'prose' :
      node.matches('li') ? 'list' : parent.matches('blockquote') ? 'quote' : null;
    if (!kind) {
      // A table cell or code fence has one fixed source boundary.
      regions.push(field);
      owners.set(node, field);
      continue;
    }

    const start = node === tail ? from : lineStart(from);
    field.listStart = node.matches('li') && !node.previousElementSibling;
    field.prefix = source.slice(start, from);
    field.suffix = node.matches('h1,h2,h3,h4,h5,h6')
      ? source.slice(to).match(/^(?:[ \t]*\n {0,3}(?:=+|-+)[ \t]*(?=\n|$)|[ \t]+#+[ \t]*(?=\n|$))/)?.[0] || '' : '';
    const prev = regions.at(-1);
    const gap = prev && source.slice(prev.to, start);
    const adjacent = prev?.parent === parent &&
      (prev.last.block === block || prev.last.block.nextElementSibling === block);
    if (adjacent && (/^\s*$/.test(gap) || (kind === 'quote' && /^[>\s]*$/.test(gap)))) {
      field.gap = gap;
      prev.last = field;
      if (node !== tail) prev.to = to + field.suffix.length;
    } else {
      // A hidden reference definition between two paragraphs is still source.
      if (adjacent) {
        const boundary = document.createElement('span');
        boundary.hidden = true;
        boundary.contentEditable = 'false';
        block.before(boundary);
      }
      regions.push({parent, kind, from:start, to:to + field.suffix.length, first:field, last:field});
    }
  }

  function blocks(region) {
    const nodes = [];
    let node = region.left ? region.left.nextElementSibling : region.parent.firstElementChild;
    while (node && node !== region.right) {
      if (region.parent === content && node.matches('ul,ol')) nodes.push(...node.children);
      else nodes.push(node);
      node = node.nextElementSibling;
    }
    return nodes;
  }

  for (const region of regions) {
    if (!region.parent) continue;
    region.left = region.first.block.previousElementSibling;
    region.right = region.last.block.nextElementSibling;
    for (const node of blocks(region)) owners.set(node, region);
  }

  function readFlow(region, pasted) {
    const {kind, first} = region;
    const fallback = kind === 'prose' ? original.get(tail) : first;
    const separator = kind === 'quote' ? '\n>\n' : '\n\n';
    let text = '', started = false;
    for (const node of blocks(region)) {
      const field = original.get(node);
      const fresh = !owners.has(node);
      owners.set(node, region);
      if (fresh) {
        node.classList.add('md-edit');
        node.classList.remove('md-append', 'md-empty');
        node.removeAttribute('aria-label');
        node.removeAttribute('data-md-anchor');
        if (pasted) breaks.set(node, '\n');
      }
      const list = node.matches('li') && node.parentElement;
      const template = lists.get(list) || fallback;
      const body = (field || template).read(node);
      if (node === tail && !body) continue;
      let prefix = field?.prefix || '';
      if (!field) {
        const heading = /^H([1-6])$/.exec(node.tagName);
        if (heading) prefix = '#'.repeat(Number(heading[1])) + ' ';
        else if (list) prefix = template.prefix || (list.matches('ol') ? '1. ' : '- ');
        else if (kind === 'quote') prefix = first.prefix;
      }
      if (started) {
        if (list) {
          const atStart = !node.previousElementSibling;
          const originalGap = field?.listStart === atStart && field.gap;
          text += originalGap || (atStart ? '\n\n' : '\n');
        } else {
          text += node === tail ? separator : field?.gap ?? breaks.get(node) ?? separator;
        }
      } else if (first.node === tail && region.from && body) {
        text += source.endsWith('\n\n') ? '' : source.endsWith('\n') ? '\n' : '\n\n';
      }
      text += prefix + body + (field?.suffix || '');
      started = true;
    }
    return text;
  }

  function owner(node) {
    for (; node && node !== content; node = node.parentNode) {
      if (owners.has(node)) return owners.get(node);
    }
    return null;
  }

  function selectionRegion() {
    const selection = document.getSelection();
    const current = owner(selection.anchorNode);
    return current && owner(selection.focusNode) === current ? current : null;
  }

  // Rich paste and drag must not bypass the Markdown renderer or introduce
  // styled spans and executable HTML into the application.
  content.addEventListener('paste', event => {
    event.preventDefault();
    const text = event.clipboardData?.getData('text/plain');
    if (text && selectionRegion()) document.execCommand('insertText', false, text);
  });
  content.addEventListener('drop', event => event.preventDefault());
  content.addEventListener('beforeinput', event => {
    if (event.inputType.startsWith('history')) return;
    const current = selectionRegion();
    const [target] = event.getTargetRanges();
    // Keep structural deletions inside the same prose, list or quote. In
    // particular, don't let Backspace consume a diagram, table or code fence.
    if (!current || (target && (owner(target.startContainer) !== current || owner(target.endContainer) !== current))) {
      event.preventDefault();
      return;
    }
    if (!current.parent && !current.node.matches('code') &&
        ['insertParagraph', 'insertLineBreak'].includes(event.inputType)) {
      event.preventDefault();
    }
  });
  content.addEventListener('input', event => {
    // Multiline insertText may fire one input per pasted line. Only Enter
    // (insertParagraph) adds a paragraph separator to newly created blocks.
    const pasted = event.inputType === 'insertText' || event.inputType === 'insertFromPaste';
    let text = '', offset = 0;
    for (const region of regions) {
      text += source.slice(offset, region.from);
      text += region.parent ? readFlow(region, pasted) : region.read();
      offset = region.to;
    }
    update(text + source.slice(offset));
  });
}
