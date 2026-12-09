import time

import pandas as pd
import streamlit as st

import db

st.set_page_config(page_title="CareerSignal", page_icon=":bar_chart:", layout="wide")
st.title("CareerSignal")
st.caption("AI exposure, skills and layoffs for new grads. "
           "O*NET 31.0 + Anthropic Economic Index + state WARN notices.")
q = db.run_query

# ---------------------------------------------------------------- SQL
SQL_STATE_YEAR = """
WITH yearly AS (
  SELECT s.state_code, m.year, SUM(f.workers_affected) AS total
  FROM fact_layoff f
  JOIN dim_state s ON s.state_key = f.state_key
  JOIN dim_month m ON m.month_key = f.month_key
  GROUP BY s.state_code, m.year
)
SELECT state_code, year, total,
       LAG(total) OVER (PARTITION BY state_code ORDER BY year) AS prev_total,
       ROUND(100.0 * (total - LAG(total) OVER (PARTITION BY state_code ORDER BY year))
             / NULLIF(LAG(total) OVER (PARTITION BY state_code ORDER BY year), 0), 1) AS yoy_pct
FROM yearly
"""
SQL_MONTHLY = """
SELECT m.month, SUM(f.workers_affected) AS total
FROM fact_layoff f JOIN dim_month m ON m.month_key = f.month_key
GROUP BY m.month ORDER BY m.month
"""
SQL_GROUPS = """
SELECT major_group_name, occupations_with_exposure, avg_exposure,
       tasks_with_data, avg_automation, avg_augmentation
FROM gold_group_summary ORDER BY avg_exposure DESC
"""
SQL_OCC = """
SELECT onet_code, title, major_group_name, observed_exposure, exposure_tier
FROM dim_occupation ORDER BY title
"""
SQL_SKILLS = "SELECT skill_key, element_name FROM dim_skill ORDER BY element_name"
SQL_SKILL_TOP = """
SELECT o.title, o.major_group_name, f.importance, f.skill_level
FROM fact_occupation_skill f
JOIN dim_occupation o ON o.occupation_key = f.occupation_key
WHERE f.skill_key = :skill_key
ORDER BY f.importance DESC
LIMIT 10
"""
SQL_OCC_SKILLS = """
SELECT s.element_name AS skill, f.importance, f.skill_level
FROM fact_occupation_skill f
JOIN dim_skill s ON s.skill_key = f.skill_key
JOIN dim_occupation o ON o.occupation_key = f.occupation_key
WHERE o.onet_code = :code
ORDER BY f.importance DESC LIMIT 8
"""
SQL_COUNTS = """
SELECT 'dim_occupation' AS tbl, COUNT(*) AS n FROM dim_occupation
UNION ALL SELECT 'dim_skill', COUNT(*) FROM dim_skill
UNION ALL SELECT 'dim_state', COUNT(*) FROM dim_state
UNION ALL SELECT 'dim_month', COUNT(*) FROM dim_month
UNION ALL SELECT 'fact_occupation_skill', COUNT(*) FROM fact_occupation_skill
UNION ALL SELECT 'fact_task_ai', COUNT(*) FROM fact_task_ai
UNION ALL SELECT 'fact_layoff', COUNT(*) FROM fact_layoff
UNION ALL SELECT 'gold_group_summary', COUNT(*) FROM gold_group_summary
"""
SQL_REJECTS = """
SELECT source, table_name, reason, COUNT(*) AS n
FROM rejected_record GROUP BY source, table_name, reason ORDER BY n DESC
"""


# ---------------------------------------------------------------- pages
def page_layoffs():
    st.header("Layoffs by state")
    st.caption("WARN notices, one row per state and month (workers affected). "
               "State-level only: WARN has no occupation field, so it cannot be joined to exposure.")
    monthly = q("layoffs_monthly", SQL_MONTHLY)
    monthly["month"] = pd.to_datetime(monthly["month"])
    last = monthly["month"].max()
    partial_year = int(last.year) if last.month < 12 else None
    st.subheader("All states, by month")
    st.line_chart(monthly.set_index("month")["total"])

    sy = q("layoffs_state_year", SQL_STATE_YEAR)
    years = sorted(int(y) for y in sy["year"].unique())
    default = years[-2] if partial_year and len(years) > 1 else years[-1]
    c1, c2 = st.columns(2)
    year = c1.selectbox("Year", years, index=years.index(default))
    top_n = c2.slider("Top N states", 5, 20, 10)
    if year == partial_year:
        st.warning(f"{year} is partial (data through {last:%Y-%m}); year-over-year is not comparable.")
    cur = sy[sy["year"] == year].sort_values("total", ascending=False).head(top_n)
    st.subheader(f"Top {top_n} states in {year}")
    st.bar_chart(cur.set_index("state_code")["total"])
    st.dataframe(cur.rename(columns={"total": "workers_affected", "prev_total": "prior_year", "yoy_pct": "yoy_%"}),
                 hide_index=True, use_container_width=True)

    st.subheader("Compare states over time")
    states = sorted(sy["state_code"].unique())
    pick = st.multiselect("States", states, default=[s for s in ["CA", "NY", "TX"] if s in states])
    if pick:
        wide = sy[sy["state_code"].isin(pick)].pivot(index="year", columns="state_code", values="total")
        st.line_chart(wide)


def page_exposure():
    st.header("AI exposure by occupation group")
    st.caption("Observed exposure = Anthropic Economic Index. Automation share = directive + feedback-loop usage; "
               "augmentation share = iteration + validation + learning (our interpretation).")
    g = q("group_summary", SQL_GROUPS).dropna(subset=["avg_exposure"])
    st.subheader("Average exposure")
    st.bar_chart(g.set_index("major_group_name")["avg_exposure"])
    st.subheader("Automation vs augmentation")
    st.bar_chart(g.dropna(subset=["avg_automation"]).set_index("major_group_name")[["avg_automation", "avg_augmentation"]])

    st.subheader("Browse occupations")
    occ = q("occupations", SQL_OCC)
    c1, c2 = st.columns(2)
    tier = c1.multiselect("Exposure tier", ["High", "Medium", "Low", "Unknown"], default=["High"])
    groups = c2.multiselect("Occupation group", sorted(occ["major_group_name"].unique()))
    view = occ[occ["exposure_tier"].isin(tier)]
    if groups:
        view = view[view["major_group_name"].isin(groups)]
    st.dataframe(view.drop(columns="onet_code").sort_values("observed_exposure", ascending=False),
                 hide_index=True, use_container_width=True)

    st.subheader("Which occupations need a skill most?")
    sk = q("skills", SQL_SKILLS)
    name = st.selectbox("Skill", sk["element_name"])
    key = int(sk.loc[sk["element_name"] == name, "skill_key"].iloc[0])
    st.caption("Served by composite index idx_fos_skill_imp (skill_key, importance).")
    st.dataframe(q("skill_top", SQL_SKILL_TOP, {"skill_key": key}), hide_index=True, use_container_width=True)


def page_pivot():
    st.header("Career pivot")
    st.caption("From your target occupation, find lower-AI-exposure occupations that share your most important "
               "skills, and the skills you would still need. MySQL picks the occupation; Neo4j traverses the skill graph.")
    occ = q("occupations", SQL_OCC)
    occ = occ[occ["observed_exposure"].notna()]
    labels = dict(zip(occ["onet_code"], occ["title"] + "  (" + occ["observed_exposure"].round(2).astype(str) + ")"))
    code = st.selectbox("Occupation (observed exposure)", list(labels), format_func=labels.get)
    c1, c2 = st.columns(2)
    min_imp = c1.slider("Minimum skill importance", 2.5, 4.5, 3.5, 0.1)
    k = c2.slider("Results", 5, 20, 10)

    row = occ[occ["onet_code"] == code].iloc[0]
    st.metric("Current exposure", f"{row['observed_exposure']:.2f}", help=f"Tier: {row['exposure_tier']}")
    st.write("Top skills for this occupation")
    st.dataframe(q("occ_skills", SQL_OCC_SKILLS, {"code": code}), hide_index=True, use_container_width=True)

    rows = db.run_pivot(code, float(min_imp), int(k))
    if not rows:
        st.info("No lower-exposure occupation shares skills at this importance level. Try lowering the minimum.")
        return
    out = pd.DataFrame(rows)
    out["shared"] = out["shared"].map(lambda x: ", ".join(x))
    out["skills_to_learn"] = out["skills_to_learn"].map(lambda x: ", ".join(x) if x else "-")
    out = out.rename(columns={"n_shared": "shared_skills", "shared": "shared_skill_names"})
    st.subheader("Lower-exposure alternatives")
    st.dataframe(out.drop(columns="onet_code"), hide_index=True, use_container_width=True)


def page_health():
    st.header("Data and system health")
    st.caption(f"Build: {db.APP_VERSION}")
    t0 = time.perf_counter()
    counts = q("row_counts", SQL_COUNTS)
    st.metric("MySQL (RDS) query latency", f"{(time.perf_counter() - t0) * 1000:.0f} ms (cached after first call)")
    st.subheader("Gold table row counts")
    st.dataframe(counts, hide_index=True, use_container_width=True)
    try:
        st.subheader("Rejected records (data quality)")
        st.dataframe(q("rejects", SQL_REJECTS), hide_index=True, use_container_width=True)
    except Exception:
        st.info("rejected_record table not available.")
    st.subheader("Neo4j graph")
    try:
        st.json(db.neo4j_counts())
    except Exception as e:
        st.warning(f"Neo4j unavailable: {e}")


PAGES = {
    "Layoffs by state": page_layoffs,
    "Exposure by group": page_exposure,
    "Career pivot": page_pivot,
    "Health": page_health,
}

choice = st.sidebar.radio("Page", list(PAGES))
db.event("page_view", page=choice)
try:
    PAGES[choice]()
except Exception as e:
    db.log.exception("page_error", extra={"fields": {"page": choice}})
    st.error(f"This page could not load its data right now: {e}")
