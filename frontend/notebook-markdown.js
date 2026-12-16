import {Marked} from 'marked';
import katex from 'katex';
import DOMPurify from 'dompurify';
import {renderMarkdownCode} from './markdown-code.js';
import {markdownEdits} from './markdown-edit.js';

// Tokenize before Markdown can consume TeX backslashes, underscores or HTML.
// A separate parser keeps math syntax out of app help.
function mathToken(source) {
  const open = ['$$', '\\[', '\\(', '$'].find(value => source.startsWith(value));
  if (!open) return;
  const close = {'$$': '$$', '\\[': '\\]', '\\(': '\\)', '$': '$'}[open];
  const displayMode = open === '$$' || open === '\\[';
  if (open === '$' && /\s/.test(source[1] || ' ')) return;
  for (let end = open.length; end < source.length; end++) {
    if (!displayMode && source[end] === '\n') return;
    if (source.startsWith(close, end)) {
      if (open === '$' && (/\s/.test(source[end - 1]) || /\d/.test(source[end + 1] || ''))) continue;
      const text = source.slice(open.length, end);
      if (!text.trim()) return;
      return {raw: source.slice(0, end + close.length), text, displayMode};
    }
    // Escaped dollars and paired backslashes cannot close a formula.
    if (source[end] === '\\') end++;
  }
}

function renderMath(token) {
  return katex.renderToString(token.text, {
    displayMode: token.displayMode,
    throwOnError: false,
    trust: false,
    maxSize: 20,
    maxExpand: 1000,
  });
}

function mathMarkdown(renderer) {
  return new Marked({extensions: [
    {
      name: 'mathBlock',
      level: 'block',
      start(source) { return source.match(/(?:^|\n) {0,3}(?:\$\$|\\\[)/)?.index; },
      tokenizer(source) {
        const indent = source.match(/^ {0,3}/)[0];
        const token = mathToken(source.slice(indent.length));
        if (!token?.displayMode) return;
        const trailing = source.slice(indent.length + token.raw.length).match(/^[ \t]*(?:\n|$)/);
        if (!trailing) return;
        return {...token, type: 'mathBlock', raw: indent + token.raw + trailing[0]};
      },
      renderer,
    },
    {
      name: 'mathInline',
      level: 'inline',
      start(source) { return source.match(/\$|\\[([]/)?.index; },
      tokenizer(source) {
        if (this.lexer.state.inRawBlock) return;
        const token = mathToken(source);
        if (token) return {...token, type: 'mathInline'};
      },
      renderer,
    },
  ]});
}

const notebookMarkdown = mathMarkdown(renderMath);

export function renderNotebookMarkdown(source) {
  // Sanitize the complete output, including math, before it enters the page.
  return DOMPurify.sanitize(notebookMarkdown.parse(source || ''), {
    ADD_TAGS: ['semantics', 'annotation'],
  });
}

export function renderMarkdownFileFragment(source, register) {
  source = (source || '').replace(/\r\n?/g, '\n');
  // Insert app-generated math and code only after sanitizing file HTML, so raw
  // HTML cannot supply styles, classes, MathML, or controls. Markers are private.
  const prefix = `gusnotebook-content-${crypto.getRandomValues(new Uint32Array(4)).join('-')}-`;
  const content = new Map();
  const placeholder = node => {
    const marker = prefix + content.size;
    content.set(marker, node);
    return `<span>${marker}</span>`;
  };
  const parser = mathMarkdown(token => placeholder(DOMPurify.sanitize(renderMath(token), {
    RETURN_DOM_FRAGMENT: true, ADD_TAGS: ['semantics', 'annotation'],
  })));
  let edits;
  parser.use({extensions: [{
    name: 'code',
    renderer(token) {
      const {text, lang:info} = token;
      const source = text.replace(/\n$/, '') + '\n';
      const code = renderMarkdownCode(source, info);
      edits?.code(token, code.querySelector('pre code'));
      if ((info || '').trim().split(/\s+/, 1)[0].toLowerCase() !== 'mermaid') {
        return placeholder(code);
      }
      const block = document.createElement('section');
      block.className = 'markdown-mermaid';
      block.dataset.mermaidSource = source;
      const diagram = document.createElement('div');
      diagram.className = 'mermaid-diagram';
      diagram.setAttribute('aria-busy', 'true');
      const status = document.createElement('p');
      status.className = 'mermaid-status';
      status.setAttribute('role', 'status');
      status.textContent = 'Rendering diagram…';
      const details = document.createElement('details');
      const summary = document.createElement('summary');
      summary.textContent = 'Diagram source';
      details.append(summary, code);
      block.append(diagram, status, details);
      return placeholder(block);
    },
  }]});
  const tokens = parser.lexer(source);
  if (register) edits = markdownEdits(source, tokens, placeholder);
  const fragment = DOMPurify.sanitize(parser.parser(tokens), {
    RETURN_DOM_FRAGMENT: true, USE_PROFILES: {html: true}, ALLOW_DATA_ATTR: false,
    FORBID_TAGS: ['style', 'form', 'button', 'textarea', 'select', 'iframe', 'video', 'audio', 'picture', 'source'],
    FORBID_ATTR: ['style', 'class', 'id', 'name', 'srcset', 'contenteditable'],
  });
  fragment.querySelectorAll('span').forEach(placeholder => {
    const node = content.get(placeholder.textContent);
    if (!node || placeholder.childElementCount) return;
    placeholder.replaceWith(node);
  });
  edits?.bind(fragment, register);
  return fragment;
}
