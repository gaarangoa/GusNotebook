# GusNotebook

**Traceable data science, from exploration to communication.**

GusNotebook connects analysis, AI collaboration, and scientific communication
in one workspace. Jupyter-compatible notebooks, AI agents, and visual document
editing support the analysis lifecycle, with human review and scientific
judgment at the center.

Track agent requests, code changes, executions, and analyst notes at the cell
level. Bring notebook outputs—including tables and visualizations—directly into
web pages and HTML presentations, using provenance snapshots to keep shared
results connected to the analysis that produced them.

Designed for everyday research in biopharma and other fields where traceability
matters, GusNotebook helps you review agent contributions, document analytical
decisions, and communicate findings with a clear record of how they evolved.

Runs on **macOS and Linux (including WSL)**, locally or on a remote computer.
Agent CLIs are optional. Install them where the workspace runs.
Use the history icon at the top of the chat panel to
find, preview, rename, resume, or delete saved Claude, Codex and Pi conversations.
The list opens on the current **Files** folder and includes all its subfolders.
Choose **All sessions** to browse the whole machine. [Folder session history](docs/agent-sessions.md).

## Typing to an agent

Click the robot icon and choose **Codex**, **Pi**, or **Claude** under
**New chat**. This starts a fresh chat in the folder shown in **Files**.
The message box appears when you start or resume a chat. **Enter** sends
your message and **Shift+Enter** adds a line.

Click the current window name to switch between open chats and terminals.
Each keeps its own draft. Closing a window with **×** selects another running
agent first, then a running terminal.

To hand off a conversation, wait for the current reply to finish. Click the
robot, choose an agent under **Continue this chat with**, and send your next
message. The new agent opens in the original folder and receives excerpts
of earlier messages and replies. These can include selected document text
and become part of the new agent's saved history. The original chat stays
open. Choose **New chat** to start without sharing earlier messages.

Type `/` at the start of a message to browse commands for the active agent.
Click a picker such as `/model` or use the arrow keys and **Enter** to open
its live options above the message box. Tap an option or use the arrows to
highlight it, then press **Enter** to confirm. **Esc** goes back. The agent
may ask for another choice, such as a reasoning level, in the same panel.

When Claude, Codex or Pi asks a question or requests approval during a task,
Chat shows recognized menus above the message box automatically. Tap a choice
to highlight it, then use **Enter** to confirm. Use **Space** to toggle
checkboxes when offered. If you open a notes field or a custom answer, type
in the message box. Your unsent draft returns when you finish answering.

**Tab** fills the command without running it, so you can supply arguments.
You can also type unlisted commands in full. Claude lists the notebook skills
available when that terminal started. If a particular command uses an
unrecognized layout, the terminal icon opens the same session.

Replies update in place. Pi streams text directly. Claude and Codex show a
live preview when their output is recognizable, then use the conversation
as the agent saves it. Scroll up to read earlier messages without losing
your place. The down arrow jumps to the newest reply.

While an agent works, Chat shows elapsed time and the latest action it
can identify. Open **Recent** to see up to five actions. The display clears
when the turn ends or you interrupt it. GusNotebook keeps these labels out
of saved messages and agent handoffs. The agent's own logs are unchanged.

Use `/resume` to choose a conversation for this agent and folder. If another
GusNotebook workspace has it open, **Close and resume here** asks you to
confirm before stopping that terminal. If another app owns a Codex conversation,
close it there and choose **Retry**, or choose **Fork** to work on a copy.

For raw output, click the terminal icon beside the message box. **Back to chat**
restores the same draft and session. If Claude asks about folder trust, review
the path and make your choice in Chat. **Review setup** opens the terminal
for setup screens that Chat doesn't recognize.
Use **New terminal** beside the robot in the right panel to open a plain shell in the folder
shown in **Files**. The top-right panel button shows or hides chats and terminals.

## Comment on a selection

Select text in Markdown, an HTML preview, a notebook cell or its output.
Choose **Comment**, type your request and press **Enter** or **Send**.
Use **Shift+Enter** for a new line and **Esc** to cancel. The box shows which
agent will receive the comment. If no suitable agent is running, sending starts
the last agent you chose. Comments never go to a shell.

The agent receives your request, the file path, the selected text and the cell
ID when applicable. Selections over 12,000 characters are excerpted. A thin
outline pulses around the selected passage or the entire notebook cell.
After you send a comment, the outline fades when the agent finishes or the
target changes. Click **×** in the margin to clear it sooner. Older terminals
without completion hooks use a pause in terminal output as a fallback.

## Phone browsers

Open the same workspace link on your phone. Tap the top-right panel button
to show your chats. Tap the robot to start a chat or **New terminal** to start a shell.
Type in the message box and tap **Send**.
Use the arrow keys and **Enter** for choices inside the terminal. Each open
terminal keeps its own draft while you switch windows. If the connection drops,
tap **Reconnect** to reattach without resending the draft.

Tap an HTML file in **Files** to view it. On phones and HTTPS connections,
the preview uses the app connection and an isolated frame. Wide slides fit
the screen automatically. Standalone reports work best. The preview can
include local scripts, images and stylesheets up to 24 MiB total and supports
relative CSV, TSV and JSON data requests up to 8 MiB each. Pages that need
origin-specific storage or additional module imports may require a dedicated
web server.

## Activity timeline

Open **History** from the sidebar clock or choose **Activity timeline** in the
workspace menu. It opens on the current **Files** folder. Switch to **Session**
to follow work across files, or **Document** to focus on a file or notebook cell.
Choose **By time** to see the sequence of events or **By request** to follow a
prompt through linked replies, edits, and executions.

Select an event to inspect its source, compare code revisions, or preview saved
HTML slides with scripts disabled. The timeline reads existing notebook records,
project logs, saved agent conversations, change recordings, and local Git commits.
It can only show what those sources retained. A change observed during a recording
doesn't establish who made it. Use **Change history** to undo recorded changes.

## Sessions and generated files

Choose **+ → Session** and select an existing folder. Use **Edit session**
to set the title, folder, agent instructions or organization later. Browsing
Files changes the last location you see without moving the session root.

- **Standard** is the default for new sessions. Folders appear as needed.
- **Free** keeps your existing code layout and Git settings. Existing sessions
  and the automatic first session start here.
- **Custom** lets you rename the four top-level folders.

In **Sessions**, click the folder icon beside a session to set its
**Artifacts directory** without switching sessions. You can also set it in
**Edit session**. Browse to a local or mounted folder on the computer
running the session. To create a subfolder there, click **New folder**,
enter a name and click **Create**. The picker opens the new folder immediately.
Leave the field blank or click **Use session folder** to keep outputs directly
under the session folder. For a separate destination, click **Select** and
check the path in the preview. For a session named `Study A`, choosing
`/outputs` creates `/outputs/Study A` when you save. Choosing `/outputs/Study A`
uses it directly. Renaming a session keeps the saved path. Changing the
destination leaves previous files in place.

| Contents | Standard destination | Base |
| --- | --- | --- |
| Notebooks, source, tests | `code/notebooks/`, `code/src/`, `code/tests/` | Session folder |
| Downloads and saved connector results | `data/raw/` | Output root |
| Derived datasets | `data/processed/` | Output root |
| Trained models | `models/` | Output root |
| HTML, PDFs and decks | `results/reports/`, `results/presentations/` | Output root |
| Figures, tables and metrics | `results/figures/`, `results/tables/`, `results/metrics/` | Output root |

Claude, Codex, Pi and inline AI receive short instructions about the current
destinations. The CLI shows the paths or creates just the parent directories
for a new filename. For a single catalog input, `--source` mirrors the source
name and its folders below `raw/`. For instance, a file in the **Lab** source
at `raw/run1/samples.csv` maps to `data/processed/Lab/run1/clean.parquet`.

```sh
gusnb data output
gusnb data output notebooks analysis.ipynb
gusnb data output processed clean.parquet --source /shared/lab/raw/run1/samples.csv
gusnb data output reports summary.html
```

Catalog inputs are read-only for session outputs by default. To save a
reusable conversion alongside an original, explicitly allow dataset writes
in the session and use `gusnb data output standardized samples.parquet
--source /shared/lab/raw/run1/samples.csv`. This returns a new path under
`raw/standardized/run1/`. Writing regular outputs to a shared dataset also
requires explicitly choosing the artifacts directory there. The source
must be writable. Manual exports can still target a writable catalog source.
These settings guide agents and GusNotebook tools. Shell commands and
Python code retain their operating system permissions.

Standard and Custom append missing rules to the session's `.gitignore`
for generated data, models, results, artifacts, environments and caches.
They leave existing rules and tracked files in place. Code, tests and
notebooks remain eligible for Git. Repository initialization is optional.
Review embedded notebook outputs before committing. The Git panel warns about
staged notebooks of 1 MiB or larger. Use `git add -f results/reports/summary.html`
to include a specific ignored report after reviewing it.

## Python environments

Open **Environments** in the left sidebar. The catalog is shared by sessions
on the same computer. A remote server has its own catalog and interpreters.
Choose **Environments folder** to store all new environments together.
Leave it blank to store them directly in the current session's root folder.
If the configured folder is unavailable, creation stops until you reconnect
it or change the setting. Existing environments stay where they are.

Each creation uses the session title and the next version, such as
`Study A-v1` and `Study A-v2`. The same rule applies to the notebook
picker, the catalog, `gusnb env create` and `gusnb project prepare`.
Open the notebook's kernel menu and click the folder at the top to browse
its environments, including ones you haven't registered.

- **Add → Create** builds a named environment with uv and includes
  `ipykernel`. You can choose a Python version, packages, editable local
  repositories and a description. Check the destination before creating it.
- **Add → Add existing** registers a trusted Python environment in place.
  GusNotebook runs its interpreter to read installed package metadata.
  Give it a unique name and a short description of when to use it.
- Click a name to inspect packages or use that environment for the active
  notebook. Switching kernels clears live variables. New terminals opened
  for that notebook inherit its interpreter. Running terminals keep theirs.
- Use the pencil to edit the name or description. **Remove from catalog**
  leaves the environment on disk and preserves notebook bindings.

Claude, Codex and Pi receive a short reminder to use the managed creation
commands. They can look up names and packages on demand. Commands run
independently in a shell, such as `python -m venv`, choose their own paths.

```sh
gusnb env list
gusnb env create --python 3.12 --package pandas --package matplotlib
gusnb env info "Time series" --filter pandas
gusnb -n analysis.ipynb env use "Time series"
```

Selecting the same named environment keeps a live kernel running.
Switching a live kernel by name requires `--restart` after confirming
that its variables can be cleared. Wait for running cells to finish first.
The existing `gusnb env` and `gusnb env /path/to/venv` commands still work.

## Data catalog

Select **Data catalog** in the left sidebar and choose **+ Add**. Pick
an existing folder on the computer running GusNotebook. A mounted bucket,
network share or external disk works like any other folder. When using a
tunnel, add the folder on the remote computer. Each computer keeps its own
sources and default catalog selection across sessions. Artifact destinations
belong to individual sessions.

The first writable local folder becomes the default unless you have selected a bucket. The star
marks it in the tree. Use **…** beside a source to change the default,
switch to read-only access or remove the source. Removing a source leaves
its files in place. These preferences apply to catalog operations. They
do not change OS permissions, redirect arbitrary Python or shell writes,
or grant a managed project access through its `data/access.yaml` policy.

Use the chevron beside a source or folder to expand it in the sidebar.
Click its name to open that location in the catalog. Click a file name to
open its details, including the schema and retrieval history when available.
The search icon in the sidebar header opens a search across all sources.
Search examines up to 20,000 local entries per request. The browser skips hidden entries and
symbolic links. Select a file to copy its path or **Insert into notebook**.
The new cell stays unexecuted until you run it. CSV headers and Parquet
schemas are read on demand. Parquet row counts come from the file metadata.

To export a connector result, enable **Save results** before the query,
then select **History → Save result** on the saved call. The destination
defaults to the session's raw folder. You can also choose a writable catalog
source. Enter a relative JSON filename such as `studies.json`.
GusNotebook creates missing subfolders under the
destination and refuses to overwrite a file. The exported JSON contains
the MCP result. Anyone with access to the destination can read it subject
to the filesystem's permissions. The original snapshot stays in session
history. In the originating session, inserting the unchanged catalog copy
also links the retrieval to the notebook and verifies its checksum on run.

Agents can look up the catalog on demand. Paths can be absolute within a
source or relative to the default folder. Registration records metadata
and an optional note without copying the file. Files already appear in
the browser without registration.

```sh
gusnb data sources
gusnb data list raw
gusnb data search TCGA
gusnb data info raw/mutations.parquet
gusnb data register processed/summary.csv --note "Study totals"
gusnb data save RETRIEVAL_ID studies.json
```

Source settings and optional registration records live in
`data-catalog.json` and `data-receipts/` under the app's state directory.
The CLI save command uses session raw storage. Omitting the filename
uses the connector name and retrieval ID.

### Data for a notebook or HTML document

Open **Data** in the document toolbar. The picker starts in the default
catalog source. Choose files, folders or S3 prefixes across sources, or
select **Browse this computer** for a local file or folder outside the
catalog. Checking a folder includes its descendants. Click **Save** to
apply the selection to the next message. Use **Clear all → Save** to
restore the usual access.

Selections belong to each document in the current session. GusNotebook
stores references in its session settings. Picking a file leaves the
general catalog, notebook contents and exported HTML unchanged.

Claude, Codex and Pi receive the data rule with each request. Inline AI
also gets the rule when generating a cell. Only the paths are included.
For large selections the chat agent can look up paths with
`gusnb data allowed`. Use `gusnb data info PATH` to inspect an input or
`gusnb data insert PATH` to add a loader cell without executing it.

While a selection applies, GusNotebook filters the agent's catalog,
narrows managed project inputs and blocks tool calls through its connector
relay. Existing project permissions still apply. The agent's own tools,
shell and Python kernel retain their operating system permissions. Use
filesystem or process isolation when you need a hard access boundary.

### S3 and S3-compatible storage

1. In **Data catalog → Add source**, choose **Amazon S3** or
   **S3-compatible storage**. Enter a bucket or a prefix such as
   `s3://research-lake/genomics/`. It appears in the catalog without a
   system mount or a local sync.
2. Use the host's default AWS credentials or select a
   [named AWS profile](https://docs.aws.amazon.com/boto3/latest/guide/credentials.html).
   For SSO, sign in on the computer running GusNotebook. A compatible service
   requires an explicit profile and a trusted HTTPS endpoint, such as
   `https://storage.example.org`. HTTP is supported on loopback for local
   services. Set a region if your provider requires one. The catalog stores
   the profile name and connection settings. Access keys stay out of the
   catalog and generated cells.
3. Click **Test connection** to check listing access to the selected prefix,
   then **Add source**. The check makes no writes. Give the profile
   `s3:ListBucket` for that prefix and `s3:GetObject` for files you need.
   For a tunnel, both the credentials and downloaded files live on the host.
4. Buckets start read-only. To upload a local catalog file or export a saved
   MCP result, grant the profile `s3:PutObject` and enable **Allow catalog
   saves** on the destination. **Default save location** is a separate opt-in
   for cloud storage. Catalog permissions apply to the app's operations.
   Use provider permissions to enforce access for notebooks and shells.

Open a folder to list one page at a time. With a cloud source configured,
press Enter or click the search icon to search file names. A search checks
up to five pages of 1,000 objects per S3 source. Listing and reading may
incur provider charges. File details request metadata and, when applicable,
byte ranges for a CSV or TSV header (up to 64 KiB) or a Parquet footer
(up to 2 MiB). Hidden and ambiguous object paths are skipped.

Select an object to copy its URI, **Download** it to a writable local
source or **Insert into notebook**. The cell uses the selected profile
when run. Custom kernels need Boto3 plus PyArrow for Parquet or pandas
for tabular text. Parquet cells create a lazy reader. Use
`data_genes.read(columns=["gene"])` or `data_genes.iter_batches()`
for a file named `genes.parquet`. If temporary credentials expire, renew
the sign-in and run the cell again.

Select a local file and choose **Upload** to send it to a writable bucket.
Uploads use one [conditional PUT](https://docs.aws.amazon.com/AmazonS3/latest/API/API_PutObject.html)
up to 5 GiB. For concurrent writers, use an endpoint that honors
`If-None-Match`. Removing a source never deletes remote objects.

```sh
gusnb data list s3://research-lake/genomics/
gusnb data info s3://research-lake/genomics/genes.parquet
gusnb data download s3://research-lake/genomics/genes.parquet raw/genes.parquet
```

The download command uses the session's raw folder. The browser also
lets you pick a writable local catalog destination before the transfer.

## MCP connectors

1. Open **Connectors** in the left sidebar and click **Add**.
2. Paste a Streamable HTTP endpoint, confirm the suggested name and click
   **Connect**. If you only have a setup page, select an agent under **Setup**
   and click **Send to chat**. Review its proposed endpoint or local command
   before clicking **Register**. Keep secrets out of links and chat messages.
3. If the connector needs authentication, click **Sign in** in the sidebar
   and approve access on the provider's site. For a bearer token, click
   **Use token** and paste it in the masked field. Use HTTPS or localhost
   for both GusNotebook and the MCP server.
4. Start or resume a Codex, Claude or Pi chat. Connectors are available in
   all existing and new sessions by default. Open a connector and uncheck
   **Use in this session** to turn it off in just the current session.
   GusNotebook remembers the choice across restarts. Connectors previously
   disabled globally stay off until you enable them in a session.

The library and saved sign-ins are shared on this computer. A tunnel uses
the remote computer's library by default. Disabling a connector blocks subsequent
managed requests from that session. After enabling it again, start a fresh
agent to reconnect. These controls govern GusNotebook's connector configuration
and relay. They do not isolate files, processes, notebooks or separately
configured agents running under the same operating-system account.

**Verified** means the endpoint answered initialization and, if it offers
tools, tool discovery. **Connected** means that check passed with credentials.
An HTTP 403 on one tool leaves the other tools available. Local stdio commands show
**Registered** and run with your account permissions when an agent loads
them. They use their own authentication.

GusNotebook supports [MCP OAuth](https://modelcontextprotocol.io/specification/2025-11-25/basic/authorization)
with PKCE and dynamic public client registration. If the provider requires
a pre-registered public client, use the redirect URL shown in Connectors and
enter the client ID. GusNotebook refreshes access tokens when the provider
issues a refresh token.

Saved credentials live in owner-only files under `connector-credentials/` in
GusNotebook's state directory. These files are unencrypted. Protect the
directory and its backups. **Sign out** deletes saved credentials for all
sessions. **Remove** also deletes the registration. Revoke the provider's
grant on its site if needed.

The setup agent uses `gusnb connector propose` with the current chat's setup
ID. The CLI can also show registered names with `gusnb connector list`.
GusNotebook passes approved servers to Codex and Claude at launch and uses
a separate Pi configuration for each session. Server IDs start with `gusnb_`.

### Share MCPs with a remote computer

1. Update both installations. On your local computer, open **Tunnels → … →
   Details** and turn on **Share connectors** for a trusted tunnel. This
   setting is off by default and is remembered for that tunnel.
2. On the remote computer, select a session, open **Connectors**, expand an
   **Inherited** connector and turn on **Use in this session**. Each remote
   session starts with inherited connectors off and remembers its own choices.
3. Start or resume a Codex, Claude or Pi chat. To end sharing, turn off the
   tunnel switch or disconnect. Reconnect and start or resume a chat to use
   those connectors again.

Sharing makes all verified, available HTTP connectors on the local computer
available for selection, including new ones. Local commands stay local.
The remote computer's own registrations take precedence over matching names
or endpoints. Local sessions, their settings, chats and history stay separate.
The remote session controls **Save results** and keeps its own retrieval history.

Anyone with access to the remote app can enable shared connectors and call
tools with the local account's permissions. Requests and results pass through
the sharing computer, which handles sign-in and token refresh. GusNotebook
does not copy saved credentials to the remote computer. Only one computer
can provide shared connectors to a remote app at a time.

`gusnotebook --connect NAME` honors the saved tunnel preference.
Use `--share-connectors` or `--no-share-connectors` with `--connect` to
override it for a single connection.

### From a connector to a figure

The clock on a connector opens **History** at its latest tool call. The
session records tool names, endpoints or local executables, timestamps,
status, bounded arguments and a SHA-256 checksum of the canonical JSON
result. Common credential and patient identifier fields are redacted, but
queries can still contain sensitive text. Check the query before sharing a
notebook or report. Large responses and unsupported formats may have only
an activity record.

1. If you have permission to retain the data, enable **Save results** before
   the query. This option is off by default for each connector in each session.
   GusNotebook stores successful tool responses up to 8 MiB as `.result` files
   alongside `.json` receipts in `connector-history/<internal-session-id>/`
   under its state directory, normally `~/.config/gusnotebook/`. The files are
   owner-only and unencrypted on the computer running GusNotebook. Turning
   off capture stops future saves and leaves existing snapshots in place.
2. In History, select a saved call and click **Send to notebook**. Run the
   new cell to verify the checksum and load the saved MCP result. From an
   agent, use `gusnb connector history` and `gusnb connector import ID`.
   The import adds a cell without running it or repeating the external call.
3. Use the generated variable in your analysis. Run the dependent cells in
   that kernel. Copy the output with provenance or use `gusnb export-output`.
   Expand **Data sources** in the HTML figure to inspect the retrieval and
   linked cells. The report includes source metadata. Re-running the loader
   also requires the original local snapshot.

GusNotebook infers downstream references from Python variable reads and
assignments in executed cells. Manual copy and paste, dynamic code, modified
loaders, mutations and external files can break the chain. A kernel restart
clears live bindings. Run the loader and dependent cells again to rebuild them.

## Pi with local or network models

1. Install the [Pi CLI](https://pi.dev/) on the computer running GusNotebook.
   Use the standalone installer or, with Node.js 22.19 or newer, run
   `npm install -g --ignore-scripts @earendil-works/pi-coding-agent`.
   Check `pi --version` and restart GusNotebook if its PATH changed. This integration
   was tested with Pi 1.10.0.
2. Open **Settings → Pi**. Enter the base URL of a trusted
   [OpenAI-compatible server](https://github.com/earendil-works/pi/blob/main/packages/coding-agent/docs/models.md).
   For Ollama try `http://127.0.0.1:11434/v1`. For LM Studio try
   `http://127.0.0.1:1234/v1`. On a LAN use a reachable address such as
   `http://gpu-box.local:1234/v1`. In a tunnel, localhost refers to the computer
   hosting the workspace.
3. Enter an API key if required. **Find models** requests the server's
   `/models` list. Select a model with tool calling, or enter the exact ID
   manually if discovery is unavailable. Match the context window to the
   server setting. Save your settings, click the robot, and choose **Pi**
   under **New chat**.

Pi runs file and shell tools on the workspace computer. Prompts, notebook
context and tool results go to the configured server via streaming
`/chat/completions`. Resuming a conversation uses the current server and can
send it prior messages. Only use servers you trust with that data. The URL,
model and context size apply to new terminals across workspaces. The optional
key is held in memory for that URL until GusNotebook stops.

GusNotebook launches Pi in offline mode to skip background downloads. It
loads the notebook extension and four tools (`read`, `bash`, `edit` and
`write`). With connectors enabled it also loads MCP and tool search so Pi
can discover tools on demand. Claude, Codex and Pi share a small prompt. GusNotebook adds a
short list of enabled skills, a brief project reminder when linked, and up
to 512 characters from the focused cell or selection. Cell outputs, source
catalogs and detailed project rules stay out of the automatic prompt.
Explicit workspace instructions still apply.

## Skills for agent prompts

**All skills start enabled.** Open **Skills** and uncheck any you want to
leave out of prompts in this session. Choices save automatically, even if
you turn them all off. Each new session starts with every skill enabled.

Choose **New skill**, name it, and write the instructions in Markdown.
Code is optional. Saving a new skill enables it in every session. Editing
or renaming an existing skill preserves each session's choices.

Choose a **Group** in the editor. **Agents** skills go to Claude, Codex and Pi
when enabled. Check **Also use for inline AI** to share one with inline code
generation. **Linked projects** skills apply only in linked analysis projects.

| Skill | What it does |
| --- | --- |
| [d3-visualization](src/gusnotebook/bundled_skills/d3-visualization/SKILL.md) | Use local D3.js for notebook charts, including Vis requests and inline AI cells. |
| [html-slide-deck](src/gusnotebook/bundled_skills/html-slide-deck/SKILL.md) | Create a standalone HTML presentation or extend a linked deck. |
| [notebook-python](src/gusnotebook/bundled_skills/notebook-python/SKILL.md) | Reuse live variables, group imports and display rich results in Python cells. |
| [project-report](src/gusnotebook/bundled_skills/project-report/SKILL.md) | Embed executed notebook outputs in a project report. |
| [project-notebooks](src/gusnotebook/bundled_skills/project-notebooks/SKILL.md) | Organize notebooks by scientific question and share Python modules. |
| [project-git](src/gusnotebook/bundled_skills/project-git/SKILL.md) | Review and commit related analysis changes together. |

These [bundled skills](src/gusnotebook/bundled_skills) are copied to your editable
library once. Upgrades preserve edits and enable newly added skills. When
upgrading from the opt-in version, an empty selection adopts the new defaults
and a nonempty selection is kept.
An unmodified `plot-defaults` starter becomes `d3-visualization` and keeps its
selection. After upgrading, start a new agent to clear old startup instructions.

Changes apply on the next prompt, even in an open agent terminal. Unchecking
a skill stops future inclusion. Earlier messages stay in the conversation.
Short rules can appear inline. Agents use `gusnb skill` to list enabled
skills and `gusnb skill ID` to load one when relevant. Long skills are
paged with `--offset`.

Click the **pencil** or press **F2** to edit or rename a skill. Click the
**trash can** and confirm to delete its folder. Edits and deletions apply to
all sessions. To turn a skill off in just one session, uncheck it.

To put a snippet in a notebook, right-click the skill and choose **Insert code**.
This adds the first Python block without running it or changing the selection.

## Install with uv

Install [uv](https://docs.astral.sh/uv/getting-started/installation/) if needed,
then open a new terminal:

```bash
curl -LsSf https://astral.sh/uv/install.sh | sh
```

Install GusNotebook directly from GitHub (requires Git):

```bash
uv tool install 'git+https://github.com/gaarangoa/GusNotebook.git@main'
uv tool update-shell
```

Open a new terminal and launch it from your project directory:

```bash
cd /path/to/your/project
gusnotebook --port 4477
```

The browser opens your workspace. The default port is 8888; the example uses
4477 if 8888 is occupied. No environment activation or frontend build is needed.

Choose **+ → Scientific notebook** for a `.gspy` rich-text document powered by
Quill. Write directly on the page and insert Python to show results inline or
run background steps in the selected kernel. Inspect producing code and the
full recorded history, including deleted steps and output versions, and export
the audit log as `.jsonl`. Ordinary `.ipynb` notebooks remain available.
[Get started with scientific notebooks](docs/gspy.md).

For the optional [linked analysis workflow](docs/analysis-projects.md),
use `gusnb project create NAME /parent/folder` or `gusnb project open PROJECT_ID`.
These managed projects keep their own layout, input permissions in
`data/access.yaml`, notebook-backed reports, environment and provenance
rules. Ordinary sessions need no managed project setup.

Normal launches show startup details, login prompts, and warnings/errors only.
Add `--verbose` to show HTTP requests and detailed tunnel logs when troubleshooting.
Notebook cell outputs and agent history are unaffected.

To install into system Python instead, use:

```bash
uv pip install --system 'git+https://github.com/gaarangoa/GusNotebook.git@main'
```

HTML documents (`.html` and `.htm`) have no file-size limit for opening, visual
editing, previewing, or saving, so reports can include large embedded figures.
PDFs also have no file-size cap and are served to the browser viewer with
byte-range support, without loading them into a text editor.

In a Markdown file, click or tap text in **Preview** to edit headings, paragraphs,
lists, quotes, table cells, and fenced code. Move across paragraphs with the
arrow keys, or hold **Shift** to extend a selection. **Enter** splits a paragraph.
**Backspace** at the start or **Delete** at the end joins adjacent paragraphs.
Table cells and code fences keep their own boundaries.

Click below the last block to add a paragraph. Use **⌘/Ctrl+Z** to undo while
editing and **Esc** to render newly typed Markdown. **Save** or **⌘/Ctrl+S**
writes the same draft you see in **Source**. Use Source for raw HTML, formula
syntax, and link or image destinations.

Markdown files (`.md` and `.markdown`) render fenced `mermaid` blocks as diagrams.
Diagrams follow the light/dark theme and include a **Diagram source** disclosure
with a copy button. Invalid or oversized diagrams show an error and their source.
The renderer is bundled locally, so diagrams work without a CDN connection.

````markdown
```mermaid
flowchart LR
    Data --> Analysis --> Report
```
````


## Tunnels: installation and setup

Install GusNotebook and Microsoft's
[devtunnel CLI](https://learn.microsoft.com/azure/developer/dev-tunnels/get-started#install)
on **both computers**. uv does not install devtunnel.

**macOS:**

```bash
brew install --cask devtunnel
```

**Linux / WSL:**

```bash
curl -fsSL https://aka.ms/DevTunnelCliInstall | bash
export PATH="$HOME/bin:$PATH"
```

**On the remote computer**, start in your project directory:

```bash
cd /path/to/your/project
gusnotebook --tunnel my-research --tunnel-login github --port 4477
```

Follow the displayed login URL and device code. Use the **same account on both
computers**; replace `github` with `microsoft` in both commands for Microsoft login.

**On your local computer**, connect:

```bash
gusnotebook --connect my-research --tunnel-login github
```

Open the local browser address printed by GusNotebook. Files, kernels, and agents
run remotely, with no additional notebook token or password. If needed, use the
full tunnel name printed by the remote computer.

Alternatively, start GusNotebook locally and open **Accounts** at the bottom of
the left bar. **Sign in with GitHub** connects Git and tunnels in one guided
workflow, reusing existing sign-ins. First-time setup requires separate approvals
for GitHub CLI and Dev Tunnels. Microsoft sign-in for tunnels is also available
under **Other sign-in options**. Then open **Tunnels**, click **Refresh**, and
select your tunnel. Use **+** to save a tunnel by its full name.

Use **Accounts → Sign out** to log out of the current GitHub and tunnel accounts
on this computer. This disconnects local tunnel connections and their Git
credential sharing, while keeping saved tunnels. Sign-out uses the same GitHub
CLI and Dev Tunnels sign-ins as the terminal. Other saved GitHub accounts and
separately configured Git credentials are preserved. In a remote workspace,
sign-out affects that workspace's GitHub sign-in and shared credentials only;
manage the tunnel account from the local app.

If either CLI is missing, Accounts offers **Set up GitHub** on macOS and Linux
(Intel or ARM64). It downloads the official tools into GusNotebook's per-user
state directory, shows progress, and continues to sign-in. No administrator
password or Homebrew is needed. Existing installations are reused; a failed or
canceled download can be retried from the same popup.
Linux may also require the distribution's `libsecret` package for tunnel credential storage.

Keep both processes running. Disconnecting locally leaves the remote workspace
running; stopping GusNotebook on the remote computer shuts it down.

The remote app renews its tunnel periodically and retries a disconnected or
expired tunnel without stopping notebooks, kernels, or terminals. To **check or
restart just the tunnel**, connect over SSH. This example uses the SSH host
`spark` and GusNotebook port `1524`; substitute your server and its app port:

```bash
ssh spark

# Check status
PORT=1524 gusnb tunnel status

# Renew and restart the tunnel connection
PORT=1524 gusnb tunnel renew

# Confirm it reconnected
PORT=1524 gusnb tunnel status
```

The status should return `connected` after recovery. Notebooks, kernels, and
terminals keep running during renewal. In GusNotebook's own terminal, omit
`PORT=1524`: use `gusnb tunnel status` or `gusnb tunnel renew` directly.
Reconnect the local client after renewal if it lost its connection.

If the **account login** expired, sign in again on the remote computer first:

```bash
devtunnel user login --github --use-device-code-auth
```

Open the displayed login URL in your local browser and approve the one-time code
with the same account used locally. For Microsoft, replace `--github` with
`--entra`. Then run the renewal command above. This keeps the existing workspace
running; it does not require restarting GusNotebook. A network/service outage or
expired account login can still delay recovery.
