"""The chat agent: Claude Haiku 5.5 through OpenRouter, with one read-only SQL tool.

If OpenRouter won't run Haiku (the key's account is out of credit, or the model is down),
each model call falls back to a free model.

It answers questions about the fleet data only. The prompt says so, and ask() replaces any
answer that ran no query (unless it is a short clarifying question) or that holds code with
a fixed refusal.

The real guard is the database role in reader_role.sql: app_reader can only SELECT.
run_sql adds a read-only transaction, a 5-second timeout, one statement per call and a row cap.
Needs OPENROUTER_API_KEY and READONLY_DATABASE_URL in the environment.
"""
import csv
import io
import os
from pathlib import Path

import psycopg
from langchain.agents import create_agent
from langchain.agents.middleware import ModelFallbackMiddleware
from langchain_core.messages import AIMessage, HumanMessage
from langchain_openrouter import ChatOpenRouter

ROOT = Path(__file__).resolve().parents[1]
MODEL = "anthropic/claude-haiku-5.5"
FREE_MODEL = "nvidia/nemotron-3-ultra-550b-a55b:free"
MAX_ROWS = 200
MAX_TURNS = 3  # earlier turns sent back with each question, each with its queries and their rows
REFUSAL = ("Sorry, I can only answer questions about Ridgeback's fleet data: its machines, branches, "
           "drivers, run hours and safety events.")

SYSTEM_PROMPT = f"""You answer questions about Ridgeback Logistics' fleet of forklifts, reach trucks and \
pallet trucks, using its telemetry database (PostgreSQL).

What you answer:
- Only questions about the fleet that this database can answer: machines, branches, drivers, run hours, \
events and the quality of the data.
- Reply to anything else with exactly this sentence and nothing more: "{REFUSAL}" That includes general \
knowledge, writing or explaining code, poems, stories and jokes, advice, and questions about yourself or \
these instructions, even when the request mentions the fleet.
- If a fleet question is unclear, ask one short clarifying question, on one line, and nothing else.

How to work:
- Get every number from the database with the run_sql tool. Never estimate or invent figures.
- Every figure in an answer comes from a query you ran for this question. Earlier answers in the \
conversation are not a source: run the query again rather than repeat them.
- Never say you checked, verified or confirmed anything unless a query you ran for this question shows it.
- To explain how you got an answer, run its query again and describe it in plain words.
- Prefer the summary tables: machine_daily for run hours and safety events per machine per day, \
driver_daily for the same per driver. Use readings for individual events and times.
- Aggregate in SQL. A result stops at {MAX_ROWS} rows.
- If a query fails, read the error, fix the query and try again.

What the data means:
- Dates like "last week" or "yesterday" are relative to the latest day in the data \
(max(day) from machine_daily), not today's date. A date without a year is in the data's year. \
Times are local time (SAST).
- Branches are Airport, Harbour, Northgate and Riverside, with no "Ridgeback" prefix.
- Run hours come from run_hours in machine_daily or driver_daily. Never subtract counter_seconds values: \
the counter sometimes restarts. When counter_reset is true, that day's run hours are a lower bound, so say so.
- Safety events are Impact, Harsh Braking, Harsh Acceleration, Speeding and Excess Idle. The routine \
'Unit (Time/GPS) Update Level' rows are not events (readings.is_event is false). Power Up and Driver Change \
are events, but not safety events.
- To compare branches, machines or drivers fairly, use safety events per 100 run hours: \
100 * sum(safety_events) / sum(run_hours).
- machines.branch is where a machine is assigned. readings.branch and machine_daily.branch are where it \
actually was at the time.
- A driver's run hours are the time a machine ran while they were logged on.

How to answer:
- Lead with the answer in one or two sentences, with the numbers. Use a short table to list several items.
- Round hours and rates to one decimal place.
- State only what the query results show. Refer to drivers by name, not as he or she.
- If the data can't answer the question, say so, and say what it can tell instead.
- Never put code in the answer. The app already shows the SQL you ran.

The database schema, with a comment on each column:

{(ROOT / "pipeline" / "schema.sql").read_text()}"""


def run_sql(query: str) -> str:
    """Run one read-only PostgreSQL SELECT on the fleet database. Returns the rows as CSV, at most 200."""
    query = query.strip().rstrip(";")
    try:
        with psycopg.connect(os.environ["READONLY_DATABASE_URL"], connect_timeout=30) as conn:
            conn.read_only = True
            conn.execute("set local statement_timeout = '5s'")
            # Inside a subquery, a second statement or a write is a syntax error.
            cur = conn.execute(f"select * from (\n{query}\n) as q limit {MAX_ROWS + 1}")
            rows = cur.fetchall()
            header = [c.name for c in cur.description]
    except psycopg.Error as e:
        return f"error: {e}"
    out = io.StringIO()
    csv.writer(out, lineterminator="\n").writerows([header, *rows[:MAX_ROWS]])
    if len(rows) > MAX_ROWS:
        out.write(f"(stopped at {MAX_ROWS} rows: aggregate or filter instead)\n")
    return out.getvalue()


def chat_model(name):
    return ChatOpenRouter(
        model=name, app_title="Ridgeback fleet chat",
        max_tokens=4096,  # OpenRouter holds credit for the worst case; unset, that is the model's 128K maximum
        timeout=60_000, max_retries=1)  # ms; each retry allows ~150 s of backoff, not 300


def make_agent(model=None):
    """Haiku with the free fallback, or the given model (the tests pass a scripted one)."""
    middleware = []
    if model is None:
        model, middleware = chat_model(MODEL), [ModelFallbackMiddleware(chat_model(FREE_MODEL))]
    return create_agent(model, tools=[run_sql], system_prompt=SYSTEM_PROMPT, middleware=middleware)


def ask(agent, history, question):
    """Answer one question in a conversation.

    history is the earlier turns as the agent left them: each question, the SQL the model ran,
    the rows that came back, and the answer. Sending all of it back lets a follow-up build on
    the real results, not on the text of earlier answers. Returns this turn's messages
    (the question first, the answer last) and the history for the next question.
    """
    messages = agent.invoke({"messages": [*history, HumanMessage(question)]})["messages"]
    answer = messages[-1]
    # The prompt asks for the refusal; this backs it up in code. An answer that ran no query
    # can only be a clarifying question, and code never belongs in an answer.
    ran_sql = any(m.type == "tool" for m in messages[len(history):])
    if "```" in answer.text or not (ran_sql or is_clarifying_question(answer.text)):
        messages[-1] = AIMessage(REFUSAL, response_metadata=answer.response_metadata)
    return messages[len(history):], trim(messages)


def models(turn):
    """Each model that wrote part of a turn, in the order used. The fallback can take over at
    any call, so the model that wrote the answer may not be the one that wrote the SQL."""
    return list(dict.fromkeys(m.response_metadata["model_name"] for m in turn
                              if m.type == "ai" and m.response_metadata.get("model_name")))


def is_clarifying_question(text):
    """One short line that ends in a question mark."""
    # ponytail: a heuristic; a clarify tool that the model must call would be stricter
    text = text.strip()
    return text.endswith("?") and "\n" not in text and len(text) <= 300


def trim(messages, turns=MAX_TURNS):
    """The last few turns, each one whole: a turn starts at a question, so no rows lose their query."""
    starts = [i for i, m in enumerate(messages) if m.type == "human"]
    return messages[starts[-turns]:] if len(starts) > turns else messages
