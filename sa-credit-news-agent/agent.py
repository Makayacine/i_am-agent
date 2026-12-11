"""Find recent South African credit and economic news and write a sourced digest.

Run: uv run agent.py ["topic"] [--days 7]

The agent loop (create_agent with TavilySearch and a structured response) is adapted
from the search-agent lesson of Eden Marco's LangChain course,
https://github.com/emarco177/langchain-course (Apache-2.0). Changed from that lesson:
the task, the South African source filter, the date window, the Digest schema, the
checks of each story against its source and the search results, the markdown digest
and the command line. See NOTICE.
"""
import truststore

truststore.inject_into_ssl()  # verify HTTPS with the Windows cert store (Avast re-signs HTTPS traffic)

import argparse
import json
import re
from datetime import date, timedelta
from pathlib import Path
from urllib.parse import urlparse

from dotenv import load_dotenv
from pydantic import BaseModel, Field, field_validator

load_dotenv()  # GOOGLE_API_KEY and TAVILY_API_KEY

from langchain.agents import create_agent
from langchain.agents.middleware import ModelFallbackMiddleware, ToolCallLimitMiddleware
from langchain.agents.structured_output import ToolStrategy
from langchain_core.messages import HumanMessage
from langchain_google_genai import ChatGoogleGenerativeAI
from langchain_tavily import TavilySearch

DEFAULT_TOPIC = "South African credit and lending"
SOURCES = [  # the central bank, Treasury, Stats SA, the credit regulator and five newsrooms
    "resbank.co.za", "treasury.gov.za", "statssa.gov.za", "ncr.org.za",
    "businesslive.co.za", "moneyweb.co.za", "dailymaverick.co.za", "news24.com", "iol.co.za",
]
DIGESTS = Path(__file__).parent / "digests"
SYSTEM_PROMPT = (
    "You write news digests for a South African credit analyst. In your first reply, run "
    "3 searches at once, each on a different part of the topic, for example interest rates, "
    "household debt and banks. Then write the digest from what they return, without "
    "searching again. Use only what the search results say: take each story's headline, URL "
    "and published date from its result. Keep only stories that matter for credit in "
    "South Africa: lending, interest rates, inflation, household and company debt, "
    "defaults, banks and their regulation. Put the most important story first."
)


class NewsItem(BaseModel):
    """One story from a South African source."""

    headline: str = Field(description="The headline as published")
    outlet: str = Field(description="Who published it, e.g. Moneyweb or the South African Reserve Bank")
    published: date = Field(description="The date it was published, from its search result, as YYYY-MM-DD")
    url: str = Field(description="Its URL, exactly as the search returned it")
    summary: str = Field(description="Two sentences on what it reports")
    why_it_matters: str = Field(
        description="One or two sentences on what it means for credit: lenders, borrowers, rates or defaults"
    )

    @field_validator("url")
    @classmethod
    def from_a_listed_source(cls, url: str) -> str:
        host = urlparse(url).hostname or ""
        if not any(host == domain or host.endswith("." + domain) for domain in SOURCES):
            raise ValueError(f"{url} is not from one of these sources: {', '.join(SOURCES)}")
        return url


class Digest(BaseModel):
    """The finished digest."""

    items: list[NewsItem] = Field(description="The stories, most important first")
    takeaway: str = Field(
        description="Two or three sentences on what the stories together mean for credit in South Africa"
    )


class SearchQuery(BaseModel):
    query: str = Field(description="What to search for, in a few plain words")


def search_tool(days: int) -> TavilySearch:
    """Tavily news search, held to SOURCES and the smallest window that covers `days`.

    The model can only send a query: any sites or dates it adds are dropped. A date of
    its own would also make Tavily refuse the search, as it can't be set with a window.
    """
    window = "day" if days <= 1 else "week" if days <= 7 else "month" if days <= 31 else "year"
    return TavilySearch(
        args_schema=SearchQuery, include_domains=SOURCES, topic="news", time_range=window,
        search_depth="advanced", max_results=10,  # "basic" often found 1 story per search
    )


def make_agent(model, days: int, *middleware):
    search = search_tool(days)
    return create_agent(
        model=model,
        tools=[search],
        system_prompt=SYSTEM_PROMPT,
        # The digest arrives as a tool call checked against the schema: a bad URL or
        # date goes back to the model with the error, for it to fix.
        response_format=ToolStrategy(Digest),
        # A 4th search is refused, so the model has to answer with what it has.
        middleware=[*middleware, ToolCallLimitMiddleware(tool_name=search.name, run_limit=3)],
    )


def url_key(url: str) -> str:
    """The URL without case or punctuation, so a copy with _ for - still matches."""
    return re.sub(r"[\W_]+", "", url.lower())


def found_urls(messages) -> dict[str, str]:
    """Every URL the searches returned, keyed by url_key."""
    found = {}
    for message in messages:
        if message.type == "tool":
            try:
                results = json.loads(message.content)["results"]
            except (ValueError, KeyError, TypeError):  # an error, the search limit or the digest itself
                continue
            found.update((url_key(result["url"]), result["url"]) for result in results)
    return found


def run(agent, topic: str, days: int, today: date) -> Digest:
    since = today - timedelta(days=days)
    question = f"Write a digest of {topic} news published from {since} to {today}."
    result = agent.invoke({"messages": [HumanMessage(question)]})
    found, digest = found_urls(result["messages"]), result["structured_response"]
    kept = []
    for item in digest.items:
        # Keep a story only if a search returned it, with the search's exact URL (the model
        # has typed _ for -), and only inside the window: Tavily's is a day, week, month or year.
        url = found.get(url_key(item.url))
        if url and since <= item.published <= today:
            item.url = url
            kept.append(item)
    if dropped := len(digest.items) - len(kept):
        print(f"Dropped {dropped} stories that no search returned or that fall outside {since} to {today}")
    digest.items = kept
    return digest


def write_digest(digest: Digest, topic: str, days: int, today: date, folder: Path = DIGESTS) -> Path:
    lines = [
        f"# {topic}: news digest",
        "",
        f"{today.day} {today:%B %Y} · the last {days} days · South African sources only",
        "",
        f"**Takeaway:** {digest.takeaway}",
    ]
    for n, item in enumerate(digest.items, 1):
        lines += [
            "",
            f"## {n}. [{item.headline}]({item.url})",
            "",
            f"{item.outlet} · {item.published.day} {item.published:%B %Y}",
            "",
            item.summary,
            "",
            f"**Why it matters for credit:** {item.why_it_matters}",
        ]
    folder.mkdir(exist_ok=True)
    path = folder / f"{today}-{re.sub(r'[^a-z0-9]+', '-', topic.lower()).strip('-')}.md"
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def main():
    parser = argparse.ArgumentParser(description="Write a sourced digest of recent South African credit and economic news.")
    parser.add_argument("topic", nargs="?", default=DEFAULT_TOPIC, help=f'what to cover (default: "{DEFAULT_TOPIC}")')
    parser.add_argument("--days", type=int, default=7, help="how many days back to look (default: 7)")
    args = parser.parse_args()
    if args.days < 1:
        parser.error("--days must be 1 or more")

    # Gemini's free tier. Its models are often busy (503): each gets 2 tries,
    # then the fallback middleware hands the call to the next model.
    model = ChatGoogleGenerativeAI(model="gemini-3.5-flash-lite", max_retries=2)
    fallback = ModelFallbackMiddleware(
        ChatGoogleGenerativeAI(model="gemini-3.1-flash-lite", max_retries=2),
        ChatGoogleGenerativeAI(model="gemini-3.5-flash", max_retries=2),
    )
    today = date.today()
    digest = run(make_agent(model, args.days, fallback), args.topic, args.days, today)
    path = write_digest(digest, args.topic, args.days, today)
    print(f"{len(digest.items)} stories written to {path}")


if __name__ == "__main__":
    main()
