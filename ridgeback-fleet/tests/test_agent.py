"""The guards on the chat's SQL tool, run against the real database as app_reader.

Needs the app's packages (app/requirements.txt) and READONLY_DATABASE_URL, from the
environment or .env. The pipeline's CI run has neither, so it skips this file.
"""
import os
from pathlib import Path

import pytest
from dotenv import load_dotenv

pytest.importorskip("langchain")
load_dotenv(Path(__file__).resolve().parents[1] / ".env")
if not os.environ.get("READONLY_DATABASE_URL"):
    pytest.skip("READONLY_DATABASE_URL is not set", allow_module_level=True)

from app.agent import MAX_ROWS, run_sql  # noqa: E402


def test_a_select_works():
    assert run_sql("select count(*) as machines from machines;") == "machines\n31\n"


@pytest.mark.parametrize("query", [
    "delete from readings",
    "update machines set branch = 'Airport'",
    "create table t as select 1",
    "with d as (delete from readings returning *) select count(*) from d",
])
def test_writes_are_refused(query):
    assert run_sql(query).startswith("error:")


def test_a_second_statement_is_refused():
    assert run_sql("select 1; delete from readings").startswith("error:")


def test_a_long_query_is_stopped_after_5_seconds():
    assert "statement timeout" in run_sql("select pg_sleep(7)")


def test_rows_stop_at_the_cap():
    lines = run_sql("select generate_series(1, 500) as n").splitlines()
    assert len(lines) == 1 + MAX_ROWS + 1  # header, the capped rows, then a note to the model
    assert lines[-1] == f"(stopped at {MAX_ROWS} rows: aggregate or filter instead)"
