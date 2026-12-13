---
name: sql-to-df
description: Query a database into a DataFrame with parameters, never string formatting.
---

Use whenever a query takes a value from a variable. Interpolating with
f-strings or `%` is how SQL injection happens, and it also breaks on any value
containing a quote — a surname like O'Brien is enough. Placeholders let the
driver handle quoting and typing.

```python
import pandas as pd
from sqlalchemy import create_engine, text

engine = create_engine(url)          # e.g. "postgresql+psycopg://user@host/db"

# :placeholders, with values passed separately. Never build this with f-strings.
query = text("select id, site, measured_at, value "
             "from readings "
             "where site = :site and measured_at >= :since "
             "order by measured_at")

with engine.connect() as conn:
    df = pd.read_sql(query, conn, params={"site": site, "since": since})

print(f"{len(df):,} rows")
df.head()
```
