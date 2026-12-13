---
name: project-report
description: Build or update a linked HTML report using executed notebook figures, tables, and metrics.
scope: project
---

# Notebook-backed reports

Use the linked project and its current `layout_paths` from `gusnb project context`.
Keep the user's HTML design and surrounding content.

1. Read `gusnb here --full` and `gusnb project report` to locate the requested
   change. Save the current report revision. When revising an existing result,
   follow its `data-gusnb-notebook` and `data-gusnb-cell-id` to the producing cell.
2. Use the project's approved inputs and uv kernel. Write the analysis, module
   calls and full custom rendering code in the chosen notebook. Explain the
   data choices and limitations in Markdown. Run the cells and check the output.
3. Export the successful result with
   `gusnb -n NOTEBOOK export-output CELL_ID --file FIGURE_HTML` under
   `layout_paths.outputs`. Use `--output N` for a specific displayed output,
   starting at zero. Setup cells need no export.
4. Read the HTML fragment programmatically and insert it at the requested
   position in the report. Preserve its data, code snapshot, provenance and
   history. GusNotebook provides the Source control. Avoid adding another code
   link, redrawing the result in the report or printing embedded libraries.
5. Save with `gusnb project report --file UPDATED_HTML --revision SAVED_REVISION`.
   On a revision conflict, reread and merge the user's edits. Verify both the
   notebook and report. A report figure is a snapshot. To update it, rerun its
   source cell, re-export and replace only that fragment.
