# Text2ES Agent for Scientific Data Search

`text2es_search/` contains the application code, tests, and documentation. Local datasets and generated runtime state are intentionally kept outside the Python package so the repository can be pushed to GitHub without large data files.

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

More detailed API and deployment notes are in `text2es_search/docs/README.md`.
