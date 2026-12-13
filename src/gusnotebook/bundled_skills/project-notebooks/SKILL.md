---
name: project-notebooks
description: Organize a linked analysis project by scientific question and share reusable Python modules.
scope: project
---

# Project notebooks and modules

Use the current `gusnb project context` and its layout_paths for this linked project.

Choose notebooks and modules by scientific purpose.

- Continue the same scientific question in its existing notebook. For a change
  to an existing report figure, follow its data-gusnb-notebook and data-gusnb-cell-id
  provenance and edit that producing cell. Honor a notebook explicitly named by
  the user within this project. Inspect context.notebooks and the code/README.md
  analysis index before creating anything. context.notebook is only the default
  starting notebook, not a requirement to put every analysis in analysis.ipynb.
- For a separate scientific question or independent analysis, create a descriptive
  snake_case notebook directly under layout_paths.notebooks, such as
  cohort_characterization.ipynb or survival_analysis.ipynb. Use `gusnb open PATH`
  to create/open it, then always target it explicitly with `gusnb -n PATH ...`.
  Keep revisions, additional figures and reruns of the same analysis in the same
  notebook; never make timestamped, per-prompt or per-run notebook copies. The
  initial analysis.ipynb may be used for the first question. Do not overwrite or
  reorganize existing notebooks merely to adopt this policy.
- Put reusable transformations, shared calculations, and model components in
  code/src/project_analysis/*.py. Factor logic used by multiple cells/notebooks
  or needed as a reusable component without waiting for a separate refactoring
  request. Keep short, analysis-specific exploration in its notebook. Use explicit
  inputs/parameters and returned results; avoid hidden notebook globals and data
  loading, fitting or file writes on import. Prefer sklearn estimators/Pipelines
  for reusable modeling. No service, API or separate environment is needed.
- The notebook remains the executable scientific record: state the question,
  approved input paths, parameters/seeds, module imports and calls, explanations,
  outputs and interpretation. Link imported project modules in Markdown; do not
  duplicate their implementation into cells. Set up imports from project code/src
  explicitly in a reproducible setup cell, or install the project in editable mode
  into the SAME uv environment. Never depend on a terminal-only PYTHONPATH.
  Run the analysis through notebook cells so calls and results have cell history.
- Document each notebook's purpose, relative link and reusable modules in
  code/README.md, preserving existing notes. After changing a module, reload it
  (or restart the chosen kernel when idle), rerun affected notebook cells and
  re-export affected report outputs. An unchanged import cell does not prove
  that an output matches changed module code. When committing, include related
  modules and notebooks together. Git records module versions, while each cell
  snapshot records its own source. Only notebook runs have cell execution history.
