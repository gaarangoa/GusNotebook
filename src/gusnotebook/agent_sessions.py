"""Browse and manage native histories without copying transcripts into app state.

Adapters expose the same small catalog and text preview. Native CLIs remain
responsible for restoring conversations. Mutations target the selected history.
"""

from collections import deque
from contextlib import closing
from datetime import datetime, timezone
from functools import lru_cache
import json
import logging
import os
from pathlib import Path
import re
import shutil
import sqlite3
import threading
import time
from uuid import UUID, uuid4

from .persistence import atomic_write
from .agent_session_actions import codex_request

WINDOW = 512 * 1024
MAX_FILES = 10000
PAGE_SIZE = 100


def valid_id(value):
    try:
        return isinstance(value, str) and str(UUID(value)) == value.lower()
    except (ValueError, AttributeError):
        return False


def timestamp(value):
    try:
        return float(value) if isinstance(value, (int, float)) else datetime.fromisoformat(value.replace('Z', '+00:00')).timestamp()
    except (ValueError, TypeError, AttributeError):
        return 0


def records(path, tail=False):
    """Bound reads even for transcripts containing enormous tool/image results."""
    with path.open('rb') as stream:
        size = os.fstat(stream.fileno()).st_size
        start = max(0, size - WINDOW) if tail else 0
        stream.seek(start)
        data = stream.read(WINDOW)
    lines = data.splitlines()
    if start:
        lines = lines[1:]  # May start inside a JSON string or a UTF-8 character.
    for line in lines:
        try:
            record = json.loads(line)
            if isinstance(record, dict):
                yield record
        except (ValueError, UnicodeError, RecursionError):
            continue


def message(record, provider):
    if provider == 'codex':
        if record.get('type') != 'response_item':
            return None
        item = record.get('payload') or {}
        if not isinstance(item, dict) or item.get('type') != 'message' or item.get('channel') == 'analysis':
            return None
    elif provider == 'pi':
        if record.get('type') != 'message':
            return None
        item = record.get('message')
    else:
        if record.get('type') not in {'user', 'assistant'} or record.get('isSidechain') or record.get('isMeta'):
            return None
        item = record.get('message') or {}
    if not isinstance(item, dict) or item.get('role') not in {'user', 'assistant'}:
        return None
    content = item.get('content', '')
    if isinstance(content, list):
        content = '\n'.join(block.get('text', '') for block in content if isinstance(block, dict)
                            and block.get('type') in {'text', 'input_text', 'output_text'}
                            and isinstance(block.get('text'), str))
    if not isinstance(content, str) or not content.strip():
        return None
    if item['role'] == 'user' and content.lstrip().startswith((
            '# AGENTS.md', '<environment_context>', '<permissions instructions>',
            '<system-reminder>', '<local-command', '<command-name>', '<turn_aborted>')):
        return None
    return {'role': item['role'], 'text': content[:12000], 'at': record.get('timestamp'),
            'truncated': len(content) > 12000}


def tool_label(tool):
    """Describe a public action without exposing commands, tool results or arbitrary tool names."""
    name = tool.get('name')
    name = name.lower() if isinstance(name, str) else ''
    args = tool.get('arguments', tool.get('input'))
    if isinstance(args, str) and len(args) < 16384:
        try:
            args = json.loads(args)
        except (ValueError, RecursionError):
            args = None
    if not isinstance(args, dict):
        args = {}
    if name in ('bash', 'shell', 'shell_command', 'exec_command'):
        command = args.get('cmd') or args.get('command')
        if isinstance(command, str):
            command = command[:256].lstrip()
            if re.match(r'(?:(?:uv run |python3? -m )?(?:pytest|unittest)|(?:npm|pnpm|yarn|cargo|go) test)\b', command):
                return 'Running tests'
            if re.match(r'(?:rg|grep|find|ls|fd)\b', command):
                return 'Searching files'
            if re.match(r'git (?:diff|status|log|show)\b', command):
                return 'Checking Git'
        return 'Running a command'
    if name in ('grep', 'glob', 'search', 'find', 'list_dir', 'list_files'):
        return 'Searching files'
    if name in ('websearch', 'web_search', 'web_search_call', 'webfetch'):
        return 'Checking the web'
    if name in ('task', 'agent', 'spawn_agent'):
        return 'Starting a subagent'
    if name in ('todowrite', 'update_plan'):
        return 'Updating the plan'
    if name in ('apply_patch', 'multiedit'):
        return 'Editing files'
    verb = {'read': 'Reading', 'read_file': 'Reading', 'view_image': 'Viewing',
            'edit': 'Editing', 'notebookedit': 'Editing', 'write': 'Writing'}.get(name)
    if verb:
        path = args.get('file_path') or args.get('path') or args.get('notebook_path')
        filename = path.replace('\\', '/').rsplit('/', 1)[-1] if isinstance(path, str) else ''
        if not re.fullmatch(r'[\w.() -]{1,80}', filename):
            filename = 'a file'
        return f'{verb} {filename}'
    return 'Using a tool'


def tool_actions(record, provider):
    """Only tool calls. Never interpret model reasoning or tool output as activity."""
    if record.get('isSidechain') or record.get('isMeta'):
        return
    if provider == 'codex':
        item = record.get('payload')
        if record.get('type') == 'response_item' and isinstance(item, dict):
            if item.get('type') in ('function_call', 'custom_tool_call'):
                yield tool_label(item)
            elif item.get('type') == 'web_search_call':
                yield 'Checking the web'
        return
    if record.get('type') != ('message' if provider == 'pi' else 'assistant'):
        return
    item = record.get('message')
    if not isinstance(item, dict) or item.get('role') != 'assistant':
        return
    blocks = item.get('content')
    if isinstance(blocks, list):
        tool_types = ('toolCall',) if provider == 'pi' else ('tool_use', 'server_tool_use')
        for block in blocks:
            if isinstance(block, dict) and block.get('type') in tool_types:
                yield tool_label(block)


@lru_cache(maxsize=2048)
def file_metadata(provider, filename, modified, size):
    path = Path(filename)
    row = {'id': None, 'cwd': None, 'title': '', 'created': 0,
           'updated': modified, 'provider': provider, '_path': filename}
    head = list(records(path))
    for record in head:
        if provider == 'codex' and record.get('type') == 'session_meta':
            meta = record.get('payload') or {}
            if not isinstance(meta, dict) or isinstance(meta.get('source'), dict) or str(meta.get('source', '')).startswith('subagent'):
                return None
            row.update(id=meta.get('id') or meta.get('session_id'), cwd=meta.get('cwd'),
                       created=timestamp(meta.get('timestamp') or record.get('timestamp')))
        elif provider == 'pi' and record.get('type') == 'session':
            row.update(id=record.get('id'), cwd=record.get('cwd'), created=timestamp(record.get('timestamp')))
        elif provider == 'claude' and record.get('cwd'):
            if record.get('isSidechain'):
                return None
            row['id'] = row['id'] or record.get('sessionId')
            row['cwd'] = row['cwd'] or record['cwd']
            row['created'] = row['created'] or timestamp(record.get('timestamp'))
        text = message(record, provider)
        if not row['title'] and text and text['role'] == 'user':
            row['title'] = ' '.join(text['text'].split())[:180]
    if provider == 'pi':
        for record in (records(path, tail=True) if size > WINDOW else head):
            if record.get('type') == 'session_info' and isinstance(record.get('name'), str) and record['name'].strip():
                row['title'] = record['name'][:180]
    if provider == 'claude':
        custom_title = None
        for record in head + (list(records(path, tail=True)) if size > WINDOW else []):
            if record.get('type') in {'custom-title', 'summary'}:
                title = record.get('customTitle') or record.get('summary')
                if isinstance(title, str) and title.strip():
                    row['title'] = title[:180]
                    if record.get('type') == 'custom-title':
                        custom_title = title[:180]
        if custom_title:
            row['title'] = custom_title
    if not valid_id(row['id']) or not isinstance(row['cwd'], str) or not Path(row['cwd']).is_absolute():
        return None
    row['cwd'] = str(Path(row['cwd']).resolve())
    row['title'] = row['title'] or f'{provider.title()} conversation'
    return row


class CodexHistory:
    name = 'codex'
    label = 'Codex'

    def __init__(self, root):
        self.root = root

    def rename(self, row, title):
        self.checked_path(row)
        codex_request(self.root, 'thread/name/set', {'threadId': row['id'], 'name': title})

    def delete(self, row):
        self.checked_path(row)
        codex_request(self.root, 'thread/delete', {'threadId': row['id']})

    def checked_path(self, row):
        path = Path(row['_path'])
        if not path.resolve().is_relative_to((self.root / 'sessions').resolve()) or not path.is_file():
            raise ValueError('Saved session is outside the native Codex history directory.')
        return path

    def rows(self):
        rows = {}
        excluded = set()
        # Recent Codex versions maintain this index. Read known columns only and
        # fall back to rollouts for older versions or a busy/incompatible index.
        for db in sorted(self.root.glob('state_*.sqlite'), reverse=True)[:1]:
            try:
                with closing(sqlite3.connect(db.as_uri() + '?mode=ro', uri=True, timeout=.2)) as conn:
                    columns = {r[1] for r in conn.execute('pragma table_info(threads)')}
                    wanted = {'id', 'cwd', 'title', 'created_at', 'updated_at', 'rollout_path', 'source', 'archived', 'name'} & columns
                    if not {'id', 'cwd', 'rollout_path', 'updated_at'} <= wanted:
                        continue
                    conn.row_factory = sqlite3.Row
                    for result in conn.execute('select ' + ','.join(sorted(wanted)) + ' from threads order by updated_at desc limit ?', (MAX_FILES,)):
                        item = dict(result)
                        path = Path(item['rollout_path']).resolve()
                        if item.get('archived') or 'subagent' in str(item.get('source', '')):
                            excluded.add(item['id'])
                            continue
                        if not path.is_relative_to((self.root / 'sessions').resolve()) or not path.is_file():
                            continue
                        if not valid_id(item['id']) or not isinstance(item.get('cwd'), str) or not Path(item['cwd']).is_absolute():
                            continue
                        rows[str(path)] = dict(id=item['id'], cwd=str(Path(item['cwd']).resolve()),
                            title=(item.get('name') or item.get('title') or 'Codex conversation')[:180],
                            created=item.get('created_at', 0), updated=item['updated_at'],
                            provider=self.name, _path=str(path))
            except (sqlite3.Error, OSError, ValueError, TypeError):
                continue
        names = {}
        try:
            for item in records(self.root / 'session_index.jsonl', tail=True):
                if isinstance(item.get('thread_name'), str):
                    names[item.get('id')] = item['thread_name'][:180]
        except OSError:
            pass
        count = 0
        for path in (self.root / 'sessions').glob('*/*/*/*.jsonl'):
            count += 1
            if count > MAX_FILES:
                break
            try:
                key = str(path.resolve())
                if key not in rows:
                    stat = path.stat()
                    row = file_metadata(self.name, key, stat.st_mtime, stat.st_size)
                    if row:
                        rows[key] = row.copy()
            except (OSError, ValueError, TypeError):
                continue
        for row in rows.values():
            if row['id'] in names:
                row['title'] = names[row['id']]
        return [row for row in rows.values() if row['id'] not in excluded], count > MAX_FILES


class JsonlHistory:
    def __init__(self, root):
        self.root = root

    @staticmethod
    def append(path, data):
        fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_NOFOLLOW)
        try:
            if os.write(fd, data) != len(data):
                raise OSError('Incomplete session title write; refresh and retry.')
            os.fsync(fd)
        finally:
            os.close(fd)

    def rows(self):
        rows = []
        count = 0
        # Only top-level conversations, excluding Claude subagents.
        for path in (self.root / self.directory).glob('*/*.jsonl'):
            count += 1
            if count > MAX_FILES:
                break
            try:
                if path.is_symlink() or path.parent.is_symlink():
                    continue
                stat = path.stat()
                row = file_metadata(self.name, str(path.resolve()), stat.st_mtime, stat.st_size)
                if row:
                    rows.append(row.copy())
            except (OSError, ValueError, TypeError):
                continue
        return rows, count > MAX_FILES


class ClaudeHistory(JsonlHistory):
    name = 'claude'
    label = 'Claude'
    directory = 'projects'

    def checked_path(self, row):
        path = Path(row['_path'])
        if (path.resolve().parent.parent != (self.root / 'projects').resolve() or
                path.name != row['id'] + '.jsonl' or path.is_symlink() or not path.is_file()):
            raise ValueError('Saved session is outside the native Claude history directory.')
        return path

    def rename(self, row, title):
        path = self.checked_path(row)
        # Same append-only custom-title record as Claude's native session API.
        # Do not create a transcript if another process has already deleted it.
        data = ('\n' + json.dumps({'type': 'custom-title', 'customTitle': title,
                                   'sessionId': row['id']}) + '\n').encode()
        self.append(path, data)

    def delete(self, row):
        path = self.checked_path(row)
        children = path.parent / row['id']
        # Refuse links rather than following them out of the session directory.
        if children.is_symlink():
            raise ValueError('Cannot delete a session whose subagent directory is a symbolic link.')
        if children.exists():
            shutil.rmtree(children)
        path.unlink()


class PiHistory(JsonlHistory):
    name = 'pi'
    label = 'Pi'
    directory = 'sessions'

    def checked_path(self, row):
        path = Path(row['_path'])
        if (path.resolve().parent.parent != (self.root / self.directory).resolve() or
                not path.name.endswith('_' + row['id'] + '.jsonl') or path.is_symlink() or not path.is_file()):
            raise ValueError('Saved session is outside the Pi history directory.')
        return path

    def rename(self, row, title):
        path = self.checked_path(row)
        # Pi's append-only history is a tree. Keep the current branch intact.
        last = next((item for item in reversed(list(records(path, tail=True))) if item.get('id')), None)
        if not last or last.get('type') == 'session':
            raise ValueError('Cannot identify the last Pi session entry.')
        entry = dict(type='session_info', id=uuid4().hex[:8], parentId=last['id'],
                     timestamp=datetime.now(timezone.utc).isoformat(), name=title)
        self.append(path, ('\n' + json.dumps(entry) + '\n').encode())

    def delete(self, row):
        self.checked_path(row).unlink()


class AgentSessions:
    def __init__(self, state, providers=None):
        self.state = Path(state)
        self.providers = providers if providers is not None else [
            CodexHistory(Path(os.environ.get('CODEX_HOME') or Path.home() / '.codex').expanduser().resolve()),
            ClaudeHistory(Path(os.environ.get('CLAUDE_CONFIG_DIR') or Path.home() / '.claude').expanduser().resolve()),
            PiHistory(self.state.parent / 'pi'),
        ]
        self.lock = threading.RLock()
        try:
            self.bindings = json.loads(self.state.read_text())
            if not isinstance(self.bindings, dict):
                self.bindings = {}
        except (OSError, ValueError):
            self.bindings = {}

    def remember(self, provider, session_id, project):
        if not valid_id(session_id) or provider not in {p.name for p in self.providers}:
            return
        with self.lock:
            key = provider + ':' + session_id
            if key in self.bindings and self.bindings[key] == project:
                return
            self.bindings[key] = project
            atomic_write(self.state, json.dumps(self.bindings), mode=0o600)

    def catalog(self, folder, children=False, levels_up=0):
        folder = Path(folder).expanduser().resolve()
        if not folder.is_dir():
            raise ValueError('Choose an existing folder in Files.')
        if levels_up not in (0, 1, 2):
            raise ValueError('Choose a folder range between 0 and 2 levels up.')
        folders = (folder, folder.parent, folder.parent.parent)[:levels_up + 1]
        rows, truncated = {}, False
        providers = []
        for provider in self.providers:
            available = bool(shutil.which(provider.name))
            providers.append(dict(id=provider.name, name=provider.label, available=available))
            items, limited = provider.rows()
            truncated |= limited
            for row in items:
                cwd = Path(row['cwd'])
                if cwd not in folders and not (children and cwd.is_relative_to(folders[-1])):
                    continue
                key = provider.name + ':' + row['id']
                rows[key] = {**row, 'available': available, 'manageable': available or provider.name in {'claude', 'pi'},
                             'project': self.bindings.get(key), 'relative_folder': os.path.relpath(cwd, folder)}
        return dict(folder=str(folder), sessions=sorted(rows.values(), key=lambda r: r['updated'], reverse=True),
                    providers=providers, truncated=truncated)

    def find(self, folder, provider, session_id):
        if not folder:
            raise ValueError('Choose a folder in Files first.')
        if not valid_id(session_id):
            raise ValueError('Invalid saved session ID.')
        row = next((r for r in self.catalog(folder)['sessions'] if r['provider'] == provider and r['id'] == session_id), None)
        if row is None:
            raise ValueError('Saved session was not found in this folder. Refresh the list.')
        return row

    def live_path(self, provider, session_id, cached=None):
        """Resolve just this terminal's native log, never a client-supplied path."""
        if not valid_id(session_id):
            return None
        adapter = next((p for p in self.providers if p.name == provider), None)
        if not adapter:
            return None
        pattern = {'codex': 'sessions/*/*/*/*', 'claude': 'projects/*/',
                   'pi': 'sessions/*/*_'}[provider] + session_id + '.jsonl'
        for path in ([Path(cached)] if cached else adapter.root.glob(pattern)):
            try:
                if path.is_symlink() or path.parent.is_symlink():
                    continue
                path = adapter.checked_path({'_path': path, 'id': session_id})
                if cached:
                    return path
                stat = path.stat()
                row = file_metadata(provider, str(path), stat.st_mtime, stat.st_size)
                if row and row['id'] == session_id:
                    return path
            except (OSError, ValueError, TypeError):
                continue
        return None

    def preview(self, row, *, active_since=None):
        path = Path(row['_path'])
        messages = deque(maxlen=100)
        total = 0
        truncated = path.stat().st_size > WINDOW
        actions = deque(maxlen=5)
        for record in records(path, tail=True):
            item = message(record, row['provider'])
            if item:
                total += 1
                messages.append(item)
            if active_since is not None and timestamp(record.get('timestamp')) >= active_since:
                actions.extend(tool_actions(record, row['provider']))
        # Limit the HTTP response as well as the disk read.
        kept, size = [], 0
        for item in reversed(messages):
            if size + len(item['text']) > 80000:
                break
            kept.append(item)
            size += len(item['text'])
        result = dict(messages=list(reversed(kept)), truncated=truncated or total > len(kept) or any(m['truncated'] for m in kept))
        if active_since is not None:
            result['actions'] = list(actions)
        return result

    def rename(self, row, title):
        if (not isinstance(title, str) or not title.strip() or len(title.strip()) > 180 or
                any(ord(char) < 32 or ord(char) == 127 for char in title)):
            raise ValueError('Enter a title of 1–180 characters without line breaks or control characters.')
        title = title.strip()
        provider = next(p for p in self.providers if p.name == row['provider'])
        provider.rename(row, title)
        file_metadata.cache_clear()
        return self.find(row['cwd'], row['provider'], row['id'])

    def delete(self, row):
        provider = next(p for p in self.providers if p.name == row['provider'])
        provider.delete(row)
        file_metadata.cache_clear()
        self.bindings.pop(row['provider'] + ':' + row['id'], None)
        try:
            atomic_write(self.state, json.dumps(self.bindings), mode=0o600)
        except OSError:
            # Native deletion already succeeded; a stale association alone must
            # not report a failed delete that can no longer be retried.
            logging.getLogger(__name__).warning('Deleted agent conversation; could not clear its saved project association')


def public(row):
    return {key: value for key, value in row.items() if not key.startswith('_')}


class LiveChat:
    """Bounded, public turns for one PTY. Native history replaces provisional text."""

    def __init__(self):
        self.lock = threading.Lock()
        self.session_id = self.path = self.turn = None
        self.working = False
        self.started = None
        self.partial = ''
        self.recent = deque(maxlen=16)
        self.version = 0
        self.sequence = 0
        self.stream_revision = 0

    def bind(self, session_id, path=None):
        if self.session_id != session_id:
            self.session_id, self.path = session_id, path
            self.recent.clear()
            self.working = False
            self.started = None
            self.partial = ''
            self.version += 1

    def append(self, role, text):
        self.recent.append(dict(role=role, text=text[:12000], truncated=len(text) > 12000))

    def start(self, session_id, turn, prompt):
        with self.lock:
            self.bind(session_id)
            self.turn, self.working, self.partial = turn, True, ''
            self.started = time.time()
            self.append('user', prompt)
            self.version += 1
            self.sequence += 1

    def update(self, turn, text):
        with self.lock:
            if not self.working or turn != self.turn or text == self.partial:
                return False
            self.partial = text
            self.stream_revision += 1
            return True

    def finish(self, turn, answer):
        with self.lock:
            if not self.working or self.turn != turn:
                return
            if isinstance(answer, str) and answer.strip():
                self.append('assistant', answer)
            self.working, self.partial = False, ''
            self.started = None
            self.version += 1

    def read(self, manager, provider, since=None):
        # Snapshot state before disk I/O so a large log cannot block a prompt.
        with self.lock:
            sid, cached, revision = self.session_id, self.path, self.version
            recent, partial = list(self.recent), self.partial
            stream_revision = self.stream_revision
            state = dict(session_id=sid, working=self.working, sequence=self.sequence)
            started = self.started
            if started is not None:
                state['elapsed'] = max(0, time.time() - started)
        path = manager.live_path(provider, sid, cached)
        stat = path.stat() if path else None
        base = f'{revision}:{stat.st_mtime_ns}:{stat.st_size}' if stat else str(revision)
        version = f'{base}/{stream_revision}'
        if version == since:
            return {'unchanged': True}
        # A token burst shouldn't reread or resend the rest of the transcript.
        if partial and since and since.partition('/')[0] == base:
            return dict(version=version, partial=partial)
        if path != cached:
            with self.lock:
                if sid == self.session_id:
                    self.path = path
        data = (manager.preview({'provider': provider, '_path': path}, active_since=started)
                if path else dict(messages=[], truncated=False))
        messages = data['messages']
        if not messages:
            messages.extend(recent)
        elif recent:
            # Hooks can precede the log write. Fill only the missing tail of
            # the current turn, retaining native intermediate assistant blocks.
            prompt = next(m for m in reversed(recent) if m['role'] == 'user')
            logged = next((m for m in reversed(messages) if m['role'] == 'user'), None)
            if not logged or logged['text'].strip() != prompt['text'].strip():
                messages.append(prompt)
            answer = recent[-1]
            if answer['role'] == 'assistant' and (messages[-1]['role'] != 'assistant' or
                                                  messages[-1]['text'].strip() != answer['text'].strip()):
                messages.append(answer)
        if partial and (not messages or messages[-1]['role'] != 'assistant' or
                        messages[-1]['text'].strip() != partial.strip()):
            messages.append(dict(role='assistant', text=partial, streaming=True))
        return dict(**data, **state, version=version)
