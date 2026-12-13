---
name: checkpoint
description: Cache an expensive step to disk so a kernel restart doesn't redo it.
---

Use for the slow cell in a notebook — a long query, a download, an
hour of feature building. Reruns read the file instead, so restarting the kernel
costs seconds rather than the whole pipeline.

Two rules. Put the checkpoint path somewhere ignored by git, and delete it when
the *inputs* change: a cache keyed only on a filename will happily serve you
yesterday's data all day. If that's a real risk, put a date or a parameter in
the name.

```python
import pathlib
import pandas as pd

CACHE = pathlib.Path("cache")
CACHE.mkdir(exist_ok=True)


def checkpoint(name, build):
    "Return the cached DataFrame, or build it and cache it."
    path = CACHE / f"{name}.parquet"     # parquet keeps dtypes; csv doesn't
    if path.exists():
        print(f"cached: {path}")
        return pd.read_parquet(path)
    df = build()
    df.to_parquet(path, index=False)
    print(f"built and cached: {path}")
    return df


df = checkpoint("readings-2026-q1", lambda: pd.read_sql(query, engine))
```
