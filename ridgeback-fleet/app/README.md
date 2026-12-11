# App

The dashboard and the chat, as one Streamlit app. Run it from the repo root with `streamlit run app/streamlit_app.py`. The main [README](../README.md#how-to-run-the-app) explains how to set it up and where it's hosted.

- `streamlit_app.py`: the two pages. **Dashboard** shows run hours, safety events per 100 run hours, drivers, machines and data quality, filtered by branch. **Ask the data** answers questions in plain English and shows the SQL it ran.
- `agent.py`: the chat agent. Claude Haiku 5.5 through OpenRouter, with one tool that runs a read-only SQL query. A free model takes over when a call to Haiku fails.
- `reader_role.sql`: the grants for `app_reader`, the database role the app connects as. It can only read.
- `requirements.txt`: the app's packages. Streamlit Community Cloud installs this file, not the pipeline's.

The five test questions, the chat's answers and how each was checked are in [`docs/chat_results.md`](../docs/chat_results.md).
