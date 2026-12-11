"""Load new files from data/incoming into Postgres, then rebuild the clean tables.

    python -m pipeline.ingest

Reads DATABASE_URL from the environment or from .env.

- Each new file loads in its own transaction. A file that fails is rolled back, its error
  is recorded, and it isn't marked as loaded, so the next run tries it again. The other
  files still load.
- The clean tables are then rebuilt from every raw line in one transaction, so a failed
  rebuild leaves the last good tables in place.
- Every run gets a row in run_log before it does anything else, so a failed run is
  recorded too.
- Missing files: a day with no loaded file, between the first daily file and the latest,
  is listed in run_log and the summary. Late files: a file older than one already loaded
  is noted. It loads like any other, and the rebuild recomputes the days it covers.

It prints a data-quality summary, and in GitHub Actions it also writes the summary to the
run's page. If a file or the rebuild failed, it exits with an error, so the run turns red.
"""
import contextlib
import hashlib
import io
import os
import re
from pathlib import Path

import pandas as pd
import psycopg
from dotenv import load_dotenv

from pipeline.clean import clean, read_raw

ROOT = Path(__file__).resolve().parents[1]
INCOMING = ROOT / "data" / "incoming"
MACHINE_LIST = ROOT / "data" / "machine_list.csv"
# schema.sql holds the tables kept across runs, then the clean layer that every run rebuilds.
KEPT_DDL, CLEAN_DDL = re.split(r"^-- Clean layer.*$", Path(__file__).with_name("schema.sql").read_text(),
                               maxsplit=1, flags=re.M)
CLEAN_TABLES = ["machines", "readings", "machine_daily", "driver_daily", "rejected_rows",
                "file_quality"]  # FK order


def copy_df(cur, table, df):
    buf = io.StringIO()
    df.to_csv(buf, index=False, header=False)  # empty field -> NULL
    with cur.copy(f"copy {table} ({', '.join(df.columns)}) from stdin (format csv)") as cp:
        cp.write(buf.getvalue())


def markdown_table(df):
    rows = [list(df.columns), ["---"] * df.shape[1], *df.astype(str).values.tolist()]
    return "\n".join("| " + " | ".join(row) + " |" for row in rows)


def summary(notes, tables):
    """What the run loaded, data quality per file, and machines that don't match machine_list.csv."""
    q = tables["file_quality"]
    q = pd.concat([q, q.sum(numeric_only=True).to_frame().T.assign(source_file="total")])
    reasons = tables["rejected_rows"].reason
    other = reasons[~reasons.str.startswith("duplicate of")].value_counts()
    m = tables["machines"]
    d = tables["machine_daily"].merge(m, on="ref_no", suffixes=("", "_assigned"))
    machines = {
        "Not in machine_list.csv": m.ref_no[~m.in_machine_list],
        "Listed but never reported": m.ref_no[~m.ref_no.isin(tables["readings"].ref_no)],
        "Reported away from its assigned branch": d.ref_no[d.branch != d.branch_assigned],
    }
    return "\n\n".join([
        "## Pipeline run",
        "\n".join(f"- {note}" for note in notes),
        "### Data quality by file",
        markdown_table(q),
        "Rejected for other reasons: " + (", ".join(f"{n} {reason}" for reason, n in other.items()) or "none"),
        *(f"{label}: {', '.join(sorted(set(refs))) or 'none'}" for label, refs in machines.items()),
    ])


def file_day(name):
    """The date a daily file is named for (YYYY-MM-DD_...), or None."""
    day = pd.to_datetime(name[:10], format="%Y-%m-%d", errors="coerce")
    return None if pd.isna(day) else day.date()


def missing_days(file_names):
    """Days with no file, between the first daily file and the latest one."""
    days = {day for day in map(file_day, file_names) if day}
    return [d.date() for d in pd.date_range(min(days), max(days)) if d.date() not in days] if days else []


def load_file(conn, path, sha):
    """One file's lines into raw_telemetry, and the file into ingest_log: all or nothing."""
    rows = pd.DataFrame(read_raw(path))
    with conn.transaction(), conn.cursor() as cur:
        # A re-sent file with the same name replaces the earlier copy.
        cur.execute("delete from raw_telemetry where source_file = %s", (path.name,))
        copy_df(cur, "raw_telemetry", rows)
        cur.execute("insert into ingest_log (sha256, file_name, raw_rows) values (%s, %s, %s)",
                    (sha, path.name, len(rows)))
    return len(rows)


def rebuild(conn):
    """Drop and rebuild the clean tables from every raw line, in one transaction."""
    with conn.transaction(), conn.cursor() as cur:
        cur.execute(CLEAN_DDL)
        cur.execute("select * from raw_telemetry order by source_file, source_line")
        raw = pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])
        tables = clean(raw, pd.read_csv(MACHINE_LIST, dtype=str))
        for name in CLEAN_TABLES:
            copy_df(cur, name, tables[name])
    return raw, tables


def run(conn, incoming=INCOMING):
    """One pipeline run on an autocommit connection. Returns its status, notes and clean tables."""
    conn.execute(KEPT_DDL)
    run_id = conn.execute("insert into run_log default values returning run_id").fetchone()[0]
    loaded, skipped, failed, missing, notes = 0, 0, [], [], []

    def finish(status, error=None):
        errors = failed + [error] if error else failed
        conn.execute("""update run_log set finished_at = now(), status = %s, files_loaded = %s, files_skipped = %s,
                        files_failed = %s, missing_files = %s, error = %s where run_id = %s""",
                     (status, loaded, skipped, len(failed), missing, "\n".join(errors) or None, run_id))

    try:
        done = dict(conn.execute("select sha256, file_name from ingest_log").fetchall())
        latest = max(filter(None, map(file_day, done.values())), default=None)
        for path in sorted(incoming.glob("*.csv")):
            try:
                sha = hashlib.sha256(path.read_bytes()).hexdigest()
                if sha in done:
                    skipped += 1
                    continue
                day = file_day(path.name)
                late = (f" (late: the {latest} file came first; the days it covers are rebuilt)"
                        if day and latest and day < latest else "")
                notes.append(f"loaded {path.name}: {load_file(conn, path, sha)} lines{late}")
                loaded += 1
            except Exception as e:  # rolled back: this file only
                failed.append(f"{path.name}: {type(e).__name__}: {e}")
                notes.append(f"FAILED {failed[-1]} (rolled back; the next run tries it again)")
        notes.append(f"skipped {skipped} files already loaded")
        missing = missing_days(name for (name,) in conn.execute("select file_name from ingest_log"))
        notes.append("missing daily files: " + (", ".join(map(str, missing)) or "none"))
        raw, tables = rebuild(conn)
        notes.append(f"raw {len(raw)} -> " + ", ".join(f"{n} {len(tables[n])}" for n in CLEAN_TABLES))
    except Exception as e:
        with contextlib.suppress(psycopg.Error):  # a lost connection can't record its own end
            finish("failed", f"{type(e).__name__}: {e}")
        raise
    status = "partial" if failed else "succeeded"
    finish(status)
    return status, notes, tables


def main():
    load_dotenv(ROOT / ".env")
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is not set: put it in .env, or in the repo's Actions secrets.")
    with psycopg.connect(url, autocommit=True) as conn:
        status, notes, tables = run(conn)
    report = summary(notes, tables)
    print(report)
    if step_summary := os.environ.get("GITHUB_STEP_SUMMARY"):
        with open(step_summary, "a", encoding="utf-8") as f:
            f.write(report + "\n")
    if status != "succeeded":
        raise SystemExit("Some files failed to load: see FAILED above. The other files loaded.")


if __name__ == "__main__":
    main()
