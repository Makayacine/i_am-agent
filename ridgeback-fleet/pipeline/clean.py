"""Cleaning rules for the Ridgeback telemetry files.

read_raw() turns one delivered file into text rows and judges nothing.
clean() turns all raw rows into the clean tables. Every raw row either becomes
a reading or lands in rejected_rows with a reason.
"""
import csv
import re
from pathlib import Path

import numpy as np
import pandas as pd

RAW_COLUMNS = ["date_and_time", "ref_no", "branch_name", "tx_flag",
               "run_hours", "driver_name", "driver_surname"]
# Header names reduced to lowercase letters. The 2026-09-13 file renamed and
# reordered its columns ("Branch Name", "Ref No"), so match on letters only.
HEADERS = {"dateandtime": "date_and_time", "refno": "ref_no", "branchname": "branch_name",
           "txflagstrings": "tx_flag", "runhours": "run_hours",
           "drivername": "driver_name", "driversurname": "driver_surname"}

SAFETY_EVENTS = ["Impact", "Harsh Braking", "Harsh Acceleration", "Speeding", "Excess Idle"]
ROUTINE_UPDATE = "Unit (Time/GPS) Update Level"  # every 30 min while on; not an event
EVENT_TYPES = set(SAFETY_EVENTS) | {"Power Up", "Driver Change", ROUTINE_UPDATE}
TYPE_BY_PREFIX = {"FBA": "Forklift", "R": "Reach Truck", "P": "PPT"}
RESET_DROP = 3600  # seconds; a bigger fall below the running max is a counter reset
GAP_RISE = 3600  # seconds; a bigger rise from one day to a later one means readings are missing between
KEY = ["ref_no", "recorded_at", "event_type"]


def letters(s):
    return re.sub(r"[^a-z]", "", str(s).lower())


def read_raw(path):
    """Every line after the header, as text under RAW_COLUMNS, with its file and line number."""
    path = Path(path)
    with path.open(newline="", encoding="utf-8-sig") as f:
        reader = csv.reader(f)
        names = next(reader)
        unknown = [n for n in names if letters(n) not in HEADERS]
        if unknown:
            raise ValueError(f"{path.name}: unknown columns {unknown}")
        header = [HEADERS[letters(n)] for n in names]
        rows = []
        for fields in reader:
            row = dict.fromkeys(RAW_COLUMNS)  # a short line leaves the rest as None
            row.update(zip(header, fields))
            row.update(source_file=path.name, source_line=reader.line_num, n_fields=len(fields))
            rows.append(row)
    return rows


def run_increments(counter, days):
    """Seconds run since the previous reading, from a cumulative counter and the readings' days, in time order.

    A reading at or above the running max adds the difference. A small dip below it is
    a stale reading (shift-change rows) and adds 0. A drop of more than RESET_DROP is a
    counter reset: it adds 0, because the run time across the reset is unknown, and the
    count carries on from the new value. A rise of more than GAP_RISE from one day to a
    later one also adds 0: the readings in between are missing (a daily file hasn't
    arrived), so that run time can't be put on a day. It isn't added to the next day;
    the missing file fills it in when it arrives.
    """
    seconds, resets, top, last_day = [], [], None, None
    for value, day in zip(counter, days):
        reset = top is not None and top - value > RESET_DROP
        gap = top is not None and day != last_day and value - top > GAP_RISE
        seconds.append(0 if top is None or reset or gap else max(value - top, 0))
        resets.append(reset)
        top = value if top is None or reset else max(top, value)
        last_day = day
    return seconds, resets


def tidy(s):
    """Trim, collapse inner spaces, ALL CAPS -> Title Case, blank -> missing."""
    s = s.str.strip().str.replace(r"\s+", " ", regex=True)
    s = s.where(~s.str.isupper().fillna(False), s.str.title())
    return s.mask(s == "")


def parse_times(s):
    iso = pd.to_datetime(s, format="ISO8601", errors="coerce")
    day_first = pd.to_datetime(s, format="%d/%m/%Y %H:%M:%S", errors="coerce")  # 2026-09-11 file
    return iso.fillna(day_first)


def clean(raw, machine_list):
    """raw: rows from read_raw(), in delivery order. machine_list: data/machine_list.csv as text."""
    df = raw.sort_values(["source_file", "source_line"]).reset_index(drop=True)
    df["recorded_at"] = parse_times(df.date_and_time.str.strip())
    df["event_type"] = tidy(df.tx_flag)
    df["counter_seconds"] = pd.to_numeric(df.run_hours, errors="coerce")
    df["ref_no"] = df.ref_no.str.strip().str.upper().mask(lambda s: s == "")

    reason = np.select(
        [df.n_fields != len(RAW_COLUMNS),
         df.date_and_time.map(letters) == "dateandtime",
         df.recorded_at.isna(),
         ~df.event_type.isin(EVENT_TYPES),
         ~(df.counter_seconds >= 0) | (df.counter_seconds % 1 != 0),
         df.ref_no.isna()],
        ["wrong number of fields (truncated line)",
         "repeated header line",
         "unreadable DateAndTime",
         "unknown TxFlagStrings",
         "RunHours is not a whole number",
         "missing RefNo."],
        default="")
    valid = df[reason == ""].copy()
    first = valid.groupby(KEY)[["source_file", "source_line"]].transform("first")
    dup = valid.duplicated(KEY)
    rejected = pd.concat([
        df.loc[reason != "", ["source_file", "source_line"]].assign(reason=reason[reason != ""]),
        valid.loc[dup, ["source_file", "source_line"]].assign(
            reason="duplicate of " + first.source_file[dup] + " line " + first.source_line[dup].astype(str)),
    ], ignore_index=True)

    r = valid[~dup].sort_values(["ref_no", "recorded_at", "source_file", "source_line"]).reset_index(drop=True)
    r["counter_seconds"] = r.counter_seconds.astype("int64")
    r["branch"] = tidy(r.branch_name).str.replace(r"^Ridgeback ", "", regex=True, case=False)
    r["driver"] = (tidy(r.driver_name) + " " + tidy(r.driver_surname))
    # A blank driver after someone logged on is the driver from this power-up's last Driver Change.
    session = (r.event_type == "Power Up").groupby(r.ref_no).cumsum()
    logged_on = r.driver.where(r.event_type == "Driver Change").groupby([r.ref_no, session]).ffill()
    r["driver"] = r.driver.fillna(logged_on)
    parts = [run_increments(g.counter_seconds.tolist(), g.recorded_at.dt.date.tolist())
             for _, g in r.groupby("ref_no", sort=False)]
    r["run_seconds"] = [x for seconds, _ in parts for x in seconds]
    r["counter_reset"] = [x for _, resets in parts for x in resets]
    r["is_event"] = r.event_type != ROUTINE_UPDATE
    r["is_safety_event"] = r.event_type.isin(SAFETY_EVENTS)
    readings = r[["ref_no", "recorded_at", "event_type", "branch", "driver", "counter_seconds",
                  "run_seconds", "counter_reset", "is_event", "is_safety_event",
                  "source_file", "source_line"]]

    r["day"] = r.recorded_at.dt.date
    daily = r.groupby(["ref_no", "day"]).agg(
        branch=("branch", lambda b: b.mode()[0]),
        run_hours=("run_seconds", lambda s: round(s.sum() / 3600, 2)),
        counter_reset=("counter_reset", "any"),
        first_reading=("recorded_at", "min"),
        last_reading=("recorded_at", "max"),
    ).join(safety_counts(r, ["ref_no", "day"])).reset_index()

    # Run time between two readings belongs to whoever was logged on at the earlier one, so the
    # stretch before a shift-change Power Up goes to the outgoing driver. Events stay with the
    # driver named on their row, which keeps stale shift-change rows with the outgoing driver.
    r["run_driver"] = logged_on.fillna(r.driver).groupby(r.ref_no).shift()
    hours = r.groupby(["day", "run_driver", "ref_no"]).run_seconds.sum().rename_axis(["day", "driver", "ref_no"])
    driver_daily = pd.concat([hours.div(3600).round(2).rename("run_hours"),
                              safety_counts(r.dropna(subset=["driver"]), ["day", "driver", "ref_no"])],
                             axis=1).fillna(0).reset_index()
    driver_daily = driver_daily.astype({c: "int64" for c in driver_daily.columns[4:]})

    listed = pd.DataFrame({
        "ref_no": machine_list["RefNo."].str.strip().str.upper(),
        "branch": tidy(machine_list["BranchName"]),
        "machine_type": machine_list["MachineType"].str.strip(),  # not tidy(): PPT is an acronym
        "in_machine_list": True,
    })
    seen = r[~r.ref_no.isin(listed.ref_no)].groupby("ref_no").branch.agg(lambda b: b.mode()[0])
    unlisted = pd.DataFrame({
        "ref_no": seen.index,
        "branch": seen.values,
        "machine_type": [next((t for p, t in TYPE_BY_PREFIX.items() if ref.startswith(p)), "Unknown")
                         for ref in seen.index],
        "in_machine_list": False,
    })
    machines = pd.concat([listed, unlisted], ignore_index=True)

    return {"machines": machines, "readings": readings, "machine_daily": daily,
            "driver_daily": driver_daily, "rejected_rows": rejected,
            "file_quality": file_quality(raw, readings, rejected)}


def file_quality(raw, readings, rejected):
    """One row per delivered file: lines in, readings kept, lines rejected, and faults repaired."""
    r = readings.merge(raw[["source_file", "source_line", "driver_name", "driver_surname"]],
                       on=["source_file", "source_line"])
    blank = r.driver_name.fillna("").str.strip().eq("") | r.driver_surname.fillna("").str.strip().eq("")
    covers = pd.to_datetime(r.source_file.str[:10], errors="coerce") - pd.Timedelta(days=1)  # the day before delivery
    dup = rejected.reason.str.startswith("duplicate of")
    return pd.DataFrame({
        "lines": raw.source_file.value_counts(),
        "readings": r.source_file.value_counts(),
        "duplicates": dup.groupby(rejected.source_file).sum(),
        "rejected": (~dup).groupby(rejected.source_file).sum(),
        "late_rows": (r.recorded_at < covers).groupby(r.source_file).sum(),
        "day_first_dates": raw.date_and_time.str.match(r"\s*\d\d/\d\d/\d{4} ", na=False)
                              .groupby(raw.source_file).sum(),
        "drivers_filled": (blank & r.driver.notna()).groupby(r.source_file).sum(),
        "counter_resets": r.counter_reset.groupby(r.source_file).sum(),
    }).fillna(0).astype("int64").rename_axis("source_file").reset_index()


def safety_counts(r, keys):
    """Safety events per type, plus their total, for each group of keys."""
    counts = (pd.crosstab([r[k] for k in keys], r.event_type)
              .reindex(columns=SAFETY_EVENTS, fill_value=0))
    counts.columns = [c.lower().replace(" ", "_") for c in counts.columns]
    return counts.assign(safety_events=counts.sum(axis=1))
