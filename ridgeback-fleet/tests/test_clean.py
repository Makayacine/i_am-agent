"""One test per known fault in the delivered files, run against the real files."""
from datetime import date
from pathlib import Path

import pandas as pd
import pytest

from pipeline.clean import read_raw, clean, run_increments

DATA = Path(__file__).resolve().parents[1] / "data"
# The 7 files delivered with the brief. The counts below are theirs, so a later delivery doesn't break them.
DELIVERED = [DATA / "incoming" / f"2026-09-{day:02}_DailyTelemetryData.csv" for day in range(8, 15)]


@pytest.fixture(scope="module")
def raw():
    return pd.DataFrame([row for p in DELIVERED for row in read_raw(p)])


@pytest.fixture(scope="module")
def t(raw):
    return clean(raw, pd.read_csv(DATA / "machine_list.csv", dtype=str))


def reasons(t, file):
    rej = t["rejected_rows"]
    return dict(zip(rej[rej.source_file == file].source_line, rej[rej.source_file == file].reason))


def test_every_raw_line_is_a_reading_or_rejected_with_a_reason(raw, t):
    assert len(raw) == 5176
    assert len(t["readings"]) + len(t["rejected_rows"]) == len(raw)
    assert t["rejected_rows"].reason.ne("").all()


def test_renamed_and_reordered_columns_are_mapped(raw):
    sat = raw[raw.source_file == "2026-09-13_DailyTelemetryData.csv"].iloc[0]
    assert sat.ref_no == "FBA00506378449"
    assert sat.date_and_time == "2026-09-12T06:14:46"
    assert sat.branch_name.strip() == "Ridgeback  Riverside"


def test_unknown_column_fails_loudly(tmp_path):
    bad = tmp_path / "bad.csv"
    bad.write_text("DateAndTime,RefNo.,Colour\n")
    with pytest.raises(ValueError, match="Colour"):
        read_raw(bad)


def test_day_first_dates_are_read_as_day_first(t):
    r = t["readings"]
    days = r[r.source_file == "2026-09-11_DailyTelemetryData.csv"].recorded_at.dt.date
    assert set(days) == {date(2026, 9, 10)}


def test_repeated_header_and_truncated_last_line_are_rejected(t):
    got = reasons(t, "2026-09-12_DailyTelemetryData.csv")
    assert got[422] == "repeated header line"
    assert "truncated" in got[max(got)]


def test_duplicates_within_and_across_files_are_dropped(t):
    r, rej = t["readings"], t["rejected_rows"]
    dups = rej[rej.reason.str.startswith("duplicate of")]
    assert len(dups) == 81
    assert (dups.source_file != dups.reason.str.split().str[2]).sum() == 8  # re-sent next day
    assert not r.duplicated(["ref_no", "recorded_at", "event_type"]).any()


def test_late_rows_from_an_earlier_day_are_kept(t):
    r = t["readings"]
    late = r[(r.source_file == "2026-09-09_DailyTelemetryData.csv") & (r.recorded_at.dt.date == date(2026, 9, 7))]
    assert len(late) == 3
    assert set(late.ref_no) == {"FBA00506378449"}
    assert set(r.recorded_at.dt.date) == {date(2026, 9, d) for d in range(7, 14)}


def test_names_and_codes_are_normalised(t):
    r, m = t["readings"], t["machines"]
    assert set(r.branch) == {"Airport", "Harbour", "Northgate", "Riverside"}
    assert "Ashwin Daniels" in set(r.driver)
    assert not r.driver.dropna().str.isupper().any()
    assert not r.driver.dropna().str.contains("  ").any()
    assert {"P24799", "P31694"} <= set(m.ref_no)
    assert m.ref_no.str.strip().eq(m.ref_no).all()
    assert set(m.machine_type) == {"Forklift", "Reach Truck", "PPT"}  # an acronym, not a shouted name


def test_blank_drivers_after_log_on_are_filled(t):
    r = t["readings"]
    assert set(r[r.driver.isna()].event_type) == {"Power Up"}


def test_stale_shift_change_rows_keep_their_driver_but_run_time_goes_to_whoever_was_logged_on(t):
    r = t["readings"]
    shift = r[(r.ref_no == "FBA23508741476") & (r.recorded_at.dt.date == date(2026, 9, 7))].set_index("recorded_at")
    assert shift.loc["2026-09-07 14:18:10", "driver"] == "Sizwe Mthembu"  # stale Harsh Braking row
    assert shift.loc["2026-09-07 14:18:10", "run_seconds"] == 0           # its counter dipped
    dd = t["driver_daily"].set_index(["day", "driver", "ref_no"])
    assert dd.loc[(date(2026, 9, 7), "Sizwe Mthembu", "FBA23508741476"), "harsh_braking"] >= 1


def test_run_increments_ignore_small_dips_and_skip_counter_resets():
    seconds, resets = run_increments([100, 1900, 1890, 3700, 50, 1600], [date(2026, 9, 8)] * 6)
    assert seconds == [0, 1800, 0, 1800, 0, 1550]
    assert resets == [False, False, False, False, True, False]


def test_a_missing_file_leaves_its_day_empty_instead_of_moving_its_hours_to_the_next_day(raw, t):
    # The 2026-09-11 file holds 10 September. Without it, each machine's first reading on 11 September
    # would carry all of 10 September's run time.
    seconds, _ = run_increments([100, 1900, 40000, 41800], [date(2026, 9, 9)] * 2 + [date(2026, 9, 11)] * 2)
    assert seconds == [0, 1800, 0, 1800]
    without = clean(raw[raw.source_file != "2026-09-11_DailyTelemetryData.csv"],
                    pd.read_csv(DATA / "machine_list.csv", dtype=str))
    hours = without["machine_daily"].groupby("day").run_hours.sum()
    full = t["machine_daily"].groupby("day").run_hours.sum()
    assert hours.equals(full.drop(date(2026, 9, 10)))  # without the fix, 11 September had 326.7 h, not 165.7


def test_counter_resets_are_flagged_and_daily_run_hours_are_plausible(t):
    d = t["machine_daily"]
    reset_days = d[d.counter_reset]
    assert list(zip(reset_days.ref_no, reset_days.day)) == [("FBA33639374813", date(2026, 9, 8))]
    assert d.run_hours.between(2, 13).all()


def test_hours_and_events_reconcile_between_machines_and_drivers(t):
    r, md, dd = t["readings"], t["machine_daily"], t["driver_daily"]
    assert md.safety_events.sum() == dd.safety_events.sum() == r.is_safety_event.sum()
    assert md.run_hours.sum() == pytest.approx(r.run_seconds.sum() / 3600, abs=1)
    assert dd.run_hours.sum() == pytest.approx(md.run_hours.sum(), abs=1)


def test_routine_updates_are_not_events(t):
    r = t["readings"]
    assert not r[r.event_type == "Unit (Time/GPS) Update Level"].is_event.any()
    assert r[r.is_safety_event].event_type.nunique() == 5


def test_unlisted_and_silent_machines(t):
    m = t["machines"].set_index("ref_no")
    assert len(m) == 31
    assert m.loc["FBA37633406217", ["machine_type", "in_machine_list"]].tolist() == ["Forklift", False]
    assert "P57083" not in set(t["readings"].ref_no)


def test_branch_is_where_the_machine_was_that_day(t):
    d = t["machine_daily"].set_index(["ref_no", "day"])
    assert d.loc[("R88897", date(2026, 9, 10)), "branch"] == "Riverside"
    assert t["machines"].set_index("ref_no").loc["R88897", "branch"] == "Northgate"


def test_file_quality_reconciles_and_puts_each_fault_in_its_file(t):
    q = t["file_quality"].set_index("source_file")
    file = "2026-09-{:02}_DailyTelemetryData.csv".format
    assert list(q.index) == [file(day) for day in range(8, 15)]
    assert (q.lines == q.readings + q.duplicates + q.rejected).all()
    assert q[["lines", "readings", "duplicates", "rejected"]].sum().tolist() == [5176, 5093, 81, 2]
    assert q.rejected[q.rejected > 0].to_dict() == {file(12): 2}  # repeated header, truncated line
    assert q.late_rows[q.late_rows > 0].to_dict() == {file(9): 3}
    assert q.day_first_dates[q.day_first_dates > 0].to_dict() == {file(11): q.lines[file(11)]}
    assert q.counter_resets[q.counter_resets > 0].to_dict() == {file(9): 2}
    assert q.drivers_filled.sum() == 66  # 67 blank lines, one of them a duplicate
