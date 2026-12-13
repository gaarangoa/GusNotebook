---
name: notebook-python
description: Write concise Python cells that reuse live variables and show rich notebook results.
scope: agents-inline
---

# Python cell style

Reuse variables, imports and DataFrames from earlier cells when they are
available in the current kernel. Put any new imports at the top of the cell.

Prefer a few clear statements over a dense one-liner. Use short comments to
explain assumptions or decisions that are hard to infer from the code.

Leave the result as the final expression so Jupyter can display rich output.
For example, end a table preview with `df.head()`. Use explicit `display(...)`
calls when the cell needs several outputs and `print(...)` for plain text.
