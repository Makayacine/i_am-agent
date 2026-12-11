"""How the pipeline handles broken files and failed runs, against a throwaway Postgres database.

Needs TEST_DATABASE_URL: a database these tests may write to, never the production one.
Each test works in a schema of its own and drops it afterwards. The test files are
written to a temporary folder, never to data/incoming, which the real pipeline reads.
"""
import os
import shutil
import uuid
from datetime import date
from pathlib import Path

import psycopg
import pytest

from pipeline import ingest

URL = os.environ.get("TEST_DATABASE_URL")
if not URL:
    pytest.skip("TEST_DATABASE_URL is not set", allow_module_level=True)

INCOMING = Path(__file__).resolve().parents[1] / "data" / "incoming"
FILE = "2026-09-{:02}_DailyTelemetryData.csv".format


@pytest.fixture
def conn():
    schema = f"test_{uuid.uuid4().hex[:12]}"
    with psycopg.connect(URL, autocommit=True) as c:
        c.execute(f"create schema {schema}")
        c.execute(f"set search_path to {schema}")  # only this schema: nothing else can be touched
        yield c
        c.execute(f"drop schema {schema} cascade")


def deliver(folder, *days):
    for day in days:
        shutil.copy(INCOMING / FILE(day), folder / FILE(day))


def last_run(conn):
    return conn.execute("""select status, files_loaded, files_skipped, files_failed, error, finished_at
                           from run_log order by run_id desc limit 1""").fetchone()


def count(conn, table):
    return conn.execute(f"select count(*) from {table}").fetchone()[0]


def test_a_broken_file_is_rolled_back_logged_and_retried_and_the_good_one_still_loads(conn, tmp_path):
    deliver(tmp_path, 14)
    (tmp_path / FILE(15)).write_text("DateAndTime,RefNo.,Colour\n2026-09-14T06:00:00,R94267,red\n")

    assert ingest.run(conn, tmp_path)[0] == "partial"
    status, loaded, skipped, failed, error, finished = last_run(conn)
    assert (status, loaded, skipped, failed) == ("partial", 1, 0, 1)
    assert error == f"{FILE(15)}: ValueError: {FILE(15)}: unknown columns ['Colour']" and finished
    assert conn.execute("select file_name from ingest_log").fetchall() == [(FILE(14),)]
    assert conn.execute("select distinct source_file from raw_telemetry").fetchall() == [(FILE(14),)]
    assert count(conn, "readings") == 107  # the good file's readings were rebuilt

    # Not marked as loaded, so the next run tries it again.
    ingest.run(conn, tmp_path)
    assert last_run(conn)[:4] == ("partial", 0, 1, 1)

    # A corrected copy with the same name loads.
    (tmp_path / FILE(15)).write_text("DateAndTime,RefNo.,BranchName,TxFlagStrings,RunHours,DriverName,DriverSurname\n"
                                     "2026-09-14T06:00:00,R94267,Ridgeback Harbour,Power Up,1000,,\n")
    assert ingest.run(conn, tmp_path)[0] == "succeeded"
    assert last_run(conn)[:5] == ("succeeded", 1, 1, 0, None)
    assert count(conn, "readings") == 108


def test_a_missing_file_is_reported_and_fills_in_when_it_arrives_late(conn, tmp_path):
    def hours():
        return dict(conn.execute("select day, sum(run_hours) from machine_daily group by day").fetchall())

    deliver(tmp_path, 12, 14)  # the 2026-09-13 file, which holds 12 September, hasn't come
    ingest.run(conn, tmp_path)
    assert conn.execute("select missing_files from run_log").fetchone()[0] == [date(2026, 9, 13)]
    before = hours()
    assert date(2026, 9, 12) not in before

    deliver(tmp_path, 13)
    status, notes, _ = ingest.run(conn, tmp_path)
    assert status == "succeeded"
    assert f"loaded {FILE(13)}: 397 lines (late: the 2026-09-14 file came first; the days it covers are rebuilt)" in notes
    assert last_run(conn)[:4] == ("succeeded", 1, 2, 0)
    assert conn.execute("select missing_files from run_log order by run_id desc limit 1").fetchone()[0] == []
    after = hours()
    assert after[date(2026, 9, 12)] > 0
    assert before[date(2026, 9, 13)] == after[date(2026, 9, 13)]  # the next day's hours were right all along


def test_a_failed_run_is_logged_and_the_last_good_tables_stay(conn, tmp_path, monkeypatch):
    deliver(tmp_path, 14)
    ingest.run(conn, tmp_path)
    deliver(tmp_path, 13)

    def broken_clean(*args):
        raise RuntimeError("a cleaning rule crashed")
    monkeypatch.setattr(ingest, "clean", broken_clean)
    with pytest.raises(RuntimeError):
        ingest.run(conn, tmp_path)

    status, loaded, skipped, failed, error, finished = last_run(conn)
    assert (status, loaded, skipped, failed) == ("failed", 1, 1, 0)
    assert error == "RuntimeError: a cleaning rule crashed" and finished
    assert count(conn, "readings") == 107  # the rebuild rolled back: the 14 Sep file's tables stay
    assert count(conn, "run_log") == 2


def test_a_file_re_sent_under_the_same_name_replaces_the_first_copy(conn, tmp_path):
    deliver(tmp_path, 14)
    ingest.run(conn, tmp_path)
    resent = tmp_path / FILE(14)
    resent.write_bytes(b"".join(resent.read_bytes().splitlines(keepends=True)[:51]))  # header + 50 lines

    assert ingest.run(conn, tmp_path)[0] == "succeeded"
    assert last_run(conn)[:4] == ("succeeded", 1, 0, 0)
    assert conn.execute("select count(*) from ingest_log where file_name = %s", (FILE(14),)).fetchone()[0] == 2
    assert count(conn, "raw_telemetry") == 50
    assert count(conn, "readings") + count(conn, "rejected_rows") == 50
