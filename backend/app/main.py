from __future__ import annotations

import asyncio
from collections import defaultdict, deque
import hashlib
import json
import os
import re
import secrets
import time
import urllib.error
import urllib.request
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from dotenv import load_dotenv
from fastapi import Depends, FastAPI, File, Form, HTTPException, Request, UploadFile, status
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

load_dotenv(Path(__file__).resolve().parents[2] / ".env")

from .ai import LLMError, complete, cosine_similarity, default_outline, embed_text, llm_configured, make_questions, stream_complete
from .database import DATA_DIR, connect, init_db
from .security import COOKIE_NAME, admin_user, current_user, hash_password, issue_session, verify_password


JOBS: dict[str, dict[str, Any]] = {}
WAITERS: dict[str, asyncio.Future] = {}
RATE_BUCKETS: dict[tuple[str, str], deque[float]] = defaultdict(deque)


async def _cleanup_expired_sessions() -> None:
    while True:
        await asyncio.sleep(3600)
        with connect() as db:
            db.execute("DELETE FROM auth_sessions WHERE expires_at<=?", (time.time(),))


@asynccontextmanager
async def lifespan(_: FastAPI):
    init_db()
    cleanup_task = asyncio.create_task(_cleanup_expired_sessions())
    with connect() as db:
        if not db.execute("SELECT 1 FROM users WHERE email=?", ("admin@tutorx.local",)).fetchone():
            now = time.time()
            db.execute("INSERT INTO users(email,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?)",
                       ("admin@tutorx.local", hash_password("tutorx-demo"), "Tutor-X Admin", "admin", now))
            db.execute("INSERT INTO users(email,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?)",
                       ("student@tutorx.local", hash_password("tutorx-demo"), "Học viên Demo", "student", now))
    yield
    for job in list(JOBS.values()):
        task = job.get("task")
        if task and not task.done():
            task.cancel()
    await asyncio.gather(*(job["task"] for job in JOBS.values() if job.get("task")), return_exceptions=True)
    cleanup_task.cancel()
    await asyncio.gather(cleanup_task, return_exceptions=True)


app = FastAPI(title="Tutor-X API", version="1.0.0", lifespan=lifespan)


@app.middleware("http")
async def limit_sensitive_requests(request: Request, call_next):
    limits = {"/api/auth/login": 10, "/api/auth/register": 5, "/api/turns": 30}
    limit = limits.get(request.url.path) if request.method == "POST" else None
    if limit:
        key = (request.client.host if request.client else "unknown", request.url.path)
        now, bucket = time.monotonic(), RATE_BUCKETS[key]
        while bucket and bucket[0] < now - 60:
            bucket.popleft()
        if len(bucket) >= limit:
            return JSONResponse({"detail": "Bạn thao tác quá nhanh. Vui lòng thử lại sau một phút."}, status_code=429)
        bucket.append(now)
    return await call_next(request)


class RegisterBody(BaseModel):
    email: str = Field(min_length=3, max_length=255)
    password: str = Field(min_length=8, max_length=200)
    full_name: str = Field(default="", max_length=160)


class LoginBody(BaseModel):
    email: str
    password: str


class ProfileBody(BaseModel):
    full_name: str = Field(min_length=1, max_length=160)


class TurnBody(BaseModel):
    session_id: str | None = None
    capability: str = "chat"
    content: str = Field(min_length=1, max_length=20000)
    config: dict[str, Any] = Field(default_factory=dict)
    knowledge_base_ids: list[int] = Field(default_factory=list)
    attachment_text: str = ""
    attachment_name: str = ""


class ContinueBody(BaseModel):
    content: str = ""
    outline: list[dict[str, str]] = Field(default_factory=list)


class UserBody(BaseModel):
    email: str
    password: str = Field(min_length=8)
    full_name: str = ""
    role: str = "student"


class MemoryBody(BaseModel):
    category: str = Field(min_length=1, max_length=100)
    memory_content: str = Field(min_length=1, max_length=10000)


class SearchKbBody(BaseModel):
    query: str = Field(min_length=1, max_length=2000)


class AssessmentBody(BaseModel):
    session_id: str | None = None
    topic: str = Field(default="", max_length=300)
    questions: list[dict[str, Any]] = Field(default_factory=list)
    score: int = Field(default=0, ge=0)
    total: int = Field(default=0, ge=0)


def _json(row: Any) -> dict[str, Any]:
    return dict(row) if row is not None else {}


def _own_kb(db, kb_id: int, user_id: int):
    row = db.execute("SELECT * FROM knowledge_bases WHERE id=? AND user_id=?", (kb_id, user_id)).fetchone()
    if not row:
        raise HTTPException(404, "Không tìm thấy kho tri thức.")
    return row


def _session(db, session_id: str | None, user_id: int, title: str) -> str:
    if session_id:
        row = db.execute("SELECT id FROM sessions WHERE id=? AND user_id=?", (session_id, user_id)).fetchone()
        if not row:
            raise HTTPException(404, "Không tìm thấy phiên học.")
        return session_id
    sid, now = str(uuid.uuid4()), time.time()
    db.execute("INSERT INTO sessions(id,user_id,title,created_at,updated_at) VALUES(?,?,?,?,?)",
               (sid, user_id, title[:100] or "Phiên học mới", now, now))
    return sid


def _emit(job: dict[str, Any], event_type: str, content: str = "", *, stage: str = "", metadata: dict[str, Any] | None = None):
    event = {"type": event_type, "content": content, "stage": stage, "metadata": metadata or {}, "created_at": time.time()}
    if job.get("turn_id"):
        with connect() as db:
            cur = db.execute("INSERT INTO turn_events(turn_id,type,stage,content,metadata_json,created_at) VALUES(?,?,?,?,?,?)",
                             (job["turn_id"], event_type, stage, content, json.dumps(metadata or {}, ensure_ascii=False), event["created_at"]))
            event["id"] = cur.lastrowid
    job["events"].append(event)


def _retrieve_hits(user_id: int, kb_ids: list[int], query: str) -> list[dict[str, Any]]:
    terms = {x.lower() for x in re.findall(r"[\wÀ-ỹ]{3,}", query)}
    if not kb_ids:
        return []
    with connect() as db:
        marks = ",".join("?" for _ in kb_ids)
        legacy = db.execute(f"""SELECT d.id,d.content FROM documents d JOIN knowledge_bases k ON k.id=d.kb_id
            WHERE k.user_id=? AND k.id IN ({marks}) AND d.processing_status='ready'
            AND NOT EXISTS (SELECT 1 FROM document_chunks c WHERE c.document_id=d.id)""",
            (user_id, *kb_ids)).fetchall()
        for doc in legacy:
            db.executemany("INSERT INTO document_chunks(document_id,chunk_index,content) VALUES(?,?,?)",
                           [(doc["id"], index, chunk) for index, chunk in enumerate(_document_chunks(doc["content"]))])
        rows = db.execute(f"""SELECT c.content,d.title,c.chunk_index,
            COALESCE(NULLIF(c.embedding_json,''),d.embedding_json) AS embedding_json
            FROM document_chunks c
            JOIN documents d ON d.id=c.document_id JOIN knowledge_bases k ON k.id=d.kb_id
            WHERE k.user_id=? AND k.id IN ({marks}) AND d.processing_status='ready'
            UNION ALL SELECT d.content,d.title,0 AS chunk_index,d.embedding_json
            FROM documents d JOIN knowledge_bases k ON k.id=d.kb_id
            WHERE k.user_id=? AND k.id IN ({marks}) AND d.processing_status='ready'
            AND NOT EXISTS (SELECT 1 FROM document_chunks c WHERE c.document_id=d.id)""",
            (user_id, *kb_ids, user_id, *kb_ids)).fetchall()
        embedding_config = db.execute(f"SELECT embedding_base_url,embedding_api_key,embedding_model FROM knowledge_bases WHERE user_id=? AND id IN ({marks}) AND embedding_base_url<>'' AND embedding_model<>'' LIMIT 1", (user_id, *kb_ids)).fetchone()
    query_vector = []
    if embedding_config:
        try:
            query_vector = embed_text(query, embedding_config["embedding_base_url"], embedding_config["embedding_api_key"], embedding_config["embedding_model"])
        except LLMError:
            query_vector = []
    ranked = []
    for row in rows:
        text = row["content"]
        try: document_vector = json.loads(row["embedding_json"] or "[]")
        except json.JSONDecodeError: document_vector = []
        lexical = sum(1 for term in terms if term in text.lower())
        semantic = cosine_similarity(query_vector, document_vector) if query_vector and document_vector else 0.0
        score = lexical + semantic * max(len(terms), 1)
        if score:
            ranked.append((score, row["title"], row["chunk_index"], text))
    return [{"score": round(score, 3), "title": title, "chunk_index": chunk_index, "content": text[:3000]}
            for score, title, chunk_index, text in sorted(ranked, reverse=True)[:5]]


def _retrieve(user_id: int, kb_ids: list[int], query: str, attachment_text: str = "") -> str:
    pieces: list[str] = []
    if attachment_text.strip():
        pieces.append(attachment_text[:12000])
    for hit in _retrieve_hits(user_id, kb_ids, query)[:4]:
        pieces.append(f"[{hit['title']}] {hit['content']}")
    return "\n\n".join(pieces)


def _external_rag_query(url: str, api_key: str, query: str) -> str:
    endpoint = url.rstrip("/") + "/query"
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
        headers["X-API-Key"] = api_key
    request = urllib.request.Request(endpoint, data=json.dumps({"query": query, "mode": "mix"}).encode(), headers=headers, method="POST")
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            result = json.loads(response.read().decode())
        return str(result.get("response") or result.get("text") or result.get("result") or result)
    except (urllib.error.URLError, json.JSONDecodeError, TimeoutError) as exc:
        return f"Không truy vấn được RAG ngoài ({url}): {exc}"


def _session_context(session_id: str, user_id: int) -> tuple[list[dict[str, str]], str]:
    with connect() as db:
        session = db.execute("SELECT compressed_summary FROM sessions WHERE id=? AND user_id=?",
                             (session_id, user_id)).fetchone()
        if not session:
            return [], ""
        latest_user = db.execute("SELECT MAX(id) FROM messages WHERE session_id=? AND role='user'",
                                 (session_id,)).fetchone()[0]
        rows = db.execute("SELECT role,content FROM messages WHERE session_id=? AND id<? ORDER BY id DESC LIMIT 10",
                          (session_id, latest_user or 0)).fetchall()
        memories = db.execute("SELECT category,memory_content FROM learning_memories WHERE user_id=? ORDER BY updated_at DESC LIMIT 8",
                              (user_id,)).fetchall()
    history = [{"role": row["role"], "content": row["content"][:3000]} for row in reversed(rows)
               if row["role"] in {"user", "assistant"}]
    memory_text = "\n".join(f"- {row['category']}: {row['memory_content'][:1000]}" for row in memories)
    summary = (session["compressed_summary"] or "").strip()
    if summary:
        memory_text = f"Tóm tắt phiên trước: {summary[:3000]}\n{memory_text}".strip()
    return history, memory_text


def _llm_messages(capability: str, prompt: str, context: str, config: dict[str, Any],
                  history: list[dict[str, str]] | None = None, memory: str = "") -> list[dict[str, str]]:
    solve_mode = config.get("solve_mode", "detail")
    solve_prompts = {
        "hint": "Bạn là gia sư Tutor-X. Đưa ra gợi ý từng bước để học viên tự tư duy trước: nêu dạng bài, công thức/nguyên lý liên quan và hướng đi chính; chưa giải hết đáp số cuối nếu học viên chưa yêu cầu.",
        "verify": "Bạn là gia sư Tutor-X. Kiểm tra bài làm hoặc hướng giải của học viên: xác nhận phần đúng, chỉ rõ lỗi sai (nếu có), giải thích nguyên nhân và hướng dẫn sửa từng bước.",
    }
    research_mode = {"report": "báo cáo phân tích", "notes": "ghi chú ôn tập súc tích", "comparison": "bài so sánh đối chiếu theo tiêu chí", "learning_path": "lộ trình học tập theo giai đoạn"}.get(config.get("mode", "report"), "báo cáo có cấu trúc")
    system = {
        "chat": "Bạn là gia sư Tutor-X. Trả lời bằng tiếng Việt, dễ hiểu. Hãy chủ động trả lời theo giả định hợp lý; chỉ hỏi làm rõ nếu thiếu dữ kiện khiến không thể đưa ra câu trả lời hữu ích.",
        "deep_solve": solve_prompts.get(solve_mode, "Bạn là gia sư Tutor-X. Giải tuần tự bằng tiếng Việt: phân tích đề, lập kế hoạch, trình bày từng bước và kiểm tra đáp số."),
        "deep_research": f"Bạn là trợ lý nghiên cứu Tutor-X. Viết {research_mode} có cấu trúc rõ ràng bằng tiếng Việt (mức độ {config.get('depth', 'standard')}), bám sát dàn ý đã xác nhận và nêu rõ giới hạn nguồn.",
        "deep_question": "Bạn tạo bộ câu hỏi ôn tập bằng tiếng Việt, đúng chủ đề và độ khó được yêu cầu.",
    }.get(capability, "Bạn là gia sư Tutor-X. Trả lời bằng tiếng Việt.")
    system += (" BẮT BUỘC: toàn bộ phần giải thích phải viết bằng tiếng Việt tự nhiên, thống nhất; "
               "không xen tiếng Nhật, Trung, Hàn hoặc câu tiếng Anh. Chỉ giữ thuật ngữ chuyên ngành "
               "tiếng Anh khi cần và giải nghĩa ngắn bằng tiếng Việt. Không tạo ký tự rác hay ký tự lỗi.")
    if memory:
        system += f"\n\nThông tin học tập đã lưu của người dùng (dùng khi liên quan):\n{memory[:6000]}"
    details = f"\nCấu hình yêu cầu: {json.dumps(config, ensure_ascii=False)}" if config else ""
    messages = [{"role": "system", "content": system}]
    messages.extend(history or [])
    messages.append({"role": "user", "content": f"Câu hỏi/chủ đề:\n{prompt}{details}\n\nTài liệu tham khảo:\n{context or '(không có)'}"})
    return messages


async def _build_outline(topic: str, config: dict[str, Any], context: str) -> list[dict[str, str]]:
    mode = str(config.get("mode", "report"))
    depth = str(config.get("depth", "standard"))
    fallback = default_outline(topic, mode, depth)
    if not llm_configured():
        return fallback
    target_count = 3 if depth == "quick" else (6 if depth == "deep" else 4)
    prompt = (f"Lập dàn ý gồm {target_count} mục cho chủ đề '{topic}' theo dạng '{mode}', độ sâu '{depth}'. "
              "Chỉ trả JSON hợp lệ theo schema: {\"outline\":[{\"title\":\"...\",\"overview\":\"...\"}]}. Viết hoàn toàn bằng tiếng Việt.")
    if context:
        prompt += f"\nTài liệu tham khảo:\n{context[:4000]}"
    try:
        raw = await complete([{"role": "system", "content": "Chỉ trả JSON hợp lệ, không markdown."}, {"role": "user", "content": prompt}],
                             capability="deep_research", json_mode=True)
        parsed = json.loads(raw).get("outline", [])
        cleaned = [{"title": str(item.get("title", "")).strip(), "overview": str(item.get("overview", "")).strip()}
                   for item in parsed if isinstance(item, dict) and str(item.get("title", "")).strip()]
        return cleaned or fallback
    except (LLMError, json.JSONDecodeError, TypeError, AttributeError):
        return fallback


def _normalize_questions(raw_items: Any, qtype: str, difficulty: str) -> list[dict[str, Any]]:
    if not isinstance(raw_items, list):
        return []
    normalized = []
    for item in raw_items:
        if not isinstance(item, dict) or not str(item.get("question", "")).strip():
            continue
        item_type = str(item.get("question_type") or qtype or "choice")
        opts = item.get("options") if isinstance(item.get("options"), dict) else {}
        normalized.append({
            "question_id": str(item.get("question_id") or uuid.uuid4()),
            "question": str(item.get("question")).strip(),
            "question_type": item_type,
            "options": opts if item_type == "choice" else {},
            "correct_answer": str(item.get("correct_answer") or ""),
            "explanation": str(item.get("explanation") or ""),
            "difficulty": str(item.get("difficulty") or difficulty or "Trung bình"),
        })
    return normalized


async def _ask_llm(capability: str, prompt: str, context: str, config: dict[str, Any]) -> str:
    return await complete(_llm_messages(capability, prompt, context, config), capability=capability,
                          prompt=prompt, context=context)


async def _run_job(job: dict[str, Any], body: TurnBody, user_id: int) -> None:
    job["status"] = "running"
    try:
        _emit(job, "stage", "Đang chuẩn bị yêu cầu…", stage="prepare")
        context = await asyncio.to_thread(_retrieve, user_id, body.knowledge_base_ids, body.content, body.attachment_text)
        if body.knowledge_base_ids:
            with connect() as db:
                marks = ",".join("?" for _ in body.knowledge_base_ids)
                remotes = db.execute(f"SELECT external_server_url,external_api_key FROM knowledge_bases WHERE user_id=? AND id IN ({marks}) AND external_server_url<>''",
                                     (user_id, *body.knowledge_base_ids)).fetchall()
            remote_context = await asyncio.gather(*[
                asyncio.to_thread(_external_rag_query, row["external_server_url"], row["external_api_key"], body.content)
                for row in remotes
            ])
            context = "\n\n".join(part for part in [context, *remote_context] if part)
        capability = body.capability
        if capability == "deep_research" and not body.config.get("confirmed_outline"):
            _emit(job, "stage", "Đang lập dàn ý nghiên cứu…", stage="outline")
            outline = await _build_outline(body.content, body.config, context)
            job["status"] = "awaiting_outline"
            job["outline"] = outline
            _emit(job, "result", metadata={"outline_preview": outline})
            _emit(job, "stage", "Chờ học viên xác nhận dàn ý", stage="awaiting_outline")
            confirmation = asyncio.get_running_loop().create_future()
            WAITERS[job["id"]] = confirmation
            approved = await confirmation
            body.config["confirmed_outline"] = approved
            job["status"] = "running"
            _emit(job, "stage", "Đang nghiên cứu và viết báo cáo…", stage="research")
        if capability == "deep_question":
            _emit(job, "stage", "Đang tạo câu hỏi…", stage="question_generation")
            num_q = max(1, min(20, int(body.config.get("num_questions", 5))))
            diff = str(body.config.get("difficulty", "Trung bình"))
            qtype = str((body.config.get("question_types") or ["choice"])[0])
            if llm_configured():
                type_rule = "với options là object {A,B,C,D}" if qtype == "choice" else "với options là {}"
                question_prompt = (f"Tạo đúng {num_q} câu hỏi JSON cho chủ đề {body.content}. "
                                   f"Độ khó {diff}, dạng {qtype} ({type_rule}). "
                                   "Schema: {questions:[{question_id,question,question_type,options,correct_answer,explanation,difficulty}]}")
                raw = await complete([{"role": "system", "content": "Chỉ trả JSON hợp lệ, không markdown. Nội dung câu hỏi, phương án và giải thích phải viết hoàn toàn bằng tiếng Việt; không xen tiếng Nhật, Trung, Hàn hoặc câu tiếng Anh."}, {"role": "user", "content": question_prompt + "\nTài liệu:\n" + context}], capability="deep_question", json_mode=True)
                try: questions = _normalize_questions(json.loads(raw).get("questions", []), qtype, diff)
                except (json.JSONDecodeError, AttributeError): questions = []
                if not questions: questions = make_questions(body.content, num_q, diff, qtype, context)
            else:
                questions = make_questions(body.content, num_q, diff, qtype, context)
            response = f"Đã tạo {len(questions)} câu hỏi luyện tập theo chủ đề: {body.content}."
            job["questions"] = questions
            _emit(job, "result", metadata={"results": questions})
        else:
            _emit(job, "stage", "Đang tạo câu trả lời…", stage="generating")
            prompt = body.content
            if capability == "deep_research" and body.config.get("confirmed_outline"):
                prompt += "\nDàn ý đã được học viên xác nhận: " + json.dumps(body.config["confirmed_outline"], ensure_ascii=False)
            response_parts, pending_part = [], ""
            last_flush = time.monotonic()
            history, memory = _session_context(body.session_id, user_id)
            async for part in stream_complete(_llm_messages(capability, prompt, context, body.config, history, memory),
                                              capability=capability, prompt=prompt, context=context):
                pending_part += part
                if time.monotonic() - last_flush >= 0.18:
                    response_parts.append(pending_part)
                    _emit(job, "content", pending_part)
                    pending_part, last_flush = "", time.monotonic()
            if pending_part:
                response_parts.append(pending_part)
                _emit(job, "content", pending_part)
            response = "".join(response_parts)
        with connect() as db:
            db.execute("INSERT INTO messages(session_id,role,content,capability,metadata_json,created_at) VALUES(?,?,?,?,?,?)",
                       (body.session_id, "assistant", response, capability, json.dumps({"questions": job.get("questions", [])}, ensure_ascii=False), time.time()))
            db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (time.time(), body.session_id))
            db.execute("UPDATE turns SET status='completed',finished_at=? WHERE id=?", (time.time(), job["turn_id"]))
        job["status"] = "completed"
        _emit(job, "done", metadata={"status": "completed", "session_id": body.session_id})
    except asyncio.CancelledError:
        job["status"] = "cancelled"
        with connect() as db:
            db.execute("UPDATE turns SET status='cancelled',finished_at=? WHERE id=?", (time.time(), job["turn_id"]))
        _emit(job, "done", "Đã dừng lượt xử lý.", metadata={"status": "cancelled"})
    except Exception as exc:
        job["status"] = "failed"
        with connect() as db:
            db.execute("UPDATE turns SET status='failed',error=?,finished_at=? WHERE id=?", (str(exc), time.time(), job["turn_id"]))
        _emit(job, "error", str(exc), metadata={"turn_terminal": True})
        _emit(job, "done", metadata={"status": "failed"})
    finally:
        WAITERS.pop(job["id"], None)
        job["finished_at"] = time.time()


@app.get("/api/health")
def health():
    return {"ok": True, "product": "Tutor-X", "mode": "AI" if llm_configured() else "demo",
            "llm_configured": llm_configured(),
            "llm_base_url": os.getenv("TUTORX_LLM_BASE_URL", "")}


@app.get("/api/auth/status")
def auth_status(request: Request):
    token = request.cookies.get(COOKIE_NAME, "")
    authenticated = False
    if token:
        digest = hashlib.sha256(token.encode()).hexdigest()
        with connect() as db:
            authenticated = bool(db.execute("SELECT 1 FROM auth_sessions WHERE token_hash=? AND expires_at>?", (digest, time.time())).fetchone())
    return {"enabled": True, "authenticated": authenticated}


@app.post("/api/auth/register", status_code=201)
def register(body: RegisterBody):
    email = body.email.strip().lower()
    with connect() as db:
        if db.execute("SELECT 1 FROM users WHERE email=?", (email,)).fetchone():
            raise HTTPException(409, "Email đã được sử dụng.")
        cur = db.execute("INSERT INTO users(email,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?)",
                         (email, hash_password(body.password), body.full_name, "student", time.time()))
        return {"id": cur.lastrowid, "email": email, "role": "student"}


@app.post("/api/auth/login")
def login(body: LoginBody):
    with connect() as db:
        user = db.execute("SELECT * FROM users WHERE email=? AND is_active=1", (body.email.strip().lower(),)).fetchone()
    if not user or not verify_password(body.password, user["password_hash"]):
        raise HTTPException(401, "Email hoặc mật khẩu không đúng.")
    token = issue_session(user["id"])
    result = JSONResponse({"ok": True, "user": {"id": user["id"], "email": user["email"], "full_name": user["full_name"], "role": user["role"]}})
    secure_cookie = os.getenv("TUTORX_COOKIE_SECURE", "false").lower() in {"1", "true", "yes"}
    result.set_cookie(COOKIE_NAME, token, httponly=True, secure=secure_cookie, samesite="lax", max_age=60 * 60 * 24 * 14)
    return result


@app.post("/api/auth/logout")
def logout(request: Request, user: dict[str, Any] = Depends(current_user)):
    token = request.cookies.get(COOKIE_NAME, "")
    if token:
        digest = hashlib.sha256(token.encode()).hexdigest()
        with connect() as db:
            db.execute("DELETE FROM auth_sessions WHERE token_hash=?", (digest,))
    response = JSONResponse({"ok": True})
    response.delete_cookie(COOKIE_NAME)
    return response


@app.get("/api/auth/me")
def me(user: dict[str, Any] = Depends(current_user)):
    return {k: user[k] for k in ("id", "email", "full_name", "role", "is_active")}


@app.put("/api/auth/me")
def update_me(body: ProfileBody, user: dict[str, Any] = Depends(current_user)):
    full_name = body.full_name.strip()
    if not full_name:
        raise HTTPException(422, "Tên hiển thị không được để trống.")
    with connect() as db:
        db.execute("UPDATE users SET full_name=? WHERE id=?", (full_name, user["id"]))
        row = db.execute("SELECT id,email,full_name,role,is_active FROM users WHERE id=?", (user["id"],)).fetchone()
    return dict(row)


@app.get("/api/auth/users")
def users(_: dict[str, Any] = Depends(admin_user)):
    with connect() as db:
        return [dict(row) for row in db.execute("SELECT id,email,full_name,role,is_active,created_at FROM users ORDER BY id")]


@app.post("/api/auth/users", status_code=201)
def admin_create_user(body: UserBody, _: dict[str, Any] = Depends(admin_user)):
    if body.role not in {"student", "admin"}:
        raise HTTPException(422, "Vai trò không hợp lệ.")
    with connect() as db:
        try:
            cur = db.execute("INSERT INTO users(email,password_hash,full_name,role,created_at) VALUES(?,?,?,?,?)",
                             (body.email.strip().lower(), hash_password(body.password), body.full_name, body.role, time.time()))
        except Exception as exc:
            raise HTTPException(409, "Email đã được sử dụng.") from exc
    return {"id": cur.lastrowid, "email": body.email, "role": body.role}


@app.put("/api/auth/users/{user_id}/role")
def set_role(user_id: int, body: dict[str, str], admin: dict[str, Any] = Depends(admin_user)):
    role = body.get("role")
    if role not in {"student", "admin"}:
        raise HTTPException(422, "Vai trò không hợp lệ.")
    if user_id == admin["id"]:
        raise HTTPException(400, "Không thể tự đổi vai trò của mình.")
    with connect() as db:
        cur = db.execute("UPDATE users SET role=? WHERE id=?", (role, user_id))
        if not cur.rowcount: raise HTTPException(404, "Không tìm thấy người dùng.")
    return {"ok": True}


@app.delete("/api/auth/users/{user_id}")
def remove_user(user_id: int, admin: dict[str, Any] = Depends(admin_user)):
    if user_id == admin["id"]: raise HTTPException(400, "Không thể tự xóa tài khoản.")
    with connect() as db:
        cur = db.execute("DELETE FROM users WHERE id=?", (user_id,))
        if not cur.rowcount: raise HTTPException(404, "Không tìm thấy người dùng.")
    return {"ok": True}


@app.get("/api/sessions")
def list_sessions(user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        rows = db.execute("SELECT * FROM sessions WHERE user_id=? ORDER BY updated_at DESC", (user["id"],)).fetchall()
    return {"sessions": [dict(row) for row in rows]}


@app.post("/api/sessions", status_code=201)
def create_session(body: dict[str, str], user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        sid = _session(db, None, user["id"], body.get("title", "Phiên học mới"))
        return {"id": sid, "title": body.get("title", "Phiên học mới")}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        session = db.execute("SELECT * FROM sessions WHERE id=? AND user_id=?", (session_id, user["id"])).fetchone()
        if not session: raise HTTPException(404, "Không tìm thấy phiên học.")
        messages = db.execute("SELECT * FROM messages WHERE session_id=? ORDER BY id", (session_id,)).fetchall()
    return {"session": dict(session), "messages": [dict(row) for row in messages]}


@app.delete("/api/sessions/{session_id}")
def delete_session(session_id: str, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        cur = db.execute("DELETE FROM sessions WHERE id=? AND user_id=?", (session_id, user["id"]))
        if not cur.rowcount: raise HTTPException(404, "Không tìm thấy phiên học.")
    return {"ok": True}


@app.post("/api/turns", status_code=202)
async def start_turn(body: TurnBody, user: dict[str, Any] = Depends(current_user)):
    if body.capability not in {"chat", "deep_solve", "deep_research", "deep_question"}:
        raise HTTPException(422, "Chức năng không hợp lệ.")
    cutoff = time.time() - 900
    for old_id, old_job in list(JOBS.items()):
        if old_job.get("finished_at", time.time()) < cutoff:
            JOBS.pop(old_id, None)
    now, turn_id = time.time(), str(uuid.uuid4())
    with connect() as db:
        session_id = _session(db, body.session_id, user["id"], body.content)
        body.session_id = session_id
        db.execute("INSERT INTO messages(session_id,role,content,capability,created_at) VALUES(?,?,?,?,?)",
                   (session_id, "user", body.content, body.capability, now))
        db.execute("UPDATE sessions SET updated_at=? WHERE id=?", (now, session_id))
        db.execute("INSERT INTO turns(id,session_id,capability,status,created_at) VALUES(?,?,?,?,?)",
                   (turn_id, session_id, body.capability, "queued", now))
    job = {"id": turn_id, "turn_id": turn_id, "session_id": session_id, "owner_id": user["id"], "status": "queued", "events": [], "task": None}
    JOBS[turn_id] = job
    job["task"] = asyncio.create_task(_run_job(job, body, user["id"]))
    return {"turn_id": turn_id, "session_id": session_id, "status": "queued"}


def _job_for(turn_id: str, user_id: int) -> dict[str, Any]:
    job = JOBS.get(turn_id)
    if not job or job["owner_id"] != user_id: raise HTTPException(404, "Không tìm thấy lượt xử lý.")
    return job


@app.get("/api/turns/{turn_id}")
def get_turn(turn_id: str, after: int = 0, user: dict[str, Any] = Depends(current_user)):
    job = JOBS.get(turn_id)
    if not job:
        with connect() as db:
            row = db.execute("SELECT t.session_id,t.status,s.user_id FROM turns t JOIN sessions s ON s.id=t.session_id WHERE t.id=?",
                             (turn_id,)).fetchone()
            if not row or row["user_id"] != user["id"]:
                raise HTTPException(404, "Không tìm thấy lượt xử lý.")
            event_rows = db.execute("SELECT id,type,stage,content,metadata_json,created_at FROM turn_events WHERE turn_id=? AND id>? ORDER BY id",
                                    (turn_id, after)).fetchall()
            message = db.execute("SELECT metadata_json FROM messages WHERE session_id=? AND role='assistant' AND capability=(SELECT capability FROM turns WHERE id=?) ORDER BY id DESC LIMIT 1",
                                 (row["session_id"], turn_id)).fetchone()
        events = [{"id": event["id"], "type": event["type"], "stage": event["stage"], "content": event["content"],
                   "metadata": json.loads(event["metadata_json"] or "{}"), "created_at": event["created_at"]} for event in event_rows]
        metadata = json.loads(message["metadata_json"] or "{}") if message else {}
        return {"turn_id": turn_id, "session_id": row["session_id"], "status": row["status"],
                "events": events, "outline": None, "questions": metadata.get("questions", [])}
    if job["owner_id"] != user["id"]:
        raise HTTPException(404, "Không tìm thấy lượt xử lý.")
    return {"turn_id": turn_id, "session_id": job["session_id"], "status": job["status"],
            "events": [event for event in job["events"] if event.get("id", 0) > after],
            "outline": job.get("outline"), "questions": job.get("questions")}


@app.post("/api/turns/{turn_id}/cancel")
def cancel_turn(turn_id: str, user: dict[str, Any] = Depends(current_user)):
    job = _job_for(turn_id, user["id"])
    task = job.get("task")
    if task and not task.done(): task.cancel()
    return {"ok": True, "status": "cancelling"}


@app.post("/api/turns/{turn_id}/reply")
def reply_turn(turn_id: str, body: dict[str, str], user: dict[str, Any] = Depends(current_user)):
    job = _job_for(turn_id, user["id"])
    future = WAITERS.get(turn_id)
    if job["status"] != "awaiting_reply" or future is None: raise HTTPException(409, "Lượt này không chờ làm rõ.")
    if not future.done(): future.set_result(body.get("content", ""))
    return {"ok": True}


@app.post("/api/turns/{turn_id}/confirm-outline")
def confirm_outline(turn_id: str, body: ContinueBody, user: dict[str, Any] = Depends(current_user)):
    job = _job_for(turn_id, user["id"])
    future = WAITERS.get(turn_id)
    if job["status"] != "awaiting_outline" or future is None: raise HTTPException(409, "Lượt này không chờ xác nhận dàn ý.")
    if not future.done(): future.set_result(body.outline)
    return {"ok": True}


@app.get("/api/knowledge-bases")
def list_kbs(user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        rows = db.execute("""SELECT k.id,k.user_id,k.name,k.rag_provider,k.external_server_url,
            k.embedding_base_url,k.embedding_model,k.is_default,k.created_at,
            k.external_api_key,k.embedding_api_key,COUNT(d.id) document_count
            FROM knowledge_bases k LEFT JOIN documents d ON d.kb_id=k.id
            WHERE k.user_id=? GROUP BY k.id ORDER BY k.name""", (user["id"],)).fetchall()
    return {"items": [{**{k: row[k] for k in row.keys() if k not in {"external_api_key", "embedding_api_key"}},
                        "has_external_api_key": bool(row["external_api_key"]),
                        "has_embedding_api_key": bool(row["embedding_api_key"])} for row in rows]}


@app.post("/api/knowledge-bases", status_code=201)
def create_kb(name: str = Form(...), rag_provider: str = Form("local"), user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        try:
            cur = db.execute("INSERT INTO knowledge_bases(user_id,name,rag_provider,created_at) VALUES(?,?,?,?)",
                             (user["id"], name.strip(), rag_provider, time.time()))
        except Exception as exc: raise HTTPException(409, "Tên kho đã tồn tại.") from exc
    return {"id": cur.lastrowid, "name": name.strip(), "rag_provider": rag_provider}


@app.delete("/api/knowledge-bases/{kb_id}")
def delete_kb(kb_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        cur = db.execute("DELETE FROM knowledge_bases WHERE id=? AND user_id=?", (kb_id, user["id"]))
        if not cur.rowcount: raise HTTPException(404, "Không tìm thấy kho tri thức.")
    return {"ok": True}


@app.put("/api/knowledge-bases/default/{kb_id}")
def default_kb(kb_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        _own_kb(db, kb_id, user["id"])
        db.execute("UPDATE knowledge_bases SET is_default=0 WHERE user_id=?", (user["id"],))
        db.execute("UPDATE knowledge_bases SET is_default=1 WHERE id=?", (kb_id,))
    return {"ok": True}


def _extract_text(filename: str, content: bytes) -> str:
    if filename.lower().endswith(".pdf"):
        try:
            from pypdf import PdfReader
            import io
            return "\n".join(page.extract_text() or "" for page in PdfReader(io.BytesIO(content)).pages)
        except Exception:
            return ""
    return content.decode("utf-8", errors="ignore")


def _document_chunks(text: str, chunk_words: int = 650, overlap_words: int = 100) -> list[str]:
    words = text.split()
    if not words:
        return []
    step = max(1, chunk_words - overlap_words)
    return [" ".join(words[start:start + chunk_words]) for start in range(0, len(words), step)]


async def _read_upload_limited(file: UploadFile, max_bytes: int = 20 * 1024 * 1024) -> bytes:
    if file.size is not None and file.size > max_bytes:
        raise HTTPException(413, "Tệp vượt quá giới hạn 20 MB.")
    chunks, total = [], 0
    while chunk := await file.read(1024 * 1024):
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(413, "Tệp vượt quá giới hạn 20 MB.")
        chunks.append(chunk)
    return b"".join(chunks)


async def _index_document(kb_id: int, title: str, source_type: str, source_uri: str, text: str,
                          embed_config: tuple[str, str, str]) -> tuple[int, str, int]:
    chunks = _document_chunks(text) if text else []
    doc_vector: list[float] = []
    chunk_vectors: list[list[float]] = [[] for _ in chunks]
    status_val = "ready" if text.strip() else "failed"
    if status_val == "ready" and embed_config[0] and embed_config[2]:
        try:
            doc_vector = await asyncio.to_thread(embed_text, text, *embed_config)
            chunk_vectors = [await asyncio.to_thread(embed_text, chunk, *embed_config) for chunk in chunks[:40]]
            chunk_vectors.extend([] for _ in range(len(chunks) - len(chunk_vectors)))
        except LLMError:
            doc_vector = []
            chunk_vectors = [[] for _ in chunks]
            status_val = "failed"
    with connect() as db:
        cur = db.execute("INSERT INTO documents(kb_id,title,source_type,source_uri,content,embedding_json,processing_status,created_at) VALUES(?,?,?,?,?,?,?,?)",
                         (kb_id, title, source_type, source_uri, text, json.dumps(doc_vector), status_val, time.time()))
        if chunks:
            db.executemany("INSERT INTO document_chunks(document_id,chunk_index,content,embedding_json) VALUES(?,?,?,?)",
                           [(cur.lastrowid, index, chunk, json.dumps(vec)) for index, (chunk, vec) in enumerate(zip(chunks, chunk_vectors))])
    return cur.lastrowid, status_val, len(chunks)


@app.post("/api/knowledge-bases/{kb_id}/upload")
async def upload_documents(kb_id: int, files: list[UploadFile] = File(...), user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        kb = _own_kb(db, kb_id, user["id"])
        embed_config = (kb["embedding_base_url"], kb["embedding_api_key"], kb["embedding_model"])
    added = []
    for file in files:
        raw = await _read_upload_limited(file)
        title = file.filename or "Tài liệu"
        text = _extract_text(title, raw)
        doc_id, processing_status, chunk_count = await _index_document(kb_id, title, "upload", title, text, embed_config)
        added.append({"id": doc_id, "title": title, "status": processing_status, "chunk_count": chunk_count})
    return {"items": added, "message": f"Đã nhận {len(added)} tài liệu."}


@app.get("/api/knowledge-bases/{kb_id}/files")
def list_documents(kb_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        _own_kb(db, kb_id, user["id"])
        rows = db.execute("""SELECT d.id,d.title,d.source_type,d.source_uri,d.processing_status,d.created_at,
            LENGTH(d.content) AS char_count,(SELECT COUNT(*) FROM document_chunks c WHERE c.document_id=d.id) AS chunk_count
            FROM documents d WHERE d.kb_id=? ORDER BY d.id DESC""", (kb_id,)).fetchall()
    return {"items": [dict(row) for row in rows]}


@app.get("/api/knowledge-bases/{kb_id}/files/{document_id}")
def preview_document(kb_id: int, document_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        _own_kb(db, kb_id, user["id"])
        row = db.execute("""SELECT d.id,d.title,d.source_type,d.source_uri,d.processing_status,d.created_at,
            d.content,(SELECT COUNT(*) FROM document_chunks c WHERE c.document_id=d.id) AS chunk_count
            FROM documents d WHERE d.id=? AND d.kb_id=?""", (document_id, kb_id)).fetchone()
        if not row: raise HTTPException(404, "Không tìm thấy tài liệu.")
    item = dict(row)
    item["preview"] = item.pop("content", "")[:12000]
    return item


@app.post("/api/extract-text")
async def extract_uploaded_text(file: UploadFile = File(...), _: dict[str, Any] = Depends(current_user)):
    text = _extract_text(file.filename or "document.pdf", await _read_upload_limited(file))
    if not text.strip():
        raise HTTPException(422, "Không trích xuất được văn bản từ PDF.")
    return {"filename": file.filename, "text": text}


@app.delete("/api/knowledge-bases/{kb_id}/files/{document_id}")
def delete_document(kb_id: int, document_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        _own_kb(db, kb_id, user["id"])
        db.execute("DELETE FROM documents WHERE id=? AND kb_id=?", (document_id, kb_id))
    return {"ok": True}


@app.get("/api/knowledge-bases/{kb_id}/progress")
def kb_progress(kb_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        _own_kb(db, kb_id, user["id"])
        counts = db.execute("SELECT processing_status,COUNT(*) count FROM documents WHERE kb_id=? GROUP BY processing_status", (kb_id,)).fetchall()
    return {"stage": "completed", "items": [dict(row) for row in counts]}


@app.get("/api/knowledge-bases/{kb_id}/config")
def get_kb_config(kb_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        row = _own_kb(db, kb_id, user["id"])
    return {"rag_provider": row["rag_provider"], "external_server_url": row["external_server_url"],
            "embedding_base_url": row["embedding_base_url"], "embedding_model": row["embedding_model"],
            "has_external_api_key": bool(row["external_api_key"]), "has_embedding_api_key": bool(row["embedding_api_key"])}


@app.put("/api/knowledge-bases/{kb_id}/config")
def update_kb_config(kb_id: int, body: dict[str, str], user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        _own_kb(db, kb_id, user["id"])
        db.execute("""UPDATE knowledge_bases SET rag_provider=?,external_server_url=?,
                    external_api_key=CASE WHEN ?='__KEEP__' THEN external_api_key ELSE ? END,
                    embedding_base_url=?,embedding_api_key=CASE WHEN ?='__KEEP__' THEN embedding_api_key ELSE ? END,
                    embedding_model=? WHERE id=?""",
                   (body.get("rag_provider", "local"), body.get("external_server_url", ""),
                    body.get("external_api_key", ""), body.get("external_api_key", ""),
                    body.get("embedding_base_url", ""), body.get("embedding_api_key", ""),
                    body.get("embedding_api_key", ""), body.get("embedding_model", ""), kb_id))
    return {"ok": True}


@app.post("/api/knowledge-bases/{kb_id}/link-folder")
async def link_folder(kb_id: int, body: dict[str, str], user: dict[str, Any] = Depends(current_user)):
    folder = Path(body.get("folder_path", "")).expanduser().resolve()
    if not folder.is_dir(): raise HTTPException(400, "Đường dẫn thư mục không tồn tại trên máy chủ.")
    allowed_root = Path(os.getenv("TUTORX_ALLOWED_IMPORT_ROOT", DATA_DIR)).expanduser().resolve()
    if folder != allowed_root and allowed_root not in folder.parents:
        raise HTTPException(403, f"Chỉ được liên kết thư mục trong vùng cho phép: {allowed_root}")
    with connect() as db:
        kb = _own_kb(db, kb_id, user["id"])
        embed_config = (kb["embedding_base_url"], kb["embedding_api_key"], kb["embedding_model"])
    accepted = []
    for path in list(folder.rglob("*"))[:300]:
        if path.is_file() and path.suffix.lower() in {".txt", ".md", ".pdf"}:
            try:
                text = _extract_text(path.name, path.read_bytes())
                await _index_document(kb_id, path.name, "folder", str(path), text, embed_config)
                accepted.append(path.name)
            except OSError: pass
    return {"files_linked": len(accepted), "files": accepted}


@app.post("/api/knowledge-bases/{kb_id}/search")
async def search_kb(kb_id: int, body: SearchKbBody, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        kb = _own_kb(db, kb_id, user["id"])
    hits = await asyncio.to_thread(_retrieve_hits, user["id"], [kb_id], body.query)
    external = ""
    if kb["external_server_url"]:
        external = await asyncio.to_thread(_external_rag_query, kb["external_server_url"], kb["external_api_key"], body.query)
    return {"items": hits, "external_response": external}


@app.post("/api/knowledge-bases/connect-lightrag-server")
def connect_external_rag(body: dict[str, str], user: dict[str, Any] = Depends(current_user)):
    name, url = body.get("name", "").strip(), body.get("server_url", "").strip()
    if not name or not url.startswith(("http://", "https://")): raise HTTPException(422, "Tên kho và URL http(s) bắt buộc.")
    with connect() as db:
        try:
            cur = db.execute("INSERT INTO knowledge_bases(user_id,name,rag_provider,external_server_url,external_api_key,created_at) VALUES(?,?,?,?,?,?)",
                             (user["id"], name, "lightrag-server", url, body.get("api_key", ""), time.time()))
        except Exception as exc: raise HTTPException(409, "Tên kho đã tồn tại.") from exc
    return {"id": cur.lastrowid, "name": name, "status": "configured"}


@app.get("/api/memory")
def list_memory(user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        rows = db.execute("SELECT * FROM learning_memories WHERE user_id=? ORDER BY updated_at DESC, category", (user["id"],)).fetchall()
    return {"items": [dict(row) for row in rows]}


@app.post("/api/memory", status_code=201)
def create_memory(body: MemoryBody, user: dict[str, Any] = Depends(current_user)):
    category = body.category.strip()
    content = body.memory_content.strip()
    if not category or not content:
        raise HTTPException(422, "Danh mục và nội dung ghi nhớ không được để trống.")
    now = time.time()
    with connect() as db:
        db.execute("INSERT INTO learning_memories(user_id,category,memory_content,updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id,category) DO UPDATE SET memory_content=excluded.memory_content,updated_at=excluded.updated_at",
                   (user["id"], category, content, now))
        row = db.execute("SELECT * FROM learning_memories WHERE user_id=? AND category=?", (user["id"], category)).fetchone()
    return dict(row)


@app.put("/api/memory/{memory_id}")
def edit_memory(memory_id: int, body: dict[str, str], user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        cur = db.execute("UPDATE learning_memories SET memory_content=?,updated_at=? WHERE id=? AND user_id=?",
                         (body.get("memory_content", ""), time.time(), memory_id, user["id"]))
        if not cur.rowcount: raise HTTPException(404, "Không tìm thấy bộ nhớ.")
    return {"ok": True}


@app.post("/api/memory/update")
async def update_memory(user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        rows = db.execute("SELECT s.title,m.role,m.content FROM messages m JOIN sessions s ON s.id=m.session_id WHERE s.user_id=? ORDER BY m.id DESC LIMIT 30", (user["id"],)).fetchall()
    if not rows: raise HTTPException(400, "Chưa có phiên học để cập nhật bộ nhớ.")
    ordered = list(reversed(rows))
    if llm_configured():
        transcript = "\n".join(f"{r['role']}: {r['content']}" for r in ordered)
        summary = await complete([{"role": "system", "content": "Tóm tắt sở thích, kiến thức và mục tiêu học tập thành ghi chú tiếng Việt ngắn."}, {"role": "user", "content": transcript}], prompt=transcript)
    else:
        topics = list(dict.fromkeys(r["title"].strip() for r in ordered if r["title"].strip()))[:5]
        prompts = [r["content"].strip()[:100] for r in ordered if r["role"] == "user"][-3:]
        summary = "Chủ đề gần đây: " + (", ".join(topics) or "Chưa xác định") + ".\nCâu hỏi tiêu biểu: " + ("; ".join(prompts) or "Chưa có")
    with connect() as db:
        db.execute("INSERT INTO learning_memories(user_id,category,memory_content,updated_at) VALUES(?,?,?,?) ON CONFLICT(user_id,category) DO UPDATE SET memory_content=excluded.memory_content,updated_at=excluded.updated_at",
                   (user["id"], "Hồ sơ học tập", summary, time.time()))
    return {"ok": True, "memory_content": summary}


@app.delete("/api/memory/{memory_id}")
def delete_memory(memory_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        cur = db.execute("DELETE FROM learning_memories WHERE id=? AND user_id=?", (memory_id, user["id"]))
        if not cur.rowcount: raise HTTPException(404, "Không tìm thấy bộ nhớ.")
    return {"ok": True}


@app.get("/api/question-notebook")
def list_questions(user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        rows = db.execute("""SELECT n.*,GROUP_CONCAT(c.name) AS category_names
            FROM notebook_entries n LEFT JOIN notebook_entry_categories ec ON ec.entry_id=n.id
            LEFT JOIN notebook_categories c ON c.id=ec.category_id
            WHERE n.user_id=? GROUP BY n.id ORDER BY n.created_at DESC""", (user["id"],)).fetchall()
    return {"items": [{**dict(r), "options": json.loads(r["options_json"]),
                        "categories": [x for x in (r["category_names"] or "").split(",") if x]}
                       for r in rows]}


@app.post("/api/question-notebook", status_code=201)
def save_question(body: dict[str, Any], user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        cur = db.execute("INSERT OR IGNORE INTO notebook_entries(user_id,session_id,origin_type,origin_ref,turn_id,question_id,question,question_type,options_json,correct_answer,explanation,difficulty,created_at) VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                         (user["id"], body.get("session_id"), body.get("origin_type", "conversation"), body.get("origin_ref", ""), body.get("turn_id", ""), body.get("question_id", str(uuid.uuid4())), body.get("question", ""), body.get("question_type", "choice"), json.dumps(body.get("options", {}), ensure_ascii=False), body.get("correct_answer", ""), body.get("explanation", ""), body.get("difficulty", ""), time.time()))
        if not cur.rowcount: raise HTTPException(409, "Câu hỏi này đã có trong sổ tay.")
        entry_id = cur.lastrowid
        for category in body.get("categories", []):
            db.execute("INSERT OR IGNORE INTO notebook_categories(name) VALUES(?)", (str(category),))
            cat = db.execute("SELECT id FROM notebook_categories WHERE name=?", (str(category),)).fetchone()
            db.execute("INSERT OR IGNORE INTO notebook_entry_categories(entry_id,category_id) VALUES(?,?)", (entry_id, cat["id"]))
    return {"id": entry_id, "ok": True}


@app.delete("/api/question-notebook/{entry_id}")
def delete_question(entry_id: int, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        cur = db.execute("DELETE FROM notebook_entries WHERE id=? AND user_id=?", (entry_id, user["id"]))
        if not cur.rowcount: raise HTTPException(404, "Không tìm thấy câu hỏi.")
    return {"ok": True}


@app.get("/api/assessments")
def list_assessments(user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        rows = db.execute("SELECT id,session_id,topic,score,total,created_at FROM assessment_attempts WHERE user_id=? ORDER BY created_at DESC LIMIT 20", (user["id"],)).fetchall()
    return {"items": [dict(row) for row in rows]}


@app.post("/api/assessments", status_code=201)
def save_assessment(body: AssessmentBody, user: dict[str, Any] = Depends(current_user)):
    with connect() as db:
        sid = body.session_id
        if sid and not db.execute("SELECT 1 FROM sessions WHERE id=? AND user_id=?", (sid, user["id"])).fetchone():
            sid = None
        cur = db.execute("INSERT INTO assessment_attempts(user_id,session_id,topic,questions_json,score,total,created_at) VALUES(?,?,?,?,?,?,?)",
                         (user["id"], sid, body.topic.strip() or "Bài luyện tập", json.dumps(body.questions, ensure_ascii=False), body.score, body.total, time.time()))
    return {"id": cur.lastrowid, "ok": True}


@app.get("/")
def root():
    return FileResponse(Path(__file__).resolve().parents[2] / "frontend" / "index.html")


app.mount("/", StaticFiles(directory=Path(__file__).resolve().parents[2] / "frontend"), name="frontend")
