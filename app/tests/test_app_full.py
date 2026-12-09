from pathlib import Path

import pytest
import streamlit as st
from sqlalchemy import create_engine, text
from streamlit.testing.v1 import AppTest

APP_PATH = str(Path(__file__).resolve().parent.parent / "app.py")

DDL = """
CREATE TABLE dim_occupation (occupation_key INTEGER PRIMARY KEY, onet_code TEXT, soc_code TEXT, title TEXT,
  major_group TEXT, major_group_name TEXT, observed_exposure REAL, exposure_tier TEXT);
CREATE TABLE dim_skill (skill_key INTEGER PRIMARY KEY, element_id TEXT, element_name TEXT, skill_type TEXT);
CREATE TABLE dim_state (state_key INTEGER PRIMARY KEY, state_code TEXT);
CREATE TABLE dim_month (month_key INTEGER PRIMARY KEY, month TEXT, year INTEGER, month_num INTEGER,
  quarter INTEGER, year_month_label TEXT);
CREATE TABLE fact_occupation_skill (occupation_key INTEGER, skill_key INTEGER, importance REAL, skill_level REAL);
CREATE TABLE fact_task_ai (occupation_key INTEGER, task_id INTEGER, automation_share REAL,
  augmentation_share REAL, penetration REAL);
CREATE TABLE fact_layoff (state_key INTEGER, month_key INTEGER, workers_affected REAL);
CREATE TABLE gold_group_summary (major_group TEXT, major_group_name TEXT, occupations_with_exposure INTEGER,
  avg_exposure REAL, tasks_with_data INTEGER, avg_automation REAL, avg_augmentation REAL);
CREATE TABLE rejected_record (source TEXT, table_name TEXT, reason TEXT);
INSERT INTO dim_occupation VALUES (1,'15-1252.00','15-1252','Software Developers','15','Computer',0.7,'High'),
  (2,'47-2061.00','47-2061','Construction Laborers','47','Construction',0.05,'Low');
INSERT INTO dim_skill VALUES (1,'2.A.1.a','Reading Comprehension','essential');
INSERT INTO dim_state VALUES (1,'CA'),(2,'NY');
INSERT INTO dim_month VALUES (202401,'2024-01-01',2024,1,1,'2024-01'),(202501,'2025-01-01',2025,1,1,'2025-01'),
  (202506,'2025-06-01',2025,6,2,'2025-06');
INSERT INTO fact_occupation_skill VALUES (1,1,4.0,4.0),(2,1,3.0,3.0);
INSERT INTO fact_layoff VALUES (1,202401,100),(1,202501,150),(2,202501,80),(2,202506,20);
INSERT INTO gold_group_summary VALUES ('15','Computer',1,0.7,5,0.3,0.4),('47','Construction',1,0.05,2,0.1,0.1);
INSERT INTO rejected_record VALUES ('warn','layoff_state_month','scope_state_incomplete');
"""


@pytest.fixture(autouse=True)
def clear_caches():
    st.cache_data.clear()
    st.cache_resource.clear()
    yield
    st.cache_data.clear()
    st.cache_resource.clear()


@pytest.fixture
def sqlite_db(tmp_path, monkeypatch):
    url = f"sqlite:///{tmp_path / 'gold.db'}"
    eng = create_engine(url)
    with eng.begin() as conn:
        for stmt in DDL.split(";"):
            if stmt.strip():
                conn.execute(text(stmt))
    monkeypatch.setenv("DATABASE_URL", url)
    return url


def test_app_renders_title_without_database(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    monkeypatch.delenv("DB_HOST", raising=False)
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception
    assert at.title[0].value == "CareerSignal"
    assert len(at.error) == 1  # friendly error, no crash


def test_layoffs_page_reads_data(sqlite_db):
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    assert not at.exception
    assert not at.error
    assert any("Layoffs by state" in h.value for h in at.header)


def test_exposure_page_reads_data(sqlite_db):
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.sidebar.radio[0].set_value("Exposure by group").run()
    assert not at.exception
    assert not at.error


def test_health_page_shows_row_counts(sqlite_db):
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.sidebar.radio[0].set_value("Health").run()
    assert not at.exception
    counts = at.dataframe[0].value
    assert counts.loc[counts["tbl"] == "fact_layoff", "n"].iloc[0] == 4


def test_pivot_page_degrades_without_neo4j(sqlite_db, monkeypatch):
    for k in ("NEO4J_URI", "NEO4J_USER", "NEO4J_PASSWORD"):
        monkeypatch.delenv(k, raising=False)
    at = AppTest.from_file(APP_PATH, default_timeout=30).run()
    at.sidebar.radio[0].set_value("Career pivot").run()
    assert not at.exception
    assert len(at.error) == 1
