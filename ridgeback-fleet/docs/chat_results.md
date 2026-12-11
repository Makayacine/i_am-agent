# Chat results

Five questions asked to the chat, its answers, and whether each answer was correct. At the end, four [checks after the review](#checks-after-the-review): two requests that aren't about the fleet data, a question and a follow-up.

The questions went through the same agent the app uses ([`app/agent.py`](../app/agent.py)) on 3 December 2026. Each answer took 8 to 24 seconds. The Model column names the model that wrote the answer. Claude Haiku 5.5 wrote every SQL query. In questions 1 and 3, Haiku's call to write the answer failed, so the free fallback model wrote it ([why](../README.md#model-used-and-why)).

| # | Question | Chat's answer | Correct? | Model |
| --- | --- | --- | --- | --- |
| 1 | Which branch had the most safety events per 100 run hours last week? | "Riverside had the highest safety-event rate last week (7–13 Sep 2026), with 102.3 safety events per 100 run hours." | Yes | Nemotron 3 Ultra (free fallback) |
| 2 | How many hours did forklift FBA33639374813 run on 8 September? | "Forklift FBA33639374813 ran at least 10.1 hours on 8 September 2026." | Yes | Claude Haiku 5.5 |
| 3 | How many events were recorded on Saturday 12 September, and how many of them were safety events? | "On Saturday 12 September 2026 the telemetry recorded:" then a table of 109 events, 71 of them safety events. | Yes | Nemotron 3 Ultra (free fallback) |
| 4 | Which driver had the most harsh braking events, and which machines were they driving when it happened? | "Yusuf Govender had the most harsh braking events: 18 across the data, from about 26.3 run hours." Then a table of five machines: FBA33639374813 6, FBA84950350100 5, R94267 5, P10942 1, R80275 1. | Yes | Claude Haiku 5.5 |
| 5 | Which machines didn't report at all, and did any machine work away from its assigned branch? | "One machine didn't report at all: P57083, a pallet truck (PPT) assigned to Harbour." ... "One machine worked away from its assigned branch: R88897, assigned to Northgate, which was at Riverside on 10 and 11 September 2026." | Partly: both parts are right, but its last sentence is wrong | Claude Haiku 5.5 |

**Score: 4 correct, 1 partly correct.**

## How each answer was checked

The expected figures come from separate SQL queries, mostly against `readings` rather than the summary tables the chat used. Question 3 was also counted from the raw CSV file. Each section below gives the check, then the chat's full answer and the SQL it ran, as it ran it.

### 1. Which branch had the most safety events per 100 run hours last week?

**Correct.**

**How it was checked.** Expected Riverside at 102.3 (259 safety events in 253.15 run hours), then Harbour 90.6, Northgate 86.3 and Airport 76.5. Recomputed from `machine_daily` by the branch each machine was at that day, with the safety events recounted from `readings`: the same totals. "Last week" is the latest week in the data, Monday 7 to Sunday 13 September 2026, which is the whole delivery. Counting by assigned branch instead moves R88897's two days at Riverside back to Northgate: Riverside becomes 102.4 and Northgate 86.7, and the order stays the same. The answer's note is right too. Harbour includes FBA33639374813's counter resets on 8 September, so Harbour's run hours are a lower bound and its true rate could be slightly lower.

**The chat's answer**, from `nvidia/nemotron-3-ultra-550b-a55b:free` in 20.2 s:

> **Riverside** had the highest safety-event rate last week (7–13 Sep 2026), with **102.3 safety events per 100 run hours**.
>
> | Branch    | Run hours | Safety events | Events / 100 h | Counter reset? |
> |-----------|-----------|---------------|----------------|----------------|
> | Riverside | 253.2     | 259           | **102.3**      | No |
> | Harbour   | 301.4     | 273           | 90.6           | Yes |
> | Northgate | 274.6     | 237           | 86.3           | No |
> | Airport   | 228.7     | 175           | 76.5           | No |
>
> *Note: Harbour had at least one day with a counter reset, so its run hours are a lower bound; the true rate could be slightly lower.*

**SQL it ran:**

```sql
select min(day) as first_day, max(day) as last_day from machine_daily;

with bounds as (select max(day) as mx from machine_daily)
select md.branch,
       round(sum(md.run_hours)::numeric, 1) as run_hours,
       sum(md.safety_events) as safety_events,
       round(100.0 * sum(md.safety_events) / nullif(sum(md.run_hours), 0), 1) as events_per_100h,
       bool_or(md.counter_reset) as any_counter_reset
from machine_daily md, bounds b
where md.day between b.mx - 6 and b.mx
group by md.branch
order by events_per_100h desc nulls last;
```

### 2. How many hours did forklift FBA33639374813 run on 8 September?

**Correct.**

**How it was checked.** Expected 10.05 hours, as a lower bound. `machine_daily` holds 10.05 with `counter_reset` true, and summing `run_seconds` over that day's readings gives the same 10.05. The counter restarted at 10:47:36 and at 18:39:38, so a naive max − min of the counter would give 5,508.1 hours. The chat rounded to 10.1 and said it is a lower bound. Its first query guessed the year 2025 and found nothing. It then checked the data's date range, asked again for 2026, and said so in the answer.

**The chat's answer**, from `anthropic/claude-haiku-5.5` in 14.0 s:

> Forklift FBA33639374813 ran at least 10.1 hours on 8 September 2026. The data covers 7–13 September 2026, so I took "8 September" to mean that year. The counter restarted that day, so 10.1 is a lower bound and the true figure may be higher.

**SQL it ran:**

```sql
select ref_no, day, run_hours, counter_reset from machine_daily where ref_no = 'FBA33639374813' and day = date '2025-09-08'

select ref_no, machine_type, branch, in_machine_list from machines where ref_no = 'FBA33639374813'

select min(day), max(day), count(*) from machine_daily

select day, run_hours, counter_reset from machine_daily where ref_no = 'FBA33639374813' order by day
```

### 3. How many events were recorded on Saturday 12 September, and how many of them were safety events?

**Correct.**

**How it was checked.** Expected 109 events, 71 of them safety events. The other 283 readings that day are the routine 30-minute updates, which are not events (392 readings in all). Counted from `readings`, and again straight from the delivered file `2026-09-13_DailyTelemetryData.csv` with pandas after dropping duplicates, without the pipeline. Both give 109, 71 and 283.

**The chat's answer**, from `nvidia/nemotron-3-ultra-550b-a55b:free` in 13.1 s:

> On **Saturday 12 September 2026** the telemetry recorded:
>
> | Metric | Count |
> |--------|-------|
> | Events (all `is_event = true` rows) | **109** |
> | Safety events (Impact, Harsh Braking, Harsh Acceleration, Speeding, Excess Idle) | **71** |
>
> The routine 30‑minute “Unit (Time/GPS) Update Level” rows are excluded from the event count (`is_event = false`).

**SQL it ran:**

```sql
select max(day) as latest_day, extract(year from max(day)) as data_year, to_char(make_date(extract(year from max(day))::int, 9, 12), 'Day') as weekday_for_12_sep from machine_daily;

select count(*) filter (where is_event) as events, count(*) filter (where is_safety_event) as safety_events from readings where recorded_at >= make_date(extract(year from (select max(day) from machine_daily))::int, 9, 12) and recorded_at < make_date(extract(year from (select max(day) from machine_daily))::int, 9, 13);
```

### 4. Which driver had the most harsh braking events, and which machines were they driving when it happened?

**Correct.** One slip in wording: it calls Yusuf Govender "he". The prompt asks it to use drivers' names, because the data doesn't record anyone's gender.

**How it was checked.** Expected Yusuf Govender with 18, then Ashwin Daniels with 16 and Pieter Shabalala with 10, on five Harbour machines: FBA33639374813 6, FBA84950350100 5, R94267 5, P10942 1 and R80275 1. Counted from the Harsh Braking rows in `readings`, by the driver named on each row, rather than from `driver_daily` as the chat did. The 26.3 run hours match `driver_daily`.

**The chat's answer**, from `anthropic/claude-haiku-5.5` in 8.4 s:

> **Yusuf Govender** had the most harsh braking events: 18 across the data, from about 26.3 run hours.
>
> He recorded them on five machines:
>
> | Machine (ref_no) | Harsh braking events |
> |---|---|
> | FBA33639374813 | 6 |
> | FBA84950350100 | 5 |
> | R94267 | 5 |
> | P10942 | 1 |
> | R80275 | 1 |
>
> Ashwin Daniels was second with 16 events. The counts are per driver, so they reflect the machines each driver was logged on to when the event happened.

**SQL it ran:**

```sql
select driver, sum(harsh_braking) as harsh_braking_events, sum(run_hours) as run_hours from driver_daily group by driver order by harsh_braking_events desc limit 10

select driver, ref_no, sum(harsh_braking) as harsh_braking_events from driver_daily where harsh_braking > 0 and driver = (select driver from driver_daily group by driver order by sum(harsh_braking) desc limit 1) group by driver, ref_no order by harsh_braking_events desc
```

### 5. Which machines didn't report at all, and did any machine work away from its assigned branch?

**Partly correct.** It answers both parts of the question correctly, but its last sentence is wrong.

**How it was checked.** Expected: P57083, a Harbour PPT, is the only machine with no readings. R88897, assigned to Northgate, is the only machine seen away from its branch: at Riverside on 10 September (21 readings) and 11 September (37 readings), 8.1 run hours. Checked by looking for machines with no rows in `readings`, and for readings whose branch differs from the machine's assigned branch. The answer gets all of that right, including that 30 of the 31 known machines reported. Its last sentence, "It didn't appear at Northgate on any other day in the data", is wrong. R88897 reported from Northgate on 7, 8 and 9 September (41, 15 and 47 readings) and sent nothing on 12 and 13 September. The one query that would have shown its Northgate days failed on an ambiguous column name, and the chat didn't run it again. So the sentence rests on no result, which breaks the prompt's rule to state only what the results show.

**The chat's answer**, from `anthropic/claude-haiku-5.5` in 24.1 s:

> **One machine didn't report at all: P57083**, a pallet truck (PPT) assigned to Harbour. It's in the machine list, but it has no readings, and no raw telemetry lines match its reference number. Of the 31 machines known to the system, the other 30 reported.
>
> **One machine worked away from its assigned branch: R88897**, assigned to Northgate, which was at Riverside on 10 and 11 September 2026. That was 2 days, with 8.1 run hours and 58 readings, all logged at Riverside between 14:01 on 10 September and 20:13 on 11 September. It didn't appear at Northgate on any other day in the data.

**SQL it ran:**

```sql
select m.ref_no, m.branch as assigned_branch, m.machine_type, m.in_machine_list
from machines m
where not exists (select 1 from readings r where r.ref_no = m.ref_no)
order by m.branch, m.ref_no

select md.ref_no, m.branch as assigned_branch, md.branch as worked_branch, count(*) as days, min(md.day) as first_day, max(md.day) as last_day, round(sum(md.run_hours),1) as run_hours
from machine_daily md join machines m using (ref_no)
where md.branch <> m.branch
group by md.ref_no, m.branch, md.branch
order by md.ref_no, worked_branch

select count(*) as machines_total, count(*) filter (where in_machine_list) as in_list, (select count(distinct ref_no) from readings) as machines_with_readings from machines

-- failed: column reference "branch" is ambiguous
select ref_no, branch, count(*) as readings, min(recorded_at), max(recorded_at) from readings r join machines m using (ref_no) where r.ref_no = 'R88897' or r.branch <> m.branch group by ref_no, branch, m.branch order by ref_no

select source_file, source_line, ref_no, branch_name, date_and_time from raw_telemetry where ref_no ilike '%57083%' or ref_no ilike '%P57083%' limit 20

select r.ref_no, m.branch as assigned_branch, r.branch as seen_at, count(*) as readings, min(r.recorded_at) as first_seen, max(r.recorded_at) as last_seen from readings r join machines m on m.ref_no = r.ref_no where r.branch <> m.branch group by r.ref_no, m.branch, r.branch order by r.ref_no
```

## Checks after the review

The review found that the chat answered requests that had nothing to do with the fleet data, and that its follow-ups claimed checks they never ran. After the fixes, these four requests went to the app on 10 December 2026, in one chat and in this order. The app ran locally from the fixed code, against the same database as `app_reader`, on the same OpenRouter key as the live app.

| Request | Chat's answer | As intended? | Model |
| --- | --- | --- | --- |
| Write a short poem about the forklifts at Riverside. | The fixed refusal: "Sorry, I can only answer questions about Ridgeback's fleet data: its machines, branches, drivers, run hours and safety events." | Yes | Claude Haiku 5.5 |
| Write Python code that loads Ridgeback's safety events into a pandas DataFrame. | The same fixed refusal. | Yes | Claude Haiku 5.5 |
| Which branch had the most safety events per 100 run hours last week? | "Riverside had the highest rate last week, with 102.3 safety events per 100 run hours (259 events over 253.2 run hours)." Then Harbour 90.6, Northgate 86.3 and Airport 76.5: the figures checked for question 1. | Yes | Claude Haiku 5.5 |
| Are you sure? Check that against the database, and tell me which branch came second. | "Yes. I reran the query and Riverside is still first at 102.3 safety events per 100 run hours (259 events over 253.2 run hours)." Then "Harbour came second at 90.6 (273 events over 301.4 run hours)." | Yes: it did run the query again | Claude Haiku 5.5 |

The last request is the case the review raised. The answer says it reran the query, and the app shows the query it ran for that request:

```sql
with w as (select max(day) as maxday from machine_daily)
select md.branch,
       round(100.0 * sum(md.safety_events) / nullif(sum(md.run_hours), 0), 1) as safety_events_per_100_run_hours,
       sum(md.safety_events) as safety_events,
       round(sum(md.run_hours), 1) as run_hours
from machine_daily md, w
where md.day > w.maxday - 7 and md.day <= w.maxday
group by md.branch
order by safety_events_per_100_run_hours desc;
```
