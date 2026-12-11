# Pipeline

`python -m pipeline.ingest` loads new files from `data/incoming/` into Postgres and rebuilds the clean tables. GitHub Actions runs it on every push that changes the data or this code: see [`.github/workflows/pipeline.yml`](../.github/workflows/pipeline.yml). The main [README](../README.md#how-to-run-the-pipeline) explains how to run it and what it prints. I didn't use n8n.
