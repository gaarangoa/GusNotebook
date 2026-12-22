# Reports backed by executable notebooks

Available on `main` (developed on `feature/report-first-analysis`).

An agent working in a project folder edits an HTML report or slide deck. Its supporting
Python analysis and complete D3 rendering code live in ordinary Jupyter cells.
The agent runs those cells and embeds their actual outputs into the requested
HTML layout. A figure links back to its generating cell.

Click the robot at the top of the chat panel and choose an agent under **New chat**.
Project instructions apply automatically in
registered project folders and subfolders. Outside them, the normal notebook/HTML
workflow applies. Changing browser tabs does not change the terminal's context.
A terminal can also select a project with `gusnb project create/open`.
Approved input files are referenced at their original paths, without dataset copies.

Projects use three folders. Python sources, notebooks, tests and uv dependency
definitions live under `code/`. Derived datasets live under `data/processed/`
and reports and presentation outputs live under `results/`. New environments
go to the configured **Environments folder** or, when unset, the session root.
The project keeps interpreter metadata in `data/environment/`. The project's **Data**
button opens `data/README.md`, linking recorded datasets to their inputs,
transformations and producing code. `data/lineage.json` and project activity
history retain machine-readable records without copying data.
Git tracks `code/` except `code/tests/`. Data, environments and results are ignored.

Git/GitHub provide version history. Notebook cell metadata preserves prompts,
edits, executions and output provenance. There is no separate run-ID/review
workflow in the normal interface, and no generated analysis API service.
Existing run artifacts remain readable for compatibility.

The HTML editor, notebook kernel picker, terminal placement and existing Git
panel remain the workspace. See [the workflow](analysis-projects.md) for commands
and the exact layout. uv handles dependencies; it is not a filesystem sandbox.
