"""Data access + observability helpers for CareerSignal.

- MySQL (RDS) via SQLAlchemy: gold star schemas
- Neo4j (Aura): occupation -> skill graph
- Structured JSON logs to stdout (ECS ships them to CloudWatch /ecs/careersignal-app)
"""
import json
import logging
import os
import sys
import time
from decimal import Decimal

import pandas as pd
import streamlit as st
from sqlalchemy import create_engine, text
from sqlalchemy.engine import URL

APP_VERSION = os.getenv("APP_VERSION", "local")

# ---------------------------------------------------------------- logging
class _JsonFormatter(logging.Formatter):
    def format(self, record):
        payload = {
            "ts": self.formatTime(record, "%Y-%m-%dT%H:%M:%S%z"),
            "level": record.levelname,
            "version": APP_VERSION,
            "msg": record.getMessage(),
        }
        extra = getattr(record, "fields", None)
        if extra:
            payload.update(extra)
        if record.exc_info:
            payload["error"] = self.formatException(record.exc_info)
        return json.dumps(payload, default=str)


log = logging.getLogger("careersignal")
if not log.handlers:
    _h = logging.StreamHandler(sys.stdout)
    _h.setFormatter(_JsonFormatter())
    log.addHandler(_h)
    log.setLevel(logging.INFO)
    log.propagate = False


def event(msg, **fields):
    log.info(msg, extra={"fields": fields})


# ---------------------------------------------------------------- MySQL
@st.cache_resource
def get_engine():
    url = os.getenv("DATABASE_URL")  # tests / local override (e.g. sqlite)
    if url:
        return create_engine(url, pool_pre_ping=True)
    try:
        url = URL.create(
            "mysql+pymysql",
            username=os.environ["DB_USER"],
            password=os.environ["DB_PASSWORD"],
            host=os.environ["DB_HOST"],
            port=int(os.getenv("DB_PORT", "3306")),
            database=os.getenv("DB_NAME", "careersignal"),
        )
    except KeyError as e:
        raise RuntimeError(f"Database not configured (missing {e.args[0]})") from None
    return create_engine(url, pool_pre_ping=True, pool_recycle=1800,
                         connect_args={"connect_timeout": 5})


def _decimals_to_float(df: pd.DataFrame) -> pd.DataFrame:
    for col in df.columns:
        s = df[col]
        if s.dtype == object and s.notna().any() and s.dropna().map(lambda x: isinstance(x, Decimal)).all():
            df[col] = s.astype(float)
    return df


@st.cache_data(ttl=300, show_spinner=False)
def run_query(name: str, sql: str, params: dict | None = None) -> pd.DataFrame:
    """Run a read-only SQL query; cached 5 min; logs duration + row count on cache miss."""
    t0 = time.perf_counter()
    with get_engine().connect() as conn:
        df = pd.read_sql(text(sql), conn, params=params or {})
    ms = round((time.perf_counter() - t0) * 1000, 1)
    event("query", store="mysql", name=name, ms=ms, rows=len(df))
    return _decimals_to_float(df)


# ---------------------------------------------------------------- Neo4j
@st.cache_resource
def get_driver():
    from neo4j import GraphDatabase
    try:
        uri, user, pwd = os.environ["NEO4J_URI"], os.environ["NEO4J_USER"], os.environ["NEO4J_PASSWORD"]
    except KeyError as e:
        raise RuntimeError(f"Neo4j not configured (missing {e.args[0]})") from None
    return GraphDatabase.driver(uri, auth=(user, pwd))


def neo4j_database() -> str:
    return os.getenv("NEO4J_DATABASE", "neo4j")


# Same query as pipeline/load_neo4j.py (kept here so the container image is self-contained)
PIVOT_CYPHER = """
MATCH (cur:Occupation {onet_code:$code})-[a:REQUIRES]->(s:Skill)<-[b:REQUIRES]-(alt:Occupation)
WHERE a.importance >= $min_imp AND b.importance >= $min_imp
  AND alt <> cur AND alt.exposure IS NOT NULL AND cur.exposure IS NOT NULL
  AND alt.exposure < cur.exposure
WITH cur, alt, collect(s.name) AS shared, count(s) AS n_shared
ORDER BY n_shared DESC, alt.exposure ASC
LIMIT $k
OPTIONAL MATCH (alt)-[g:REQUIRES]->(gap:Skill)
WHERE g.importance >= $min_imp AND NOT (cur)-[:REQUIRES]->(gap)
RETURN alt.onet_code AS onet_code, alt.title AS title, alt.exposure AS exposure,
       n_shared, shared, collect(DISTINCT gap.name) AS skills_to_learn
"""


@st.cache_data(ttl=300, show_spinner=False)
def run_pivot(code: str, min_imp: float, k: int) -> list[dict]:
    t0 = time.perf_counter()
    with get_driver().session(database=neo4j_database()) as s:
        rows = [r.data() for r in s.run(PIVOT_CYPHER, code=code, min_imp=min_imp, k=k)]
    event("query", store="neo4j", name="career_pivot", ms=round((time.perf_counter() - t0) * 1000, 1), rows=len(rows))
    return rows


def neo4j_counts() -> dict:
    with get_driver().session(database=neo4j_database()) as s:
        r = s.run("""MATCH (o:Occupation) WITH count(o) AS occupations
                     MATCH (s:Skill) WITH occupations, count(s) AS skills
                     MATCH ()-[r:REQUIRES]->() RETURN occupations, skills, count(r) AS requires""").single()
    return dict(r)
