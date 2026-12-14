from __future__ import annotations

import os
import sqlite3
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator


DATA_DIR = Path(os.getenv("TUTORX_DATA_DIR", Path(__file__).resolve().parents[2] / "data"))
DB_PATH = DATA_DIR / "tutorx.sqlite3"

SCHEMA = """
PRAGMA foreign_keys=ON;
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY AUTOINCREMENT, email TEXT NOT NULL UNIQUE, password_hash TEXT NOT NULL,
 full_name TEXT NOT NULL DEFAULT '', role TEXT NOT NULL DEFAULT 'student', is_active INTEGER NOT NULL DEFAULT 1,
 created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS auth_sessions (
 token_hash TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 expires_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS knowledge_bases (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 name TEXT NOT NULL, rag_provider TEXT NOT NULL DEFAULT 'local', external_server_url TEXT NOT NULL DEFAULT '',
 external_api_key TEXT NOT NULL DEFAULT '', embedding_base_url TEXT NOT NULL DEFAULT '',
 embedding_api_key TEXT NOT NULL DEFAULT '', embedding_model TEXT NOT NULL DEFAULT '',
 is_default INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL,
 UNIQUE(user_id, name)
);
CREATE TABLE IF NOT EXISTS documents (
 id INTEGER PRIMARY KEY AUTOINCREMENT, kb_id INTEGER NOT NULL REFERENCES knowledge_bases(id) ON DELETE CASCADE,
 title TEXT NOT NULL, source_type TEXT NOT NULL DEFAULT 'upload', source_uri TEXT NOT NULL DEFAULT '',
 content TEXT NOT NULL DEFAULT '', embedding_json TEXT NOT NULL DEFAULT '',
 processing_status TEXT NOT NULL DEFAULT 'ready', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS document_chunks (
 id INTEGER PRIMARY KEY AUTOINCREMENT, document_id INTEGER NOT NULL REFERENCES documents(id) ON DELETE CASCADE,
 chunk_index INTEGER NOT NULL, content TEXT NOT NULL, embedding_json TEXT NOT NULL DEFAULT '', UNIQUE(document_id,chunk_index)
);
CREATE TABLE IF NOT EXISTS sessions (
 id TEXT PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 title TEXT NOT NULL, created_at REAL NOT NULL, updated_at REAL NOT NULL, compressed_summary TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS messages (
 id INTEGER PRIMARY KEY AUTOINCREMENT, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 role TEXT NOT NULL, content TEXT NOT NULL, capability TEXT NOT NULL, metadata_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS turns (
 id TEXT PRIMARY KEY, session_id TEXT NOT NULL REFERENCES sessions(id) ON DELETE CASCADE,
 capability TEXT NOT NULL, status TEXT NOT NULL, plan_outline_json TEXT NOT NULL DEFAULT '[]', error TEXT NOT NULL DEFAULT '',
 created_at REAL NOT NULL, finished_at REAL
);
CREATE TABLE IF NOT EXISTS turn_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT, turn_id TEXT NOT NULL REFERENCES turns(id) ON DELETE CASCADE,
 type TEXT NOT NULL, stage TEXT NOT NULL DEFAULT '', content TEXT NOT NULL DEFAULT '', metadata_json TEXT NOT NULL DEFAULT '{}', created_at REAL NOT NULL
);
CREATE TABLE IF NOT EXISTS notebook_entries (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL, assessment_id INTEGER REFERENCES assessment_attempts(id) ON DELETE SET NULL,
 origin_type TEXT NOT NULL DEFAULT 'conversation', origin_ref TEXT NOT NULL DEFAULT '', turn_id TEXT NOT NULL DEFAULT '',
 question_id TEXT NOT NULL, question TEXT NOT NULL,
 question_type TEXT NOT NULL DEFAULT 'choice', options_json TEXT NOT NULL DEFAULT '{}', correct_answer TEXT NOT NULL DEFAULT '',
 explanation TEXT NOT NULL DEFAULT '', difficulty TEXT NOT NULL DEFAULT '', created_at REAL NOT NULL,
 UNIQUE(user_id, question_id)
);
CREATE TABLE IF NOT EXISTS notebook_categories (
 id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE
);
CREATE TABLE IF NOT EXISTS notebook_entry_categories (
 entry_id INTEGER NOT NULL REFERENCES notebook_entries(id) ON DELETE CASCADE,
 category_id INTEGER NOT NULL REFERENCES notebook_categories(id) ON DELETE CASCADE,
 PRIMARY KEY(entry_id, category_id)
);
CREATE TABLE IF NOT EXISTS learning_memories (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 category TEXT NOT NULL, memory_content TEXT NOT NULL, updated_at REAL NOT NULL,
 UNIQUE(user_id, category)
);
CREATE TABLE IF NOT EXISTS assessment_attempts (
 id INTEGER PRIMARY KEY AUTOINCREMENT, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 session_id TEXT REFERENCES sessions(id) ON DELETE SET NULL, topic TEXT NOT NULL DEFAULT '', questions_json TEXT NOT NULL DEFAULT '[]',
 score INTEGER NOT NULL DEFAULT 0, total INTEGER NOT NULL DEFAULT 0, created_at REAL NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_docs_kb ON documents(kb_id);
CREATE INDEX IF NOT EXISTS idx_document_chunks_doc ON document_chunks(document_id,chunk_index);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id, updated_at DESC);
CREATE INDEX IF NOT EXISTS idx_messages_session ON messages(session_id, id);
CREATE INDEX IF NOT EXISTS idx_turn_events ON turn_events(turn_id, id);
CREATE INDEX IF NOT EXISTS idx_notebook_user ON notebook_entries(user_id, created_at DESC);
"""


@contextmanager
def connect() -> Iterator[sqlite3.Connection]:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys=ON")
    conn.execute("PRAGMA synchronous=NORMAL")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db() -> None:
    with connect() as db:
        db.execute("PRAGMA journal_mode=WAL")
        db.executescript(SCHEMA)
        # Evolve local demo databases created by earlier Tutor-X revisions.
        migrations = {
            "knowledge_bases": {
                "embedding_base_url": "TEXT NOT NULL DEFAULT ''",
                "embedding_api_key": "TEXT NOT NULL DEFAULT ''",
                "embedding_model": "TEXT NOT NULL DEFAULT ''",
            },
            "documents": {"embedding_json": "TEXT NOT NULL DEFAULT ''"},
            "document_chunks": {"embedding_json": "TEXT NOT NULL DEFAULT ''"},
            "assessment_attempts": {
                "score": "INTEGER NOT NULL DEFAULT 0",
                "total": "INTEGER NOT NULL DEFAULT 0",
            },
        }
        for table, columns in migrations.items():
            existing = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
            for column, definition in columns.items():
                if column not in existing:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")
        db.execute("DELETE FROM auth_sessions WHERE expires_at<=?", (time.time(),))
