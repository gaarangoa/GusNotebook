// Marked gives us raw Markdown as well as inline tokens. Associate each
// editable paragraph with its exact slice before the HTML is sanitized.
// Nothing is inferred by searching the whole file for rendered text.
export function markdownEdits(source, tokens, placeholder) {
  const fields = [];
  const code = new WeakMap();
  // Native joins move inline nodes between blocks. Splits clone their parents.
  // Keep one map for the document and a local key for cloned formatting.
  const parts = new WeakMap(), formats = [];

  function field(token, from, to, table = false) {
    const inline = token.tokens.slice();
    // Never turn an arbitrary file-supplied HTML subtree into an editor.
    if (inline.some(part => part.type === 'html')) return;
    const start = document.createComment(''), end = document.createComment('');
    token.tokens.unshift({type:'html', text:placeholder(start)});
    token.tokens.push({type:'html', text:placeholder(end)});
    fields.push({start, end, inline, from, to, table, original:token.text});
  }

  function walk(blocks, raw, position) {
    let offset = 0;
    for (const token of blocks) {
      if (!token.raw) continue;
      let index = raw.indexOf(token.raw, offset);
      // Link definitions disappear from the token stream. A word in a
      // definition's URL must never match a subsequent paragraph.
      while (index > 0 && token.type !== 'space' && raw[index - 1] !== '\n') {
        index = raw.indexOf(token.raw, index + 1);
      }
      if (index < 0) continue; // indentation or extensions normalized by the lexer
      const at = local => position(index + local);
      offset = index + token.raw.length;
      if (token.type === 'list') {
        walk(token.items, token.raw, at);
      } else if (token.type === 'blockquote' || token.type === 'list_item') {
        // The lexer strips quote markers, bullets, task boxes, and indentation
        // before lexing children. Map their line starts back to the parent.
        const lines = token.raw.split('\n'), starts = new Map();
        let outer = 0, inner = 0;
        for (const line of token.text.split('\n')) {
          const original = lines[starts.size];
          const prefix = original?.lastIndexOf(line) ?? -1;
          if (prefix < 0) break;
          starts.set(inner, outer + prefix);
          outer += original.length + 1;
          inner += line.length + 1;
        }
        if (inner === token.text.length + 1) walk(token.tokens, token.text, pos => {
          const lineStart = token.text.lastIndexOf('\n', pos - 1) + 1;
          return at(starts.get(lineStart) + pos - lineStart);
        });
      } else if (token.type === 'table') {
        const lines = token.raw.split('\n');
        let lineStart = 0;
        for (const [i, line] of lines.entries()) {
          const cells = i === 0 ? token.header : i > 1 ? token.rows[i - 2] : null;
          let pos = line.match(/^\s*\|/)?.[0].length || 0;
          for (const cell of cells || []) {
            if (pos > line.length) break;
            const rawCell = line.slice(pos).match(/^(?:\\.|[^|\\])*/)[0];
            const start = lineStart + pos + rawCell.length - rawCell.trimStart().length;
            if (rawCell.trim().replace(/\\\|/g, '|') === cell.text) {
              field(cell, at(start), at(start + rawCell.trim().length), true);
            }
            pos += rawCell.length + 1;
          }
          lineStart += line.length + 1;
        }
      } else if (token.type === 'code') {
        const fence = token.raw.match(/^ {0,3}(?:~{3,}|\x60{3,})[^\n]*\n/);
        if (fence && token.raw.startsWith(token.text, fence[0].length)) {
          const start = fence[0].length;
          code.set(token, {from:at(start), to:at(start + token.text.length), original:token.text});
        }
      } else if (['paragraph', 'heading', 'text'].includes(token.type) && token.tokens) {
        const prefix = token.type === 'heading' ? token.raw.match(/^ {0,3}#{1,6}[ \t]+/)?.[0] || '' : '';
        const start = token.raw.indexOf(token.text, prefix.length);
        if (start >= 0) field(token, at(start), at(start + token.text.length));
      }
    }
  }
  walk(tokens, source, offset => offset);

  return {
    code(token, node) {
      const range = code.get(token);
      if (range) fields.push({...range, node, code:true});
    },
    bind(fragment, register) {
      for (const entry of fields) {
        let {start, end, node, from, to} = entry;
        if (!node) {
          const parent = start.parentElement;
          if (!parent || parent !== end.parentElement || !fragment.contains(parent)) continue;
          if (parent.firstChild === start && parent.lastChild === end) {
            node = parent;
          } else {
            // A task checkbox or nested list must stay outside the editable text.
            node = document.createElement('span');
            start.before(node);
            while (start.nextSibling && start.nextSibling !== end) node.append(start.nextSibling);
          }
          start.remove();
          end.remove();
        }
        const read = inlineReader(node, entry.inline, parts, formats);
        if (!read) continue;
        const original = source.slice(from, to);
        const lines = entry.original.split('\n');
        const actual = original.split('\n');
        if (actual.length !== lines.length) continue;
        const prefixes = actual.map((line, i) => line.slice(0, line.length - lines[i].length));
        const marker = source.slice(source.lastIndexOf('\n', from - 1) + 1, from);
        const continuation = !entry.code && /^(?:[ >]*)(?:(?:[-*+]|\d+[.)])\s+(?:\[[ xX]\]\s+)?)?$/.test(marker)
          ? marker.replace(/\[[xX]\]/, '[ ]') : '';
        const value = (block = node) => {
          let text = read(block);
          if (entry.table) text = text.replace(/\n/g, ' ').replace(/(?<!\\)\|/g, '\\|');
          if (entry.code) {
            if (!original.endsWith('\n')) text = text.replace(/\n$/, '');
            if (!original && text && source[to] !== '\n') text += '\n';
          }
          return text.split('\n').map((line, i) => (prefixes[i] ?? continuation) + line).join('\n');
        };
        if (value() === original) register(node, from, to, value);
      }
      // An empty file, or one ending with an image/table, still needs a caret.
      const append = document.createElement('p');
      append.className = source.trim() ? 'md-append' : 'md-empty';
      append.setAttribute('aria-label', 'New paragraph');
      register(append, source.length, source.length, inlineReader(append, null, parts, formats));
      fragment.append(append);
    },
  };
}

// Leave escapes and entities on either side of a text edit in their original
// spelling. Source offsets differ from visible offsets for e.g. \* and &amp;.
function editText(part, value) {
  if (!part || part.text === part.raw) return value;
  const {raw, text} = part;
  let left = 0, right = 0;
  while (left < text.length && text[left] === value[left]) left++;
  while (right < Math.min(text.length, value.length) - left &&
         text.at(-right - 1) === value.at(-right - 1)) right++;
  let from = left, to = text.length - right, delta = 0;
  for (const match of raw.matchAll(/\\[!-/:-@[-\x60{-~]|&(?:#\w+|[a-zA-Z]\w*);/g)) {
    const encoded = match[0];
    let decoded = encoded.slice(1);
    if (encoded.startsWith('&')) {
      const entity = document.createElement('textarea');
      entity.innerHTML = encoded;
      decoded = entity.value;
    }
    const length = encoded.length - decoded.length;
    const at = match.index - delta;
    if (at < left) from += length;
    if (at < text.length - right) to += length;
    delta += length;
  }
  return raw.slice(0, from) + value.slice(left, value.length - right) + raw.slice(to);
}

// Keep existing delimiters, link destinations and math verbatim.
// Only text written into an editable field can contribute new Markdown.
function inlineReader(root, tokens, parts, formats) {
  function remember(parent, tokens) {
    let node = parent.firstChild, raw = '';
    function text() {
      if (!raw) return true;
      if (node?.nodeType !== Node.TEXT_NODE) return false;
      parts.set(node, {raw, text:node.data});
      node = node.nextSibling;
      raw = '';
      return true;
    }
    for (const token of tokens) {
      if (token.type === 'text' || token.type === 'escape') {
        raw += token.raw;
        continue;
      }
      if (!text() || node?.nodeType !== Node.ELEMENT_NODE) return false;
      const part = {raw:token.raw, text:node.textContent};
      if (token.type === 'mathInline' || token.type === 'image' || token.type === 'br') {
        node.contentEditable = 'false';
      } else if (token.type === 'codespan') {
        const fence = token.raw.match(/^\x60+/)[0];
        part.wrap = value => fence + value + fence;
      } else if (['strong','em','del','link'].includes(token.type)) {
        const inner = token.tokens.map(child => child.raw).join('');
        const at = token.raw.indexOf(inner);
        if (at < 0 || !remember(node, token.tokens)) return false;
        part.wrap = value => token.raw.slice(0, at) + value + token.raw.slice(at + inner.length);
      } else return false;
      parts.set(node, part);
      if (part.wrap) node.dataset.mdFormat = formats.push(part) - 1;
      node = node.nextSibling;
    }
    return text() && !node;
  }
  if (tokens && !remember(root, tokens)) return null;
  function read(node) {
    const part = parts.get(node) || formats[node.dataset?.mdFormat];
    if (part && part.text === node.textContent) return part.raw;
    if (node.nodeType === Node.TEXT_NODE) {
      return editText(part, node.data.replace(/\u00a0/g, ' '));
    }
    if (node.nodeType !== Node.ELEMENT_NODE) return '';
    // Browsers represent pasted lines as text, BRs or sibling DIVs. A
    // solitary BR is the caret placeholder for an otherwise empty line.
    if (node.nodeName === 'BR') return node.previousSibling && node.nextSibling ? '\\\n' : '';
    const body = Array.from(node.childNodes, read).join('');
    if (node.nodeName === 'DIV' && node.previousSibling &&
        !node.previousSibling.textContent.endsWith('\n')) return '\n' + body;
    if (!part && body) {
      if (node.matches('b,strong')) return '**' + body + '**';
      if (node.matches('i,em')) return '*' + body + '*';
      if (node.matches('s,strike')) return '~~' + body + '~~';
    }
    return part?.wrap && body ? part.wrap(body) : body;
  }
  return (block = root) => Array.from(block.childNodes, read).join('');
}
