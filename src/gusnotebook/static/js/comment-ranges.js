/* Geometry shared by the notebook and isolated HTML editor. Keep a quote and
 * its position, never spans in authored content or CodeMirror's editable DOM. */
const CommentRanges = (() => {
  function at(source, from, text) {
    const repeated = text && (source.indexOf(text) !== from || source.indexOf(text, from + 1) !== -1);
    if (!repeated) return {from, text};
    return {from, text, before:source.slice(Math.max(0, from - 42), from),
            after:source.slice(from + text.length, from + text.length + 42)};
  }

  function capture(root, range) {
    const prefix = document.createRange();
    prefix.selectNodeContents(root);
    prefix.setEnd(range.startContainer, range.startOffset);
    return at(root.textContent, prefix.toString().length, range.toString());
  }

  // Edits before the selection can move it. Don't guess between duplicate hits.
  function locate(anchor, text) {
    if (text.startsWith(anchor.text, anchor.from)) return true;
    const needle = (anchor.before || '') + anchor.text + (anchor.after || '');
    const index = text.indexOf(needle);
    if (index < 0 || text.indexOf(needle, index + 1) !== -1) return false;
    anchor.from = index + (anchor.before?.length || 0);
    return true;
  }

  function restore(root, anchor) {
    if (!root || !locate(anchor, root.textContent)) return null;
    const nodes = document.createTreeWalker(root, NodeFilter.SHOW_TEXT);
    const range = document.createRange();
    let offset = 0;
    for (let node; (node = nodes.nextNode());) {
      const end = offset + node.length;
      if (offset <= anchor.from && anchor.from < end) range.setStart(node, anchor.from - offset);
      if (end >= anchor.from + anchor.text.length) {
        range.setEnd(node, anchor.from + anchor.text.length - offset);
        return range;
      }
      offset = end;
    }
    return null;
  }

  // A range reports each fully selected container before its descendants.
  // Prefer the text inside it, so a short paragraph doesn't mark a full row.
  // Keep the line positions for placing the comment controls.
  function boxes(range) {
    const result = [], rects = range.getClientRects();
    for (let i = 0; i < rects.length; i++) {
      const r = rects[i], next = rects[i + 1];
      if (!r.width || !r.height || r.bottom < 0 || r.top > innerHeight) continue;
      if (next?.width && next.height && r.left <= next.left && r.right >= next.right &&
          r.top <= next.top && r.bottom >= next.bottom) continue;
      const prev = result.at(-1);
      if (prev && r.top >= prev.top && r.bottom <= prev.bottom &&
          r.left >= prev.left && r.right <= prev.right) continue;
      if (prev && Math.abs(prev.top - r.top) <= 2 && Math.abs(prev.bottom - r.bottom) <= 2 &&
          r.left <= prev.right + 2 && r.right >= prev.left - 2) {
        prev.left = Math.min(r.left, prev.left);
        prev.right = Math.max(r.right, prev.right);
      } else {
        result.push({left:r.left, top:r.top, right:r.right, bottom:r.bottom});
      }
    }
    return result;
  }
  return {at, capture, locate, restore, boxes};
})();
