'''https://github.com/TuanAnhNQ333/Tutor.git'''
from __future__ import annotations

import json
import os
import asyncio
import urllib.error
import urllib.request
import math
import uuid
from typing import Any, AsyncIterator


class LLMError(RuntimeError):
    pass


def llm_configured() -> bool:
    """A key enables hosted providers; an explicit URL enables local providers such as Ollama."""
    return bool(os.getenv("TUTORX_LLM_API_KEY", "").strip() or os.getenv("TUTORX_LLM_BASE_URL", "").strip())


def embed_text(text: str, base_url: str, api_key: str, model: str) -> list[float]:
    """Call an OpenAI-compatible embeddings endpoint; no config means lexical RAG."""
    if not base_url or not model:
        return []
    request = urllib.request.Request(
        f"{base_url.rstrip('/')}/embeddings",
        data=json.dumps({"model": model, "input": text[:8000]}).encode(),
        headers={"Content-Type": "application/json", **({"Authorization": f"Bearer {api_key}"} if api_key else {})},
        method="POST")
    try:
        with urllib.request.urlopen(request, timeout=60) as response:
            result = json.loads(response.read().decode())
        return [float(value) for value in result["data"][0]["embedding"]]
    except (urllib.error.URLError, KeyError, IndexError, ValueError, json.JSONDecodeError) as exc:
        raise LLMError(f"Không gọi được dịch vụ embedding: {exc}") from exc


def cosine_similarity(left: list[float], right: list[float]) -> float:
    if not left or len(left) != len(right):
        return 0.0
    numerator = sum(a * b for a, b in zip(left, right))
    denom = math.sqrt(sum(a * a for a in left)) * math.sqrt(sum(b * b for b in right))
    return numerator / denom if denom else 0.0


def _demo_text(capability: str, prompt: str, context: str = "") -> str:
    subject = prompt.strip().rstrip("?。.") or "chủ đề bạn vừa nhập"
    if capability == "deep_solve":
        return (f"## Phân tích đề bài\nTa cần xác định dữ kiện và yêu cầu của bài: **{subject}**.\n\n"
                "## Hướng giải\n1. Tóm tắt dữ kiện đã biết.\n2. Chọn định nghĩa/công thức phù hợp.\n3. Thay số hoặc lập luận theo từng bước.\n\n"
                "## Kết luận\nĐây là lời giải demo. Hãy cấu hình `TUTORX_LLM_API_KEY` để nhận lời giải AI đầy đủ cho đề bài cụ thể.")
    if capability == "deep_research":
        return (f"# Báo cáo nghiên cứu: {subject}\n\n## Tóm tắt\nBản demo đã tạo cấu trúc báo cáo cho chủ đề này.\n\n"
                "## Nội dung chính\nPhân tích khái niệm nền tảng, các hướng tiếp cận, bằng chứng và giới hạn.\n\n"
                "## Kết luận\nCấu hình nhà cung cấp LLM và tìm kiếm web để tạo báo cáo có nguồn dẫn thực tế.")
    if capability == "deep_question":
        return ""
    context_text = f"\n\nTài liệu liên quan:\n{context}" if context else ""
    return (f"Mình đã nhận câu hỏi: **{subject}**.\n\nĐây là phản hồi ở chế độ demo của Tutor-X. "
            "Cấu hình nhà cung cấp LLM để nhận câu trả lời AI thực tế." + context_text)


async def stream_complete(messages: list[dict[str, str]], *, capability: str = "chat", prompt: str = "",
                          context: str = "", json_mode: bool = False) -> AsyncIterator[str]:
    api_key = os.getenv("TUTORX_LLM_API_KEY", "").strip()
    configured_base = os.getenv("TUTORX_LLM_BASE_URL", "").strip()
    if not api_key and not configured_base:
        demo = _demo_text(capability, prompt, context)
        for offset in range(0, len(demo), 80):
            yield demo[offset:offset + 80]
        return
    base = (configured_base or "https://api.openai.com/v1").rstrip("/")
    model = os.getenv("TUTORX_LLM_MODEL", "gpt-4o-mini").strip()
    if not model:
        raise LLMError("Thiếu TUTORX_LLM_MODEL trong cấu hình LLM.")
    token_limits = {"chat": 700, "deep_solve": 1600, "deep_research": 2000, "deep_question": 1600}
    body: dict[str, Any] = {"model": model, "messages": messages, "temperature": 0.4,
                            "max_tokens": 1400 if json_mode else token_limits.get(capability, 800),
                            "stream": True}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    headers = {"Content-Type": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    try:
        request = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(body).encode(),
                                         headers=headers, method="POST")
        response = await asyncio.to_thread(urllib.request.urlopen, request, timeout=120)
        with response:
            while True:
                line = await asyncio.to_thread(response.readline)
                if not line:
                    break
                line = line.decode("utf-8", "replace").strip()
                if not line.startswith("data:"):
                    continue
                payload = line[5:].strip()
                if payload == "[DONE]":
                    break
                try:
                    chunk = json.loads(payload)
                    text = chunk["choices"][0].get("delta", {}).get("content") or ""
                except (KeyError, IndexError, json.JSONDecodeError):
                    continue
                if text:
                    yield str(text)
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", "replace")[:500]
        raise LLMError(f"LLM trả HTTP {exc.code}: {detail or exc.reason}") from exc
    except urllib.error.URLError as exc:
        reason = getattr(exc, "reason", exc)
        raise LLMError(f"Không gọi được LLM tại {base} (model {model}): {reason}") from exc


async def complete(messages: list[dict[str, str]], *, capability: str = "chat", prompt: str = "",
                   context: str = "", json_mode: bool = False) -> str:
    parts = [part async for part in stream_complete(messages, capability=capability, prompt=prompt,
                                                     context=context, json_mode=json_mode)]
    return "".join(parts)


def default_outline(topic: str, mode: str = "report", depth: str = "standard") -> list[dict[str, str]]:
    short = topic.strip()[:70] or "chủ đề nghiên cứu"
    if mode == "comparison":
        sections = [
            {"title": f"Giới thiệu các đối tượng so sánh về {short}", "overview": "Xác định phạm vi và tiêu chí đánh giá."},
            {"title": "Phân tích đặc điểm từng phương án", "overview": "Ưu điểm, hạn chế và điều kiện áp dụng."},
            {"title": "Bảng đối chiếu theo tiêu chí cốt lõi", "overview": "So sánh trực tiếp hiệu quả, chi phí và độ phức tạp."},
            {"title": "Khuyến nghị lựa chọn & kết luận", "overview": "Gợi ý kịch bản phù hợp cho từng nhu cầu."},
        ]
    elif mode == "learning_path":
        sections = [
            {"title": f"Mục tiêu & kiến thức nền tảng cho {short}", "overview": "Những khái niệm cần nắm trước khi bắt đầu."},
            {"title": "Giai đoạn 1: Làm quen khái niệm cốt lõi", "overview": "Tài liệu nhập môn và bài tập cơ bản."},
            {"title": "Giai đoạn 2: Thực hành và mở rộng", "overview": "Kỹ năng trọng tâm và tình huống áp dụng."},
            {"title": "Giai đoạn 3: Dự án tổng hợp & đánh giá", "overview": "Tiêu chí tự kiểm tra năng lực và bước tiếp theo."},
        ]
    elif mode == "notes":
        sections = [
            {"title": f"Tóm tắt ý chính về {short}", "overview": "Các định nghĩa và nguyên lý quan trọng nhất."},
            {"title": "Hệ thống công thức / cấu trúc trọng tâm", "overview": "Tổng hợp ngắn gọn để dễ ghi nhớ."},
            {"title": "Ví dụ minh họa & lỗi thường gặp", "overview": "Lưu ý thực tế khi vận dụng kiến thức."},
        ]
    else:
        sections = [
            {"title": f"Bối cảnh và câu hỏi nghiên cứu về {short}", "overview": "Xác định phạm vi, động lực và thuật ngữ."},
            {"title": "Cơ sở lý thuyết và tài liệu liên quan", "overview": "Tổng hợp khái niệm nền tảng và nguồn tham khảo."},
            {"title": "Phân tích các hướng tiếp cận chính", "overview": "So sánh phương pháp, bằng chứng và đánh giá."},
            {"title": "Ứng dụng thực tiễn và giới hạn", "overview": "Bối cảnh triển khai và những điểm cần lưu ý."},
            {"title": "Kết luận và hướng phát triển tiếp theo", "overview": "Tóm lược kết quả chính và câu hỏi mở."},
        ]
    if depth == "quick":
        return sections[:3]
    if depth == "deep" and len(sections) < 5:
        sections.append({"title": "Mở rộng chuyên sâu & câu hỏi thảo luận", "overview": "Các khía cạnh nâng cao và hướng tìm hiểu thêm."})
    return sections


def make_questions(topic: str, count: int, difficulty: str, question_type: str, context: str = "") -> list[dict[str, Any]]:
    qtype = question_type or "choice"
    diff = difficulty or "Trung bình"
    snippet = " ".join(context.split()[:18])
    items: list[dict[str, Any]] = []
    for i in range(max(1, min(20, count))):
        qid = str(uuid.uuid4())
        if qtype == "fill_in_blank":
            items.append({
                "question_id": qid,
                "question": f"[Demo {i+1}] Điền từ thích hợp vào chỗ trống: Khi học về {topic}, yếu tố nền tảng cần nắm trước tiên là ____.",
                "question_type": "fill_in_blank",
                "options": {},
                "correct_answer": topic,
                "explanation": f"Đáp án gợi ý liên quan trực tiếp tới khái niệm cốt lõi của {topic}." + (f" (Ngữ cảnh: {snippet}…)" if snippet else ""),
                "difficulty": diff,
                "source": "demo",
            })
        elif qtype in {"concept", "open_ended"}:
            label = "Trình bày khái niệm" if qtype == "concept" else "Phân tích & giải thích"
            items.append({
                "question_id": qid,
                "question": f"[Demo {i+1}] {label} vai trò và ứng dụng thực tế của {topic} (mức độ {diff}).",
                "question_type": qtype,
                "options": {},
                "correct_answer": f"Nêu định nghĩa chuẩn xác, ít nhất 2 đặc điểm chính và 1 ví dụ minh họa về {topic}.",
                "explanation": f"Gợi ý chấm điểm: trình bày rõ bản chất, ví dụ cụ thể và liên hệ bài toán thực tế về {topic}.",
                "difficulty": diff,
                "source": "demo",
            })
        else:
            items.append({
                "question_id": qid,
                "question": f"[Demo {i+1}] Phát biểu nào sau đây phản ánh đúng trọng tâm khi tìm hiểu về {topic}?",
                "question_type": "choice",
                "options": {
                    "A": f"Nắm vững khái niệm cốt lõi và điều kiện áp dụng của {topic}",
                    "B": "Bỏ qua các dữ kiện và giả thiết ban đầu",
                    "C": "Chỉ học thuộc tiêu đề mà không cần ví dụ",
                    "D": "Không cần kiểm chứng lại kết quả",
                },
                "correct_answer": "A",
                "explanation": f"Phương án A thể hiện cách tiếp cận đúng khi học và vận dụng {topic}.",
                "difficulty": diff,
                "source": "demo",
            })
    return items
