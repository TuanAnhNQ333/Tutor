"""End-to-end checks for the Tutor-X demo API. Start the API before running."""

from __future__ import annotations

import sys
import time
import uuid
from pathlib import Path

import requests


BASE = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8000"
SAMPLE = Path(__file__).resolve().parents[1] / "frontend" / "assets" / "sample-exam.pdf"
http = requests.Session()
checks: list[str] = []


def check(name: str, condition: bool) -> None:
    if not condition:
        raise RuntimeError(f"FAILED: {name}")
    checks.append(name)


def call(method: str, path: str, **kwargs):
    response = http.request(method, BASE + path, timeout=45, **kwargs)
    if not response.ok:
        raise RuntimeError(f"{method} {path}: {response.status_code} {response.text}")
    return response.json() if response.content else None


def poll_turn(turn_id: str, accepted: set[str], timeout: int = 20):
    deadline = time.time() + timeout
    while time.time() < deadline:
        result = call("GET", f"/api/turns/{turn_id}")
        if result["status"] in accepted:
            return result
        time.sleep(0.1)
    raise RuntimeError(f"Turn {turn_id} timed out; last status={result['status']}")


health = call("GET", "/api/health")
check("health + demo mode", health["ok"] and health["product"] == "Tutor-X")
login = call("POST", "/api/auth/login", json={"email": "student@tutorx.local", "password": "tutorx-demo"})
check("student login/cookie", login["user"]["role"] == "student" and bool(http.cookies))
check("authenticated profile", call("GET", "/api/auth/me")["email"] == "student@tutorx.local")

kb = call("POST", "/api/knowledge-bases", data={"name": f"smoke-{uuid.uuid4().hex[:6]}", "rag_provider": "local"})
kb_id = kb["id"]
upload = http.post(BASE + f"/api/knowledge-bases/{kb_id}/upload", files={"files": ("notes.txt", b"Gia su Tutor-X va co so tri thuc hoc tap.", "text/plain")}, timeout=30)
check("create knowledge base + upload", upload.ok)
docs = call("GET", f"/api/knowledge-bases/{kb_id}/files")["items"]
check("document listing", len(docs) == 1 and docs[0]["processing_status"] == "ready")
call("PUT", f"/api/knowledge-bases/default/{kb_id}")
kb_list = call("GET", "/api/knowledge-bases")["items"]
check("default knowledge base", next(row for row in kb_list if row["id"] == kb_id)["is_default"] == 1)
call("PUT", f"/api/knowledge-bases/{kb_id}/config", json={"rag_provider": "local", "external_server_url": "", "external_api_key": "demo-key", "embedding_base_url": "https://embedding.example/v1", "embedding_api_key": "embed-key", "embedding_model": "demo-embedding"})
saved = call("GET", f"/api/knowledge-bases/{kb_id}/config")
call("PUT", f"/api/knowledge-bases/{kb_id}/config", json={"rag_provider": "local", "external_server_url": "", "external_api_key": "__KEEP__", "embedding_base_url": saved["embedding_base_url"], "embedding_api_key": "__KEEP__", "embedding_model": saved["embedding_model"]})
saved = call("GET", f"/api/knowledge-bases/{kb_id}/config")
check("RAG + embedding config and secret preservation", saved["rag_provider"] == "local" and saved["has_external_api_key"] and saved["has_embedding_api_key"] and saved["embedding_model"] == "demo-embedding")

chat = call("POST", "/api/turns", json={"capability": "chat", "content": "Giải thích khóa ngoại trong cơ sở dữ liệu", "knowledge_base_ids": [kb_id]})
chat_done = poll_turn(chat["turn_id"], {"completed"})
check("chat + retrieval", any(e["type"] == "content" for e in chat_done["events"]))
solve = call("POST", "/api/turns", json={"capability": "deep_solve", "content": "Tính tổng 1 + 1 và giải thích từng bước"})
check("deep solve", poll_turn(solve["turn_id"], {"completed"})["status"] == "completed")

clarify = call("POST", "/api/turns", json={"capability": "chat", "content": "Giúp tôi"})
waiting = poll_turn(clarify["turn_id"], {"awaiting_reply"})
check("chat clarification prompt", any(e["type"] == "wait_for_input" for e in waiting["events"]))
call("POST", f"/api/turns/{clarify['turn_id']}/reply", json={"content": "Mình muốn hiểu về khóa ngoại trong SQL"})
check("clarification reply", poll_turn(clarify["turn_id"], {"completed"})["status"] == "completed")

research = call("POST", "/api/turns", json={"capability": "deep_research", "content": "Ứng dụng cơ sở dữ liệu quan hệ trong hệ thống học tập"})
outline = poll_turn(research["turn_id"], {"awaiting_outline"})
check("research outline preview", len(outline["outline"]) >= 3)
call("POST", f"/api/turns/{research['turn_id']}/confirm-outline", json={"outline": outline["outline"]})
check("research report after confirmation", poll_turn(research["turn_id"], {"completed"})["status"] == "completed")

quiz = call("POST", "/api/turns", json={"capability": "deep_question", "content": "Cơ sở dữ liệu quan hệ", "config": {"num_questions": 3, "difficulty": "Dễ", "question_types": ["choice"]}, "attachment_text": "Bảng, khóa chính, khóa ngoại"})
quiz_done = poll_turn(quiz["turn_id"], {"completed"})
questions = quiz_done["questions"]
check("practice question generation", len(questions) == 3)
notebook_before = len(call("GET", "/api/question-notebook")["items"])
entry = call("POST", "/api/question-notebook", json={**questions[0], "session_id": quiz["session_id"]})
check("save question notebook entry", entry["ok"] and len(call("GET", "/api/question-notebook")["items"]) == notebook_before + 1)
call("DELETE", f"/api/question-notebook/{entry['id']}")
check("delete notebook entry", len(call("GET", "/api/question-notebook")["items"]) == notebook_before)
check("PDF sample exists", SAMPLE.is_file() and SAMPLE.stat().st_size > 1000)

memory = call("POST", "/api/memory/update")
memories = call("GET", "/api/memory")["items"]
check("memory update + view", memory["ok"] and len(memories) == 1)
call("PUT", f"/api/memory/{memories[0]['id']}", json={"memory_content": "Đang học cơ sở dữ liệu SQL."})
check("memory edit", call("GET", "/api/memory")["items"][0]["memory_content"] == "Đang học cơ sở dữ liệu SQL.")
call("DELETE", f"/api/memory/{memories[0]['id']}")

sessions = call("GET", "/api/sessions")["sessions"]
sid = chat["session_id"]
check("session management/history", any(row["id"] == sid for row in sessions) and len(call("GET", f"/api/sessions/{sid}")["messages"]) >= 2)
cancel = call("POST", "/api/turns", json={"capability": "deep_research", "content": "Hủy lượt nghiên cứu kiểm tra chức năng dừng"})
poll_turn(cancel["turn_id"], {"awaiting_outline"})
call("POST", f"/api/turns/{cancel['turn_id']}/cancel")
check("cancel turn", poll_turn(cancel["turn_id"], {"cancelled"})["status"] == "cancelled")

admin_http = requests.Session()
admin_http.post(BASE + "/api/auth/login", json={"email": "admin@tutorx.local", "password": "tutorx-demo"}, timeout=20).raise_for_status()
admin_http.get(BASE + "/api/auth/users", timeout=20).raise_for_status()
new_user = admin_http.post(BASE + "/api/auth/users", json={"email": f"new-{uuid.uuid4().hex[:8]}@example.test", "password": "secure-demo-pass", "full_name": "Smoke User", "role": "student"}, timeout=20)
check("admin user list/create", new_user.status_code == 201)
user_id = new_user.json()["id"]
admin_http.put(BASE + f"/api/auth/users/{user_id}/role", json={"role": "admin"}, timeout=20).raise_for_status()
admin_http.delete(BASE + f"/api/auth/users/{user_id}", timeout=20).raise_for_status()
check("admin change role/delete", True)

call("DELETE", f"/api/knowledge-bases/{kb_id}")
call("DELETE", f"/api/sessions/{sid}")
call("POST", "/api/auth/logout")
check("logout", not http.cookies.get("tutorx_session"))

print(f"Tutor-X smoke check: {len(checks)} checks passed")
for name in checks:
    print(f"- {name}")
