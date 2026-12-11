"""Ridgeback fleet: a dashboard and a chat over the fleet database.

    streamlit run app/streamlit_app.py    (from the repo root)

Needs READONLY_DATABASE_URL and OPENROUTER_API_KEY: from .env locally, or from the app's
secrets on Streamlit Community Cloud, which puts them in the environment.
"""
import os
from pathlib import Path

import altair as alt
import pandas as pd
import psycopg
import streamlit as st
from dotenv import load_dotenv

from agent import FREE_MODEL, ask, make_agent, models  # streamlit puts this file's folder on sys.path

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

# A fixed colour per branch, checked for colour-blind separation. They are faint on white,
# so every chart has a table view too.
COLOURS = {"Airport": "#257de0", "Harbour": "#f47230", "Northgate": "#00b894", "Riverside": "#f2a600"}
BRANCHES = list(COLOURS)
SAFETY = ["impact", "harsh_braking", "harsh_acceleration", "speeding", "excess_idle"]

QUERIES = {
    # branch: where the machine was that day. assigned_branch: from machine_list.csv.
    "machine_daily": """
        select d.day, d.ref_no, m.machine_type, d.branch, m.branch as assigned_branch,
               d.run_hours::float8 as run_hours, d.counter_reset, d.safety_events,
               d.impact, d.harsh_braking, d.harsh_acceleration, d.speeding, d.excess_idle
        from machine_daily d join machines m using (ref_no)""",
    "driver_daily": """
        select dd.driver, md.branch, dd.run_hours::float8 as run_hours, dd.safety_events,
               dd.impact, dd.harsh_braking, dd.harsh_acceleration, dd.speeding, dd.excess_idle
        from driver_daily dd join machine_daily md using (ref_no, day)""",
    "machines": "select * from machines",
    "file_quality": "select * from file_quality order by source_file",
    "rejected": """
        select reason, count(*) as lines from rejected_rows
        where reason not like 'duplicate of%' group by reason order by reason""",
}

COLUMNS = {
    "ref_no": "Machine", "machine_type": "Type", "assigned_branch": "Assigned branch",
    "driver": "Driver", "branch": "Branch",
    "run_hours": st.column_config.NumberColumn("Run hours", format="%.1f"),
    "safety_events": "Safety events",
    "per_100h": st.column_config.NumberColumn("Per 100 run h", format="%.1f",
                                              help="Safety events per 100 run hours"),
    "impact": "Impact", "harsh_braking": "Harsh braking", "harsh_acceleration": "Harsh acceleration",
    "speeding": "Speeding", "excess_idle": "Excess idle",
}
DQ_COLUMNS = {
    "source_file": "File",
    "lines": st.column_config.NumberColumn("Lines", help="Lines after the header"),
    "readings": st.column_config.NumberColumn("Readings", help="Lines kept as readings"),
    "duplicates": st.column_config.NumberColumn("Duplicates", help="Repeats of an earlier line, dropped"),
    "rejected": st.column_config.NumberColumn("Rejected", help="Lines rejected for any other reason"),
    "late_rows": st.column_config.NumberColumn("Late rows", help="Readings from before the day the file covers"),
    "day_first_dates": st.column_config.NumberColumn("Day-first dates", help="Lines dated dd/mm/yyyy, not ISO 8601"),
    "drivers_filled": st.column_config.NumberColumn(
        "Drivers filled", help="Blank drivers filled from the session's Driver Change"),
    "counter_resets": st.column_config.NumberColumn(
        "Counter resets", help="Restarts of the RunHours counter: that day's run hours are a lower bound"),
}

EXAMPLES = [
    "Which branch had the most safety events per 100 run hours last week?",
    "How many hours did forklift FBA33639374813 run on 8 September?",
    "How many events were recorded on Saturday 12 September, and how many of them were safety events?",
    "Which driver had the most harsh braking events, and which machines were they driving when it happened?",
    "Which machines didn't report at all, and did any machine work away from its assigned branch?",
]


def frame(conn, query):
    cur = conn.execute(query)
    return pd.DataFrame(cur.fetchall(), columns=[c.name for c in cur.description])


@st.cache_data(ttl=600, show_spinner="Loading the fleet data. A sleeping database takes about 20 seconds to wake.")
def load():
    with psycopg.connect(os.environ["READONLY_DATABASE_URL"], connect_timeout=30) as conn:
        tables = {name: frame(conn, query) for name, query in QUERIES.items()}
        if conn.execute("select to_regclass('run_log')").fetchone()[0]:  # made by the pipeline's first run with it
            tables["run_log"] = frame(conn, "select * from run_log order by run_id desc limit 1")
    return tables


def per_100h(df, by):
    """Run hours and safety events per group, with safety events per 100 run hours, highest first."""
    t = df.groupby(by, as_index=False)[["run_hours", "safety_events", *SAFETY]].sum()
    t.insert(t.columns.get_loc("safety_events") + 1, "per_100h", 100 * t.safety_events / t.run_hours)
    return t.sort_values("per_100h", ascending=False)


def colours(branches):
    """Each branch keeps its colour, and the legend lists only the branches shown."""
    return alt.Scale(domain=list(branches), range=[COLOURS[b] for b in branches])


def run_hours_chart(daily, branches):
    return alt.Chart(daily.assign(day=pd.to_datetime(daily.day))).mark_bar(
        size=24, stroke="white", strokeWidth=2,  # the white stroke is the gap between stacked segments
    ).encode(
        x=alt.X("yearmonthdate(day):O", title=None, axis=alt.Axis(format="%a %-d %b", labelAngle=0)),
        y=alt.Y("run_hours:Q", title="Run hours"),
        color=alt.Color("branch:N", scale=colours(branches), title=None,
                        legend=alt.Legend(orient="top") if len(branches) > 1 else None),
        tooltip=[alt.Tooltip("yearmonthdate(day):T", title="Day", format="%a %-d %b"),
                 alt.Tooltip("branch:N", title="Branch"),
                 alt.Tooltip("run_hours:Q", title="Run hours", format=",.1f")],
    ).properties(height=320)


def rate_chart(rates):
    base = alt.Chart(rates).encode(
        y=alt.Y("branch:N", sort=rates.branch.tolist(), title=None),  # a layered chart drops sort="-x"
        x=alt.X("per_100h:Q", title="Safety events per 100 run hours"),
        tooltip=[alt.Tooltip("branch:N", title="Branch"),
                 alt.Tooltip("safety_events:Q", title="Safety events"),
                 alt.Tooltip("run_hours:Q", title="Run hours", format=",.1f"),
                 alt.Tooltip("per_100h:Q", title="Per 100 run h", format=".1f")],
    )
    bars = base.mark_bar(size=24, cornerRadiusEnd=4).encode(
        color=alt.Color("branch:N", scale=colours(rates.branch), legend=None))  # the axis names each bar
    labels = base.mark_text(align="left", dx=6).encode(text=alt.Text("per_100h:Q", format=".1f"))
    return (bars + labels).properties(height=alt.Step(48))


def branch_view(t, branches):
    d = t["machine_daily"][lambda x: x.branch.isin(branches)]
    assigned = t["machines"][lambda x: x.branch.isin(branches)]
    hours, events = d.run_hours.sum(), d.safety_events.sum()

    k = st.columns(4)
    k[0].metric("Run hours", f"{hours:,.0f}", border=True)
    k[1].metric("Safety events", f"{events:,}", border=True)
    k[2].metric("Per 100 run hours", f"{100 * events / hours:.1f}", border=True,
                help="Safety events per 100 run hours")
    k[3].metric("Machines reporting", f"{assigned.ref_no.isin(t['machine_daily'].ref_no).sum()} of {len(assigned)}",
                border=True, help="Machines assigned to these branches that sent any readings")
    resets = d[d.counter_reset]
    if len(resets):
        st.caption("Run hours are a lower bound where the RunHours counter restarted: " + ", ".join(
            f"{r.ref_no} on {r.day.day} {r.day:%b}" for r in resets.itertuples()) + ".")

    left, right = st.columns([3, 2], gap="large")
    with left:
        st.subheader("Run hours per day")
        daily = d.groupby(["day", "branch"], as_index=False).run_hours.sum()
        st.altair_chart(run_hours_chart(daily, branches), width="stretch")
        with st.expander("Table view"):
            table = daily.pivot(index="day", columns="branch", values="run_hours")
            st.dataframe(table.assign(Total=table.sum(axis=1)), column_config={
                "day": st.column_config.DateColumn("Day", format="ddd D MMM"),
                **{c: st.column_config.NumberColumn(format="%.1f") for c in [*branches, "Total"]}})
    with right:
        st.subheader("Safety events per 100 run hours")
        rates = per_100h(d, "branch")
        if len(rates) > 1:  # one bar is not a chart: the metric above already says it
            st.altair_chart(rate_chart(rates), width="stretch")
        with st.expander("Table view"):
            st.dataframe(rates, hide_index=True, column_config=COLUMNS)

    st.subheader("Drivers and machines, highest safety-event rate first")
    drivers, machines = st.tabs(["Drivers", "Machines"])
    drivers.dataframe(per_100h(t["driver_daily"][lambda x: x.branch.isin(branches)], "driver"),
                      hide_index=True, column_config=COLUMNS)
    machines.dataframe(per_100h(d, ["ref_no", "machine_type", "assigned_branch"]),
                       hide_index=True, column_config=COLUMNS)


def data_quality(t):
    st.subheader("Data quality")
    st.caption("One row per delivered file. Every line is a reading, a duplicate or rejected. "
               "Hover over a column name to see what it counts.")
    fq = t["file_quality"]
    st.dataframe(pd.concat([fq, fq.sum(numeric_only=True).to_frame().T.assign(source_file="total")]),
                 hide_index=True, column_config=DQ_COLUMNS)
    m, d = t["machines"], t["machine_daily"]
    away = d[d.branch != d.assigned_branch].sort_values("day")
    notes = {
        "Rejected for other reasons": ", ".join(f"{r.lines} {r.reason}" for r in t["rejected"].itertuples()),
        "Not in machine_list.csv": ", ".join(m.ref_no[~m.in_machine_list]),
        "Listed but never reported": ", ".join(m.ref_no[~m.ref_no.isin(d.ref_no)]),
        "Reported away from its assigned branch": ", ".join(
            f"{ref} (assigned to {home}) at {seen} on " + ", ".join(f"{x.day} {x:%b}" for x in g.day)
            for (ref, home, seen), g in away.groupby(["ref_no", "assigned_branch", "branch"])),
    }
    if "run_log" in t and len(t["run_log"]):
        run = t["run_log"].iloc[0]
        when = run.started_at.tz_convert("Africa/Johannesburg")
        counts = ("" if run.status == "running" else
                  f": {run.files_loaded} files loaded, {run.files_skipped} skipped, {run.files_failed} failed")
        notes["Latest pipeline run"] = f"{run.status} on {when.day} {when:%b %Y at %H:%M} SAST{counts}"
        notes["Missing daily files"] = ", ".join(map(str, run.missing_files or []))  # the date in the file name
        notes["Errors in that run"] = (run.error or "").replace("\n", "; ")
    st.markdown("\n".join(f"- {label}: {text or 'none'}" for label, text in notes.items()))


def dashboard():
    t = load()
    first, last = t["machine_daily"].day.min(), t["machine_daily"].day.max()
    st.title("Ridgeback Logistics fleet")
    st.caption(f"{first.day} {first:%b} to {last.day} {last:%b %Y}, from {len(t['file_quality'])} daily files. "
               "The page reloads the data every 10 minutes.")
    picked = st.pills("Branches", BRANCHES, selection_mode="multi", default=BRANCHES)
    branches = [b for b in BRANCHES if b in picked]  # in a fixed order, whatever the clicking order
    if branches:
        branch_view(t, branches)
    else:
        st.info("Pick at least one branch.")
    data_quality(t)


@st.cache_resource
def agent():
    return make_agent()


def show(message):
    with st.chat_message(message["role"]):
        st.markdown(message["content"])
        if message.get("sql"):
            with st.expander("SQL it ran"):
                for query in message["sql"]:
                    st.code(query, language="sql", wrap_lines=True)
        if message.get("models"):
            st.caption("Answered by " + " and ".join(
                f"{m} (the free fallback)" if m == FREE_MODEL else m for m in message["models"]))


def pick(example):
    st.session_state.example = example


def new_chat():
    # messages: what the page shows. history: what the model is sent, its queries and their rows included.
    for key in ("messages", "history"):
        st.session_state.pop(key, None)


def chat():
    st.title("Ask the data")
    st.caption("Claude Haiku 5.5 answers questions about the fleet data, and only those, by writing SQL against "
               "the fleet database as a user that can only read. Each answer shows the SQL it ran and every model "
               "that wrote part of it. The app's OpenRouter account has no credit, so OpenRouter refuses some calls "
               "to Haiku. A free model, Nemotron 3 Ultra, then takes over, for up to 50 requests a day.")
    messages = st.session_state.setdefault("messages", [])
    if messages:
        st.button("New chat", icon=":material/add_comment:", on_click=new_chat)
    for message in messages:
        show(message)

    question = st.chat_input("Ask about the fleet's week") or st.session_state.pop("example", None)
    if not question:
        if not messages:
            with st.container():  # one element, so the next run replaces it whole: no faded buttons left
                st.write("Try one of these:")
                for example in EXAMPLES:
                    st.button(example, on_click=pick, args=(example,))
        return

    asked = {"role": "user", "content": question}
    show(asked)
    with st.chat_message("assistant"):
        try:
            with st.spinner("Writing and running SQL..."):
                new, st.session_state.history = ask(agent(), st.session_state.get("history", []), question)
        except Exception as e:  # the type only: a message could quote a URL or a key
            st.error(f"Sorry, that failed ({type(e).__name__}). Please try again.")
            return
    messages += [asked, {
        "role": "assistant", "content": new[-1].text,
        "sql": [call["args"].get("query", "") for m in new if m.type == "ai" for call in m.tool_calls],
        "models": models(new),
    }]
    st.rerun()


st.set_page_config(page_title="Ridgeback fleet", page_icon=":material/forklift:", layout="wide")
st.navigation([st.Page(dashboard, title="Dashboard", icon=":material/dashboard:"),
               st.Page(chat, title="Ask the data", icon=":material/chat:")], position="top").run()
