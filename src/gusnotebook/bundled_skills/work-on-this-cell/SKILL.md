---
name: work-on-this-cell
description: Write, run and debug the selected notebook cell.
---

Use when the user asks for something that plainly refers to the cell
they're looking at — "extract the site and n columns", "make this handle missing
dates", "why is this empty?". Their active cell is already in your context: the
app injects it on every prompt, so you don't need to ask which cell or fetch it.

The loop, from anywhere:

```bash
gusnb here                    # the focused cell: source, output, and its id
gusnb here - --run            # replace it from stdin and run it
gusnb undo <cell_id>          # put back what a replace overwrote
```

`here - --run` prints the cell's output back to you, including the traceback if
it raised. That's the signal to iterate on: rewrite, run again, repeat. Three
attempts is usually the point at which the problem is your assumption about the
data rather than the code — stop and say what you found instead of trying a
fourth variation.

Pin the id `here` prints and use it for the rest of the loop. Don't re-run
`here` between attempts: the user may have clicked another cell while you
worked, and you'd silently start editing that one instead.

Two things worth being careful about, because neither is recoverable by the
model:

- **Replacing is destructive.** The old source goes on that cell's undo stack
  (the ↶ in the browser, one step per replace, independent per cell), but the
  user still has to notice and click it. Don't rewrite a cell that already works
  unless they asked you to. When the request is additive — "now also plot it" —
  `gusnb add -` a new cell below instead.
- **"It ran" is not "it's right."** No exception only means no exception. Read
  the output and say whether it's what they asked for; if the frame came back
  empty or a column is all NaN, that's the finding, not a success.

Not for work that isn't about one cell. A refactor across the notebook, or
anything where the answer is a file rather than a cell, is ordinary editing —
use your normal tools and leave the notebook's cells alone.
