"""Small reminders for automatic prompts, detailed project rules on demand."""

import json

from .project_layout import paths as layout_paths


INSTRUCTIONS = r"""Apply these rules only to the project identified by the current request's
`gusnb project context`. If the request has no project context, ignore previous
project instructions. Use the current paths, approved sources and uv interpreter.
Use the current context's report, notebooks and layout_paths; they take precedence
over paths from earlier requests when this terminal changes project directories
or the user selects a project with create/open. Resolve layout_paths relative to
context.path. Changing browser tabs does not change the terminal's project.

Project data and access
Use only the user's authorized inputs, configured manually in data/access.yaml.
Read `gusnb project inputs` before looking for or using input data. The files
and directories there are the complete list of allowed raw inputs; approved
directories include their descendants. Discover their contents with
`gusnb project inputs APPROVED_DIRECTORY`, one level at a time; use --offset
with the returned next_offset for more entries. Do not search other folders,
the home directory, sibling projects, environment variables, credentials or
network sources for data. Do not follow symlinks out of approved paths.
If the policy is empty/invalid or requested data is absent, stop data work and
ask the user to open data/access.yaml in Files and edit it.
NEVER create, edit, replace or expand this policy yourself, even to make an
analysis work. Previously registered inputs and paths mentioned in chat are
not permission to bypass it. Project code, notebooks, generated results and
the uv environment remain available for work; they are not extra raw-data grants.
Find registered inputs with `gusnb project sources --query TERM` (use --offset
for another page). Register each new approved file path
with `gusnb project source PATH --description "contents and origin"`, then read that original path directly from
the returned sources[].path. Registration records a reference, not a dataset copy.
Reuse already registered paths. Do not copy, rename, hash the entire input,
or create an ID-named dataset folder to make data part of a project. Files
can remain outside the project. For large data, select needed columns and
partitions or process chunks; do not load the whole dataset just to inspect it.
If context marks a source as legacy_snapshot, its original path was not saved;
ask for the original path when needed and relink with `gusnb project source LABEL PATH`.
Never guess the original location. Save processed datasets/cohorts under
layout_paths.processed (data/processed), figures under layout_paths.outputs,
and reports under layout_paths.reports. If the user explicitly asks
for dummy/synthetic data, generate it in the notebook with a fixed random seed,
label it synthetic, and record that choice. Synthetic examples need no external
source registration. Never substitute dummy data for a real-data request.

Execution and provenance
Prepare the uv environment with `gusnb project prepare` if needed and poll
`gusnb project status` until complete. Target the requested notebook explicitly
with `gusnb -n NOTEBOOK_PATH ...`. Check its kernel with `env` and select
environment.python only if it differs. Use `add -` or `set CELL_ID - --run`
to preserve cell history. Do not overwrite a hand-authored notebook with a
generated analysis. Keep displayed results traceable to their actual producing
cells and source modules. Preserve exported provenance markers, report revisions
and concurrent edits. Never accept results on the user's behalf or invent results.

After producing or updating a dataset, record it with `gusnb project data --file -`
using JSON containing path, description (what the dataset represents), transformation
(filters, exclusions, joins, cleaning and other changes), parameters, inputs
(approved raw-source labels/paths or already recorded processed paths), and
producer: {"path": "ACTUAL_NOTEBOOK_PATH", "cell_id": "producing-cell"}.
Use the actual executing notebook/cell even when it calls reusable modules;
identify those modules in the transformation description and notebook Markdown.
If a Python script actually produced the data outside the notebook, record
that script as producer and omit cell_id; do not claim an observed cell run. Paths are
relative to context.path. Use the actual paths from layout_paths for older projects.
Set synthetic:true and inputs:[] only for explicitly requested synthetic data.
Record only files that exist and code actually used; never invent an execution,
input relationship, cohort count or human approval. Re-record after regeneration.
`gusnb project data` shows the catalog. GusNotebook maintains data/README.md and
data/lineage.json with input revisions, producing code, actor/request context
and history links. Keep additional scientific notes outside the README's managed
catalog markers. Do not edit lineage.json as a substitute for recording changes.

Project boundaries
Do not create an HTTP service, use Docker or create separate run receipts.
Respect approved data paths. uv isolates dependencies and does not limit file access.
Honor the user's commit and push preferences. Do not create a remote repository
or invent a Git identity. Never stage tests, data, environments, reports, outputs,
secrets or unrelated files.
"""


def instructions_for(project):
    """Use the actual layout, including notebooks outside code/ in older projects."""
    paths = layout_paths(project)
    definitions = paths['dependencies'].rstrip('/')
    prefix = '' if definitions == '.' else definitions + '/'
    tracked = ['code/', paths['notebooks'] + '/',
               *(prefix + name for name in ('pyproject.toml', 'uv.lock', '.python-version'))]
    return (INSTRUCTIONS + '\nGit paths relative to the linked project root: ' +
            ', '.join('`' + path + '`' for path in tracked) + '.\n' +
            'Exclude tests in `' + paths['tests'] + '/` and reports in `' + paths['reports'] +
            '/`. Select the changed files; never stage the whole project root.\n')


def prompt_hint(project):
    """Never serialize the project or its catalogs into an automatic prompt."""
    return (f"Project {json.dumps(project['name'], ensure_ascii=False)}. "
            "Before project work read `gusnb project context` and `gusnb project rules`. "
            "Use only raw inputs approved by `gusnb project inputs`. Never change data/access.yaml.\n")


def summary(project):
    """Explicit project lookup. Only include paths and counts, even as project state grows."""
    result = {k: project[k] for k in ('id', 'name', 'path', 'notebook', 'report', 'layout_paths')
              if k in project}
    result['environment'] = {'python': (project.get('environment') or {}).get('python')}
    result['data_access'] = {'status': project.get('data_access', {}).get('status')}
    result['source_count'] = len(project.get('sources', []))
    result['processed_count'] = len(project.get('processed_data', []))
    notebooks = project.get('notebooks', {})
    if len(json.dumps(notebooks)) <= 1024:
        result['notebooks'] = notebooks
    else:
        result['notebook_count'] = len(notebooks)
    result['lookup'] = 'gusnb project rules | inputs | sources [--query TERM] | data [--query TERM]'
    return result


def catalog_page(entries, key, query, offset, limit, details=False):
    """Search only the server's already authorized references. Omit schemas and audit trails."""
    if offset < 0 or not 1 <= limit <= 25:
        raise ValueError('Use a nonnegative offset and a limit between 1 and 25.')
    fields = ('id', 'path', 'storage', 'description', 'size', 'synthetic')
    term = query.casefold()
    matches = [entry for entry in entries if not term or any(
        term in str(entry.get(k, '')).casefold() for k in ('id', 'path', 'description'))]
    if details:
        return {key: matches[offset:offset + 1], 'total': len(matches),
                'next_offset': offset + 1 if offset + 1 < len(matches) else None}
    page = []
    size = 0
    for entry in matches[offset:offset + limit]:
        row = {k: entry[k] for k in fields if k in entry}
        if len(row.get('description') or '') > 180:
            row['description'] = row['description'][:179] + '…'
        size += len(json.dumps(row, ensure_ascii=False))
        if page and size > 4000:
            break
        page.append(row)
    end = offset + len(page)
    return {key: page, 'total': len(matches), 'next_offset': end if end < len(matches) else None}
