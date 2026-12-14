# Tutor-X

Tutor-X is a standalone app scoped to the submitted use cases and ERD. Its frontend is plain HTML, CSS and JavaScript served by the FastAPI backend; Python handles API, business logic and SQLite only. The original `Project/Code` tree remains unchanged.

## Run the web demo

From this folder, with Python 3.11 or newer:

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r backend/requirements.txt
python -m uvicorn backend.app.main:app --reload --port 8000
```

Open `http://localhost:8000`. The same backend serves `frontend/index.html`, `style.css`, and `app.js`. API documentation is at `http://localhost:8000/docs`; health is `http://localhost:8000/api/health`.

The first launch seeds two local demo accounts:

| Role | Email | Password |
|---|---|---|
| Student | `student@tutorx.local` | `tutorx-demo` |
| Admin | `admin@tutorx.local` | `tutorx-demo` |

Change these passwords or remove the seed logic before exposing the app to a network. User registration is also available from the login page.

## AI providers and demo mode

Chat and solve use the configured OpenAI-compatible chat-completions endpoint. A hosted provider needs its API key. Ollama works locally without a key. This project has `.env` prepared with Ollama defaults; edit it to change provider URL, key, or model. FastAPI loads `.env` at startup, so restart it after changing these values. If no provider is configured, Tutor-X stays in offline demo mode; if a configured endpoint is unreachable or rejects the request, the turn now reports the provider error instead of returning a fake answer.

Ollama setup (Ollama is installed separately from Tutor-X; run these in separate VS Code terminals):

```bash
ollama serve
```

In another terminal, run `ollama pull qwen2.5:3b`; then start Tutor-X using the run commands above. The defaults target `http://localhost:11434/v1` with model `qwen2.5:3b`. To use a hosted API instead, change the URL/model and enter its key in `.env`. PDF text extraction uses `pypdf`; scanned PDFs need OCR, which this first release does not include.

Uploaded documents are indexed as local text and retrieved by keyword overlap. An optional OpenAI-compatible embeddings endpoint can be configured for a knowledge base in the web UI; it embeds uploads and uses cosine similarity at retrieval. A configured external LightRAG knowledge base is queried at `{server_url}/query` with `query` and `mode` fields. Provider-specific endpoints may need a small adapter if a server uses a different contract.

Each imported document is also split into overlapping text chunks to improve retrieval from long files. PDF and knowledge-base uploads are limited to 20 MB per file. Turn polling sends an event cursor (`?after=`) so the browser fetches only new events. SQLite uses WAL mode; login, registration, and turn creation have lightweight per-process rate limits. For HTTPS deployment, set `TUTORX_COOKIE_SECURE=true`; expired login sessions are cleaned at startup and hourly.

## Use case and ERD coverage

| Design item | Tutor-X implementation |
|---|---|
| UC1 Chat with tutor | `chat` turns, follow-up clarification for underspecified prompts, regenerate from the last prompt, cancel, RAG selection, session list/open/delete |
| UC2 Deep solve | `deep_solve` turns, step-by-step LLM prompt, cancel, follow-up adjustment within the same session |
| UC3 Deep research | outline preview, editable confirmation, report generation, cancel |
| UC4 Knowledge base | create/list/delete, upload/index PDF/TXT/MD, list/delete documents, status, default KB, link allowed local folder, configure RAG and embeddings, connect external RAG |
| UC5 Practice questions | generate by topic or extracted PDF text, answer/check, save/delete notebook entries, follow-up question, sample PDF download |
| UC6 Learning memory | list/edit/delete memory, summarize learning history into memory |
| General use case | sign up/sign in/out, user profile, admin create/list/change-role/delete |
| ERD core | users, knowledge bases, documents, sessions, messages, turns, turn events, learning memories, notebook entries/categories, assessment attempts |

Scope-to-code table and explicit out-of-scope list are in [SCOPE.md](SCOPE.md).

## Project layout

```text
Tutor-X/
├── backend/app/       # SQLite, auth, AI adapter and REST API
├── frontend/          # Plain HTML, CSS and JavaScript
├── data/              # Created at runtime; database and allowed imports
├── .env.example
└── SCOPE.md            # Use-case, ERD and source-code extraction map
```

`Project/Code` is the source inspected for the existing implementation. This new directory intentionally includes only the Tutor-X product implementation; it does not vendor unrelated DeepTutor tools such as voice, video, partner integrations, co-writer, MCP or CLI apps.
