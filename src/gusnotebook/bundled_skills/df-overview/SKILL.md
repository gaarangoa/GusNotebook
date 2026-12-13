---
name: df-overview
description: Inspect a DataFrame's shape, dtypes, missing values and cardinality.
---

Run this before analysing an unfamiliar table. It answers the four
questions that decide what you can do with it — how big, what types, what's
missing, and which columns are categorical — in one output instead of four
half-remembered calls.

```python
import pandas as pd


def overview(df):
    "One row per column: dtype, nulls, distinct values, and an example."
    return pd.DataFrame({
        "dtype": df.dtypes.astype(str),
        "nulls": df.isna().sum(),
        "null_%": (df.isna().mean() * 100).round(1),
        "distinct": df.nunique(dropna=True),
        # A real value, not the first row, which is often blank in dirty data.
        "example": [df[c].dropna().iloc[0] if df[c].notna().any() else None
                    for c in df.columns],
    })


print(f"{len(df):,} rows x {len(df.columns)} columns")
overview(df)
```
