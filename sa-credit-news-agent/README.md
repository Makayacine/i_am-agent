# SA credit news agent

An AI agent that finds recent South African credit and economic news and writes a short, sourced digest, so a credit analyst can catch up on the week in a few minutes. Built with LangChain, Gemini and Tavily.

## What it does

- Searches nine South African sources and nothing else: the Reserve Bank, National Treasury, Stats SA, the National Credit Regulator, BusinessLive, Moneyweb, Daily Maverick, News24 and IOL.
- Keeps the stories that matter for credit: lending, interest rates, inflation, household and company debt, defaults, banks and their regulation.
- Writes each story up with its headline, outlet, date and link, a two-sentence summary and why it matters for credit, then adds one takeaway for them all.
- Saves the digest as markdown in `digests/YYYY-MM-DD-<topic>.md`.

## Example

A real run on 11 December 2026 with the defaults (`uv run agent.py`) found five stories: see [the whole digest](digests/2026-12-11-south-african-credit-and-lending.md). Its takeaway and story 5:

> **Takeaway:** South African credit conditions face a tight monetary environment as the SARB maintains a hawkish stance amid persistent inflation risks. Concurrently, regulatory authorities are tightening oversight on restructured debt, while positive sovereign credit trajectory and stable banking capital allow institutions to facilitate strategic corporate, municipal, and structured note lending.
>
> **5. [Why eThekwini Municipality needs a R2 billion loan?](https://iol.co.za/news/south-africa/2026-12-11-why-ethekwini-municipality-needs-a-r2-billion-loan)**
>
> IOL · 11 December 2026
>
> eThekwini Municipality council voted to secure R2 billion in capital expenditure loans from FNB, Standard Bank, and the International Finance Corporation. The commercial bank loans cover R500 million each over a 10-year term, while the IFC provides a R1 billion 15-year facility.
>
> **Why it matters for credit:** Highlights commercial banks' willingness to extend long-term credit to major local government entities for municipal capital spending, despite high local municipality debtor books.

The digest was checked against the text each search returned. Every link, date and figure matches. Three phrases go further than their sources:

- story 1's last sentence adds a rule for exposures already in default;
- story 2 gives the fuel-price jump as the reason three MPC members wanted a hike;
- the takeaway's "stable banking capital" comes from none of the five stories.

The summaries are a small model's reading, so check the link before relying on one.

## Run it

You need [uv](https://docs.astral.sh/uv/), a Gemini API key (free, from Google AI Studio) and a Tavily API key (free plan).

```powershell
uv sync
Copy-Item .env.example .env   # then put your two keys in .env
uv run agent.py                                          # South African credit and lending, the last 7 days
uv run agent.py "home loans and property finance" --days 30
```

The file name comes from the date and the topic, so a second run on the same day and topic replaces the file.

## How it works

The agent is LangChain's `create_agent` with one tool, Tavily search, and a fixed shape for its answer: the `Digest` schema in `agent.py`. The prompt asks the model to run its 3 searches at once, each on a different part of the topic, and then write the digest, so a run can take as few as two Gemini calls.

- **The search is fixed in code:** South African sources only, news only, a window that covers `--days`, and Tavily's advanced depth. The model can only send a query; any sites or dates it adds are dropped. A date of its own would also make Tavily refuse the search, because Tavily won't take a date together with a window.
- **Each story is checked twice:**
  - The schema refuses a link to any other site, and LangChain hands the error back to the model to fix.
  - The code then keeps only the stories a search actually returned, inside the window, with the search's exact link. In testing, Gemini once typed underscores for the hyphens in a link, which broke it; this check puts the real link back.
- **Limits:**
  - At most 3 searches a run: a 4th is refused, and the model has to answer with what it has.
  - Free Gemini models are often busy, so each gets 2 tries before the next one takes over: `gemini-3.5-flash-lite`, then `gemini-3.1-flash-lite`, then `gemini-3.5-flash`. If all three are busy, try again a few minutes later.

## Tests

```powershell
uv run pytest
```

Five tests, all offline: a scripted model stands in for Gemini and a stub for Tavily, so they need no keys. They check that:

- a story from any other site is refused;
- the markdown file comes out as expected;
- the model can only send a query, so Tavily always gets the South African sources and never a date of the model's;
- only stories a search returned, inside the window, are kept, with their exact links;
- `--days` maps to the smallest window Tavily offers that covers it.

## Built on

The agent loop follows the search-agent lesson of Eden Marco's LangChain & LangGraph course on Udemy: `create_agent` with Tavily search and a structured response. His code is at [emarco177/langchain-course](https://github.com/emarco177/langchain-course) (branch `project/search-agent`), under Apache-2.0. `agent.py` started from that lesson's `main.py`. The rest is new: the task, the South African sources, the date window, the schema, the checks, the digest file, the command line and the tests. [NOTICE](NOTICE) lists the changes.

## AI tools used

- **Claude Code** (Anthropic) wrote most of the code, the tests and this README. It checked the Tavily and LangChain APIs against their docs, and the example digest against the search results it came from.
- **Gemini** (Google), through its free API, writes the digests.

## License

Apache-2.0: see [LICENSE](LICENSE) and [NOTICE](NOTICE).
