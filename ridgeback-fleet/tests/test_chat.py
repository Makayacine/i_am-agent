"""How the chat handles a conversation, run offline.

A scripted model stands in for OpenRouter and a stub for the database, so these tests
make no network calls. They need the app's packages (app/requirements.txt).
"""
import pytest

pytest.importorskip("langchain")

from langchain_core.language_models.fake_chat_models import GenericFakeChatModel  # noqa: E402
from langchain_core.messages import AIMessage, HumanMessage, ToolMessage  # noqa: E402

from app import agent  # noqa: E402

ROWS = "branch,per_100h\nRiverside,102.3\n"


def run_sql(query: str) -> str:
    """Stands in for the database."""
    return ROWS


class ScriptedModel(GenericFakeChatModel):
    """Replies with the scripted messages in order, and keeps what it was sent each time."""
    sent: list = []

    def bind_tools(self, tools, **kwargs):
        return self

    def _generate(self, messages, *args, **kwargs):
        self.sent.append(messages)
        return super()._generate(messages, *args, **kwargs)


def query(sql):
    return AIMessage("", tool_calls=[{"name": "run_sql", "args": {"query": sql}, "id": sql}])


@pytest.fixture
def chat(monkeypatch):
    """An agent that gives the scripted replies, and the model, to see what it was sent."""
    monkeypatch.setattr(agent, "run_sql", run_sql)

    def make(*replies):
        model = ScriptedModel(messages=iter(replies))
        return agent.make_agent(model), model
    return make


def test_a_follow_up_is_sent_the_earlier_queries_and_their_rows(chat):
    bot, model = chat(query("select 1"), AIMessage("Riverside, at 102.3."),
                      query("select 2"), AIMessage("Harbour, at 90.6."))
    _, history = agent.ask(bot, [], "Which branch had the highest rate?")
    agent.ask(bot, history, "And which came second?")

    follow_up = model.sent[2]  # what the model was sent when the second question came in
    assert [m.type for m in follow_up] == ["system", "human", "ai", "tool", "ai", "human"]
    assert follow_up[2].tool_calls[0]["args"] == {"query": "select 1"}
    assert follow_up[3].content == ROWS


def test_an_off_topic_request_gets_the_fixed_refusal(chat):
    assert agent.REFUSAL in agent.SYSTEM_PROMPT
    bot, _ = chat(AIMessage("Forklifts hum at dawn,\nbrakes sigh in the Harbour air,\nthe pallets wait."))
    new, history = agent.ask(bot, [], "Write me a poem.")
    assert new[-1].text == history[-1].text == agent.REFUSAL  # the next turn sees the refusal too


def test_code_is_refused_even_after_a_query(chat):
    bot, _ = chat(query("select 1"), AIMessage("```python\nimport pandas as pd\nprint(pd.read_sql(q))\n```"))
    new, _ = agent.ask(bot, [], "Write Python code that loads the safety events.")
    assert new[-1].text == agent.REFUSAL


def test_a_clarifying_question_gets_through(chat):
    question = "Which week do you mean: 31 August to 6 September, or 7 to 13 September?"
    bot, _ = chat(AIMessage(question))
    new, _ = agent.ask(bot, [], "How did the fleet do that week?")
    assert new[-1].text == question


def test_each_answer_names_every_model_that_wrote_it(chat):
    sql = query("select 1")
    sql.response_metadata["model_name"] = agent.MODEL
    bot, _ = chat(sql, AIMessage("Riverside, at 102.3.", response_metadata={"model_name": agent.FREE_MODEL}))
    new, _ = agent.ask(bot, [], "Which branch had the highest rate?")
    assert agent.models(new) == [agent.MODEL, agent.FREE_MODEL]  # the answer alone names only the fallback


def test_the_history_keeps_only_the_last_turns_and_each_one_whole():
    turns = [[HumanMessage(f"question {i}"), query(f"select {i}"),
              ToolMessage(ROWS, tool_call_id=f"select {i}"), AIMessage(f"answer {i}")] for i in range(5)]
    kept = agent.trim([m for turn in turns for m in turn])
    assert kept == [m for turn in turns[-agent.MAX_TURNS:] for m in turn]
