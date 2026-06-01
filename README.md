# Text2ES Agent for Scientific Data Search

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](LICENSE)
![Python](https://img.shields.io/badge/Python-3.x-3776AB?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-Backend-009688?logo=fastapi&logoColor=white)
![Elasticsearch](https://img.shields.io/badge/Elasticsearch-Search-005571?logo=elasticsearch&logoColor=white)
![SQLite](https://img.shields.io/badge/SQLite-State-003B57?logo=sqlite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Services-2496ED?logo=docker&logoColor=white)

Text2ES Agent for Scientific Data Search is a FastAPI backend for importing template-driven scientific records, indexing searchable fields, retrieving source records and attachments, and answering natural-language data queries through a controlled Text2ES agent workflow.

## Tech Stack

- Python, FastAPI, Uvicorn, Pydantic
- SQLite for local state and conversation history
- Elasticsearch or in-memory indexing for search
- Local filesystem or RustFS/S3-compatible object storage
- OpenAI-compatible LLM APIs for Text2ES planning and response generation

## Local Directory Layout

```text
Text2ES/
  text2es_search/     # source code, tests, docs
  data/                  # local import data, ignored by Git
  runtime/               # SQLite state and object store, ignored by Git
  datasets(small)/       # optional local dataset copy, ignored by Git
```

The default app configuration reads from:

- `data/export_18withFiles`
- `data/media`
- `runtime/state.sqlite3`
- `runtime/object_store`

Override these with `EXPORT_ROOT`, `MEDIA_ROOT`, `APP_DB_PATH`, and `OBJECT_STORAGE_ROOT` when data lives elsewhere.

## Run Locally

```bash
cd text2es_search
python -m pip install -r requirements.txt
USE_IN_MEMORY_INDEX=true OBJECT_STORAGE_BACKEND=localfs python .
```

## Traceable Evaluation

The project also includes a traceable curriculum-evaluation sidecar for Text2ES Agent experiments. It can generate oracle-checked tasks, run `agent_query` in debug mode, score runs, classify failures, build skill memory, plan curriculum rounds, and export learning-curve metrics.

```bash
cd text2es_search
PYTHONPATH=. python -m evaluation.cli --experiment-id exp_demo generate-tasks --limit 50
PYTHONPATH=. python -m evaluation.cli --experiment-id exp_demo export-metrics
```

See `text2es_search/docs/evaluation-framework.md` for the framework design and trace semantics, and `text2es_search/docs/evaluation-experiment-manual.md` for a step-by-step experiment workflow.

More detailed API and deployment notes are in `text2es_search/docs/overview.md`.

## License

This project is licensed under the MIT License.
