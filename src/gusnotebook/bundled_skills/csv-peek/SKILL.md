---
name: csv-peek
description: Load a messy CSV as text and convert column types explicitly.
---

Use when a CSV is new to you, or has mixed types, blanks, or ids with
leading zeros. Pandas guesses a dtype per column and quietly turns `007` into
`7`, `1/2` into a date, and a column with one stray `"n/a"` into `object`.
Reading everything as text first makes every conversion yours.

Not for files big enough to matter — strings cost more memory than the parsed
types. Past a few hundred MB, pass an explicit `dtype=` map instead.

```python
import pandas as pd

df = pd.read_csv(path, dtype=str, keep_default_na=False, na_values=[""])
print(df.shape)

# Convert deliberately, one column at a time. errors="coerce" turns anything
# unparseable into NaN rather than raising, so the count below tells you how
# much of the column was junk.
num = pd.to_numeric(df["amount"], errors="coerce")
print(f"{num.isna().sum()} of {len(num)} values in 'amount' did not parse")

df.head()
```
