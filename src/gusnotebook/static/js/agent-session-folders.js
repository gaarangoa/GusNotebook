/* Folder navigation for the saved agent-session catalog. */
class AgentSessionFolderTree {
  constructor(tree, select) {
    this.tree = tree;
    this.select = select;
    tree.addEventListener('click', event => {
      const item = event.target.closest('[role="treeitem"]');
      if (!item) return;
      if (event.target.closest('.agent-folder-toggle')) this.toggle(item);
      else this.select(item.dataset.path);
    });
    tree.addEventListener('keydown', event => this.keydown(event));
    tree.addEventListener('focusin', event => {
      const previous = tree.querySelector('[tabindex="0"]');
      if (previous) previous.tabIndex = -1;
      event.target.tabIndex = 0;
      this.focusPath = event.target.dataset.path;
    });
  }

  update(root, anchor, counts, selected, depth) {
    const hadFocus = this.tree.contains(document.activeElement);
    const nodes = new Map();
    function add(path) {
      if (nodes.has(path)) return nodes.get(path);
      const node = {path, name: path.slice(path.lastIndexOf('/') + 1) || '/', children: [], total: 0};
      nodes.set(path, node);
      if (path !== root && path !== '/') {
        node.parent = add(path.slice(0, path.lastIndexOf('/')) || '/');
        node.parent.children.push(node);
      }
      return node;
    }
    add(anchor);
    if (selected) add(selected);
    const maxDepth = depth === 'all' ? Infinity : Number(depth);
    for (const [path, count] of Object.entries(counts)) {
      let node = add(path);
      for (let distance = 0; node && distance <= maxDepth; distance++) {
        node.total += count;
        node = node.parent;
      }
    }
    if (this.root !== root || this.anchor !== anchor) {
      this.expanded = new Set([...nodes.keys()].filter(path =>
        path === '/' || path === anchor || anchor.startsWith(path + '/')));
      this.focusPath = anchor;
    }
    this.root = root;
    this.anchor = anchor;
    this.selected = selected;
    this.depth = depth;
    this.nodes = nodes;
    this.render(hadFocus);
  }

  render(restoreFocus) {
    let tabStop;
    const build = node => {
      const item = document.createElement('li');
      item.setAttribute('role', 'treeitem');
      item.setAttribute('aria-label', node.name);
      item.setAttribute('aria-selected', String(node.path === this.selected));
      item.dataset.path = node.path;
      item.title = node.path;
      const current = node.path === this.anchor;
      if (current) {
        item.setAttribute('aria-current', 'location');
        item.title = 'Current folder in Files · ' + node.path;
      }
      item.tabIndex = -1;
      if (node.path === this.focusPath) tabStop = item;

      const line = document.createElement('div');
      line.className = 'agent-folder-line';
      const toggle = document.createElement('span');
      toggle.className = 'agent-folder-indent';
      if (node.children.length) {
        const open = this.expanded.has(node.path);
        item.setAttribute('aria-expanded', String(open));
        toggle.classList.add('agent-folder-toggle');
        toggle.innerHTML = icon(open ? 'chevronDown' : 'chevron');
      }
      const name = document.createElement('span');
      name.className = 'agent-folder-name';
      name.textContent = node.name;
      const count = document.createElement('span');
      count.className = 'agent-folder-count';
      const total = node.total;
      count.textContent = total;
      const range = this.depth === 'all' ? 'including all subfolders' :
        this.depth === '0' ? 'directly in this folder' : 'up to ' + this.depth + (this.depth === '1' ? ' level' : ' levels') + ' down';
      count.title = total + ' matching session' + (total === 1 ? '' : 's') + ' ' + range;
      item.setAttribute('aria-description', count.title);
      line.append(toggle);
      line.insertAdjacentHTML('beforeend', current ? icon('folderOpen', 'agent-folder-current-icon') : icon('folder'));
      line.append(name, count);
      item.append(line);
      if (node.children.length && this.expanded.has(node.path)) {
        const group = document.createElement('ul');
        group.setAttribute('role', 'group');
        for (const child of node.children.sort((a, b) => a.name.localeCompare(b.name))) group.append(build(child));
        item.append(group);
      }
      return item;
    };
    const root = build(this.nodes.get(this.root));
    this.tree.replaceChildren(root);
    tabStop = tabStop || root;
    tabStop.tabIndex = 0;
    if (restoreFocus) tabStop.focus({preventScroll: true});
  }

  toggle(item) {
    this.focusPath = item.dataset.path;
    if (this.expanded.has(this.focusPath)) this.expanded.delete(this.focusPath);
    else this.expanded.add(this.focusPath);
    this.render(true);
  }

  keydown(event) {
    const item = event.target;
    const items = Array.from(this.tree.querySelectorAll('[role="treeitem"]'));
    const index = items.indexOf(item);
    if (index < 0) return;
    const expanded = item.getAttribute('aria-expanded');
    switch (event.key) {
      case 'ArrowDown': items[index + 1]?.focus(); break;
      case 'ArrowUp': items[index - 1]?.focus(); break;
      case 'Home': items[0].focus(); break;
      case 'End': items[items.length - 1].focus(); break;
      case 'ArrowRight':
        if (expanded === 'false') this.toggle(item);
        else if (expanded === 'true') items[index + 1]?.focus();
        break;
      case 'ArrowLeft':
        if (expanded === 'true') this.toggle(item);
        else item.parentElement.closest('[role="treeitem"]')?.focus();
        break;
      case 'Enter':
      case ' ': this.select(item.dataset.path); break;
      default: return;
    }
    event.preventDefault();
  }
}
