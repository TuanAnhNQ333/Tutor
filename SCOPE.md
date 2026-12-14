# Scope extraction: use cases and ERD → Tutor-X

This is the product filter for `Project/Tutor-X`. The diagrams describe the required workflows; names or features appearing only in the broad DeepTutor source tree are not requirements for this application.

## Use case matrix

| UC | Required workflows | Backend routes/modules | Frontend page |
|---|---|---|---|
| UC1 — Trò chuyện với gia sư | chat, ask clarification and reply, RAG lookup, regenerate, cancel, create/open/delete conversation sessions | `backend/app/main.py`: `/api/turns`, `/api/sessions`; `backend/app/ai.py` | Conversation and sessions panel |
| UC2 — Giải bài chuyên sâu | detailed solve, stop, adjust direction through a follow-up | `/api/turns` capability `deep_solve` | Deep solve page |
| UC3 — Nghiên cứu chuyên sâu | create topic outline, edit/confirm outline, continue report, stop | `/api/turns` capability `deep_research`, `/confirm-outline`, `/cancel` | Research page and outline review |
| UC4 — Quản lý cơ sở tri thức | list/create/delete, upload and process files, status, default KB, link local source folder, RAG configuration, connect external RAG | `/api/knowledge-bases/*` | Knowledge page |
| UC5 — Sinh câu hỏi luyện tập | generate by topic/PDF, choose count/difficulty/type, answer/check, save to notebook, follow-up, sample PDF | `/api/turns` capability `deep_question`; `/api/question-notebook` | Practice page |
| UC6 — Quản lý bộ nhớ | view/edit/update/delete learning memory | `/api/memory*` | Memory page |
| General — Account/Admin | register/login/logout, admin user list/create/change role/delete | `/api/auth/*` | Login and account page |

## ERD tables

`backend/app/database.py` owns the SQLite schema. It implements the diagram's entities and links: `users` → `knowledge_bases` → `documents`; `users` → `sessions` → `messages` → `turns` → `turn_events`; `users` → `learning_memories`; `users` → `notebook_entries` ↔ `notebook_categories` through `notebook_entry_categories`; and `assessment_attempts` linked to users/sessions and optionally notebook entries.

## Filtered source packages

The broad source folder `Project/Code` has 1,359 Python files and includes substantial features outside these diagrams. The standalone Tutor-X folder does not copy that tree. The required behavior is implemented in these focused modules:

- `backend/app/main.py`: use-case API and application orchestration.
- `backend/app/ai.py`: OpenAI-compatible adapter and offline demo responder.
- `backend/app/database.py`: ERD-based persistence.
- `backend/app/security.py`: password hashing, cookie sessions and admin authorization.
- `frontend/index.html`, `frontend/style.css`, `frontend/app.js`: static web UI mapped to the use cases; FastAPI serves these files from the same origin as the API.

## Explicitly out of scope

Voice/audio, video learning, book/course study, co-writer, partner integrations, MCP/CLI tools, plugin and skill management, image/video generation, and visualization tools in `Project/Code` are not copied because no submitted UC requires them. General-purpose session, RAG, storage, LLM and parsing behavior is represented only to the extent needed by the UCs.

## Demo-mode boundaries

Offline mode exercises navigation, data persistence, CRUD, turn statuses, research outline approval, cancellation, PDF upload and notebook/memory operations. Its answers and questions are examples. Real model output requires LLM credentials. Local RAG uses lexical retrieval; external RAG uses a configurable LightRAG-style `/query` adapter. OCR for image-only PDFs is not implemented.
