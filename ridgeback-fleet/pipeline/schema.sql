-- Raw layer: kept across runs. Every file and every line exactly as delivered.
create table if not exists ingest_log (
    sha256      text primary key,              -- a re-sent file with new content gets a new row
    file_name   text not null,
    raw_rows    integer not null,
    loaded_at   timestamptz not null default now()
);

create table if not exists raw_telemetry (
    source_file    text not null,
    source_line    integer not null,
    n_fields       smallint not null,           -- a truncated line has fewer than 7
    date_and_time  text,
    ref_no         text,
    branch_name    text,
    tx_flag        text,
    run_hours      text,
    driver_name    text,
    driver_surname text,
    primary key (source_file, source_line)
);

-- Run log: one row per pipeline run, written when the run starts, so a run that fails is still recorded.
create table if not exists run_log (
    run_id        bigint generated always as identity primary key,
    started_at    timestamptz not null default now(),
    finished_at   timestamptz,                 -- null: still running, or stopped before it could record its end
    status        text not null default 'running'
                  check (status in ('running', 'succeeded', 'partial', 'failed')),
                                               -- partial: some files failed to load and the rest loaded
    files_loaded  integer,
    files_skipped integer,                     -- loaded by an earlier run (same SHA-256)
    files_failed  integer,                     -- rolled back and not in ingest_log, so the next run tries them again
    missing_files date[],                      -- days with no loaded file, between the first daily file and the latest
    error         text                         -- each failed file and its error, or why the run failed
);

-- Clean layer: dropped and rebuilt from raw_telemetry by every run, in one transaction (pipeline/clean.py).
drop table if exists file_quality, rejected_rows, driver_daily, machine_daily, readings, machines;

create table machines (
    ref_no          text primary key,
    branch          text not null,              -- assigned branch, from data/machine_list.csv
    machine_type    text not null,              -- Forklift, Reach Truck or PPT
    in_machine_list boolean not null            -- false: seen in telemetry only, type from the RefNo prefix
);

create table readings (
    ref_no          text not null references machines,
    recorded_at     timestamp not null,         -- local time (SAST)
    event_type      text not null,              -- TxFlagStrings
    branch          text not null,              -- where the machine was at the time
    driver          text,                       -- as named on the row; null on Power Up rows
    counter_seconds bigint not null,            -- the RunHours counter as sent (seconds, cumulative)
    run_seconds     integer not null,           -- run time since the machine's previous reading
    counter_reset   boolean not null,           -- the counter restarted here; this interval counts 0
    is_event        boolean not null,           -- false for the routine 30-minute updates
    is_safety_event boolean not null,           -- Impact, Harsh Braking, Harsh Acceleration, Speeding, Excess Idle
    source_file     text not null,              -- the raw line it came from: see the note on rejected_rows
    source_line     integer not null,
    primary key (ref_no, recorded_at, event_type)
);

create table machine_daily (
    ref_no             text not null references machines,
    day                date not null,
    branch             text not null,           -- where the machine was that day
    run_hours          numeric(5, 2) not null,
    counter_reset      boolean not null,        -- run hours are a lower bound on this day
    first_reading      timestamp not null,
    last_reading       timestamp not null,
    impact             integer not null,
    harsh_braking      integer not null,
    harsh_acceleration integer not null,
    speeding           integer not null,
    excess_idle        integer not null,
    safety_events      integer not null,
    primary key (ref_no, day)
);

create table driver_daily (
    day                date not null,
    driver             text not null,
    ref_no             text not null references machines,
    run_hours          numeric(5, 2) not null,  -- run time while this driver was logged on
    impact             integer not null,
    harsh_braking      integer not null,
    harsh_acceleration integer not null,
    speeding           integer not null,
    excess_idle        integer not null,
    safety_events      integer not null,
    primary key (day, driver, ref_no)
);

-- readings and rejected_rows name the raw line each row came from, but don't reference raw_telemetry as a
-- foreign key: a file re-sent under the same name replaces its raw lines in a transaction of its own, before
-- the rebuild, while the last good clean tables still point at the old lines.
create table rejected_rows (
    source_file text not null,
    source_line integer not null,
    reason      text not null,
    primary key (source_file, source_line)
);

-- Data quality per delivered file, from the same run. Feeds the dashboard's data-quality panel.
create table file_quality (
    source_file     text primary key,
    lines           integer not null,           -- lines after the header
    readings        integer not null,           -- lines kept as readings
    duplicates      integer not null,           -- lines rejected as a repeat of an earlier line
    rejected        integer not null,           -- lines rejected for any other reason (see rejected_rows)
    late_rows       integer not null,           -- readings from before the day the file covers
    day_first_dates integer not null,           -- lines dated dd/mm/yyyy instead of ISO 8601
    drivers_filled  integer not null,           -- readings whose blank driver came from the session's Driver Change
    counter_resets  integer not null,           -- readings where the RunHours counter restarted
    check (lines = readings + duplicates + rejected)
);
