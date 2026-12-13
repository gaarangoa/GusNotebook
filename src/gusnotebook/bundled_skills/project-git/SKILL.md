---
name: project-git
description: Review and commit related analysis source, notebook and uv changes together in a linked project.
scope: project
---

# Version project work

Use the Git paths from the current `gusnb project context`. Follow the user's
commit and push preferences. Review `git status` and `git diff`, select only
this task's changed source files, notebooks and uv definitions, and inspect
the staged diff before committing with a meaningful message.

Keep the notebook and the versions of imported modules used to produce its
results together. A notebook cell snapshot omits imported module source.
Use Git history and diffs to review previous versions.

Keep commits local unless the user requests a push. Reuse the configured
remote and credentials. If a push is requested and no remote is configured,
ask which repository to use before connecting.
