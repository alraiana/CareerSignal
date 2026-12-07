"""Load the silver CSVs into MySQL (tables must already exist: run sql/schema.sql first).

In a notebook:
    from load_silver import load_all
    load_all(engine, "silver")

Safe to re-run: tables are emptied (children first) and reloaded inside ONE transaction,
so a failure leaves the database exactly as it was.
"""
import logging
from pathlib import Path

import pandas as pd
from sqlalchemy import text

log = logging.getLogger("load_silver")

# Parents before children (load order). Deletes run in the reverse order.
LOAD_ORDER = ["onet_occupation", "soc_exposure", "skill", "occupation_skill", "task", "task_ai_usage"]


def load_all(engine, silver_dir="silver", chunksize=500):
    silver = Path(silver_dir)
    frames = {t: pd.read_csv(silver / f"{t}.csv") for t in LOAD_ORDER}
    counts = {}
    with engine.begin() as conn:
        for t in reversed(LOAD_ORDER):
            conn.execute(text(f"DELETE FROM {t}"))
        for t in LOAD_ORDER:
            frames[t].to_sql(t, conn, if_exists="append", index=False, method="multi", chunksize=chunksize)
        for t in LOAD_ORDER:
            counts[t] = conn.execute(text(f"SELECT COUNT(*) FROM {t}")).scalar_one()
            assert counts[t] == len(frames[t]), f"{t}: loaded {counts[t]} of {len(frames[t])} rows"
    for t in LOAD_ORDER:
        log.info("%s: %d rows", t, counts[t])
    return counts
