# i_am-agent

AI agent projects, one per folder. Each folder has its own README, setup and tests.

## [SA credit news agent](sa-credit-news-agent/)

An agent that searches nine South African sources, including the Reserve Bank, Treasury, Stats SA, the National Credit Regulator and five news sites. It writes a short digest of recent credit news, with a link for every story. Built with LangChain, Gemini and Tavily.

The agent loop follows the search-agent lesson of Eden Marco's LangChain course. The folder's README says what came from the course and what's new.

## [Ridgeback Fleet](ridgeback-fleet/)

A take-home assessment, revised after review. A pipeline loads daily fleet telemetry files into PostgreSQL. A Streamlit app shows a dashboard and a chat that answers questions about the fleet by running read-only SQL. Built with Python, PostgreSQL, LangChain, Streamlit and GitHub Actions. The chat runs on Claude Haiku 5.5, with a free fallback model.

[Live app](https://ridgeback-fleet.streamlit.app) · [Walkthrough video](https://youtu.be/j6w1HMpzJp8)

This folder is a copy of [Makayacine/ridgeback-fleet](https://github.com/Makayacine/ridgeback-fleet) at commit `ebbc401`. That repo keeps the history, and the live app and its GitHub Actions pipeline run from there.

## AI tools used

Claude Code (Anthropic) wrote this README and much of the code in both projects. Each project's README says what it did there.
