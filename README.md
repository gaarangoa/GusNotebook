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
Agent CLIs are optional; install and sign in to them where the workspace runs.
Use the **Agent sessions** history button beside **Agent** and **Terminal** to
find, preview, rename, resume, or delete saved Claude/Codex conversations in the
current folder, nearby folders, or across the whole machine. [Folder session history](docs/agent-sessions.md).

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

Use **+ → Project**, then the usual **Agent → Claude or Codex** control
inside its folder, for reports backed by your approved data.
It opens the HTML and linked Jupyter notebook in normal workspace tabs, manages
Python with uv, and keeps the Python analysis and full D3 plotting code visible
in the notebook. Executed outputs are embedded into your HTML layout with
notebook links. Git/GitHub track `code/` and its notebooks; `code/tests/`, data,
environments and results are ignored. Projects use `code/`, `data/`, and `results/`.
Project instructions apply automatically in registered project folders and subfolders.
Outside them, agents keep the normal notebook/HTML workflow. Approved data stays
at its original path; registration creates no dataset copies. Use **Inputs** to
manually list approved data files/directories in `data/access.yaml`; agents receive
this policy and app-managed registration checks it. Terminal and Python processes
still retain their host permissions. Processed datasets
live in `data/processed/`. The project's **Data** button opens `data/README.md`,
linking recorded datasets to their inputs, transformations, producing code, and
agent/user request history.
[Analysis project setup and workflow](docs/analysis-projects.md).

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
