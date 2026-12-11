"""The agent, run offline.

A scripted model stands in for Gemini and a stub for Tavily's API, so these tests make
no network calls and need no keys.
"""
from datetime import date

import pytest
from langchain_core.language_models.fake_chat_models import GenericFakeChatModel
from langchain_core.messages import AIMessage
from langchain_tavily._utilities import TavilySearchAPIWrapper
from pydantic import ValidationError

import agent

TODAY = date(2026, 12, 11)
STORY = {
    "headline": "Household credit growth slows",
    "outlet": "Moneyweb",
    "published": "2026-12-09",
    "url": "https://www.moneyweb.co.za/news/economy/household-credit-growth-slows/",
    "summary": "Lending to households grew more slowly in October. Banks pointed to weaker demand for vehicle finance.",
    "why_it_matters": "Slower borrowing eases the pressure on household debt service costs.",
}
OLDER = {**STORY, "url": "https://www.news24.com/business/an-older-story/", "published": "2026-11-20"}


class ScriptedModel(GenericFakeChatModel):
    """Replies with the scripted messages in order."""

    def bind_tools(self, tools, **kwargs):
        return self


@pytest.fixture
def tavily(monkeypatch):
    """Stands in for Tavily's API, and keeps the parameters of each search."""
    sent = []

    def raw_results(self, **params):
        sent.append(params)
        return {"query": params["query"], "results": [
            {"title": story["headline"], "url": story["url"], "content": story["summary"], "score": 0.9}
            for story in (STORY, OLDER)
        ]}

    monkeypatch.setattr(TavilySearchAPIWrapper, "raw_results", raw_results)
    monkeypatch.setenv("TAVILY_API_KEY", "not-a-real-key")
    return sent


def test_a_story_must_come_from_a_listed_source():
    agent.NewsItem(**STORY)
    for url in ["https://www.reuters.com/markets/africa/", "https://moneyweb.co.za.example.com/story/"]:
        with pytest.raises(ValidationError, match="is not from one of these sources"):
            agent.NewsItem(**{**STORY, "url": url})


def test_the_digest_file(tmp_path):
    digest = agent.Digest(items=[agent.NewsItem(**STORY)], takeaway="Credit demand is cooling.")
    path = agent.write_digest(digest, "South African credit and lending", 7, TODAY, tmp_path)
    assert path == tmp_path / "2026-12-11-south-african-credit-and-lending.md"
    assert path.read_text(encoding="utf-8") == f"""\
# South African credit and lending: news digest

11 December 2026 · the last 7 days · South African sources only

**Takeaway:** Credit demand is cooling.

## 1. [Household credit growth slows]({STORY["url"]})

Moneyweb · 9 December 2026

{STORY["summary"]}

**Why it matters for credit:** {STORY["why_it_matters"]}
"""


def run_agent(search_args, items):
    """The agent with a model that searches once, then hands in these stories."""
    model = ScriptedModel(messages=iter([
        AIMessage("", tool_calls=[{"name": "tavily_search", "id": "1", "args": search_args}]),
        AIMessage("", tool_calls=[{"name": "Digest", "id": "2",
                                   "args": {"items": items, "takeaway": "Credit demand is cooling."}}]),
    ]))
    return agent.run(agent.make_agent(model, 7), "South African credit and lending", 7, TODAY)


def test_the_model_can_only_send_a_query(tavily):
    run_agent({"query": "household credit", "include_domains": ["reuters.com"], "start_date": "2026-12-04"}, [STORY])
    assert tavily[0]["include_domains"] == agent.SOURCES
    assert (tavily[0]["topic"], tavily[0]["time_range"]) == ("news", "week")
    assert tavily[0]["start_date"] is None  # Tavily refuses a start date alongside a window


def test_only_stories_a_search_returned_inside_the_window_are_kept(tavily):
    copied_badly = {**STORY, "url": STORY["url"].replace("-", "_")}  # as Gemini once did
    invented = {**STORY, "url": "https://www.iol.co.za/business/a-story-no-search-returned/"}
    digest = run_agent({"query": "household credit"}, [copied_badly, OLDER, invented])
    assert [item.url for item in digest.items] == [STORY["url"]]


def test_the_window_is_the_smallest_one_tavily_offers_that_covers_the_days(tavily):
    windows = [agent.search_tool(days).time_range for days in (1, 2, 7, 8, 31, 32)]
    assert windows == ["day", "week", "week", "month", "month", "year"]
