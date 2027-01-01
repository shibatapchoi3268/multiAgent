import difflib
import hashlib
import json
import re
import sqlite3
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any, Dict, List, Optional

DB_FILE = Path(__file__).resolve().parent.parent / "agent_memory.db"

STOP_TOKENS = {
    "def", "return", "if", "else", "elif", "for", "while", "in", "is", "not",
    "and", "or", "true", "false", "none", "import", "from", "as", "try",
    "except", "with", "class", "pass", "break", "continue", "self", "print",
}


class MemoryManager:
    """Quản lý lưu trữ lịch sử hội thoại và kho tri thức kinh nghiệm sửa lỗi (SQLite)."""

    @classmethod
    def _get_conn(cls) -> sqlite3.Connection:
        conn = sqlite3.connect(DB_FILE)
        conn.row_factory = sqlite3.Row
        return conn

    @classmethod
    def initialize_db(cls) -> None:
        with cls._get_conn() as conn:
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS chat_sessions (
                    session_id TEXT PRIMARY KEY,
                    title TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    messages_json TEXT NOT NULL
                )
                """
            )
            conn.execute(
                """
                CREATE TABLE IF NOT EXISTS bug_knowledge_base (
                    case_hash TEXT PRIMARY KEY,
                    created_at TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    requirement TEXT NOT NULL,
                    error_tags TEXT NOT NULL,
                    original_code TEXT NOT NULL,
                    fixed_code TEXT NOT NULL,
                    lesson_summary TEXT NOT NULL
                )
                """
            )
            conn.commit()

    # =========================================================================
    # PHẦN 1: QUẢN LÝ LỊCH SỬ ĐOẠN CHAT (CHAT SESSIONS)
    # =========================================================================

    @classmethod
    def save_chat_session(
        cls,
        session_id: str,
        messages: List[Dict[str, Any]],
        title: Optional[str] = None,
    ) -> None:
        cls.initialize_db()
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        serialized = json.dumps(messages, ensure_ascii=False)

        with cls._get_conn() as conn:
            existing = conn.execute(
                "SELECT title, created_at FROM chat_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()

            if existing:
                final_title = title or existing["title"]
                created_at = existing["created_at"]
            else:
                final_title = title or cls._derive_title(messages)
                created_at = now

            conn.execute(
                """
                INSERT OR REPLACE INTO chat_sessions
                (session_id, title, created_at, updated_at, messages_json)
                VALUES (?, ?, ?, ?, ?)
                """,
                (session_id, final_title, created_at, now, serialized),
            )
            conn.commit()

    @staticmethod
    def _derive_title(messages: List[Dict[str, Any]]) -> str:
        for msg in messages:
            if msg.get("role") == "user":
                raw = msg.get("content", "").strip()
                first_line = re.sub(r"```.*?```", "", raw, flags=re.DOTALL).strip().splitlines()
                clean = first_line[0] if first_line else "Phiên sửa mã Python"
                return (clean[:42] + "...") if len(clean) > 45 else clean
        return f"Phiên mới ({datetime.now().strftime('%H:%M')})"

    @classmethod
    def list_chat_sessions(cls) -> List[Dict[str, Any]]:
        cls.initialize_db()
        with cls._get_conn() as conn:
            rows = conn.execute(
                """
                SELECT session_id, title, created_at, updated_at
                FROM chat_sessions
                ORDER BY updated_at DESC
                """
            ).fetchall()
            return [dict(r) for r in rows]

    @classmethod
    def load_chat_session(cls, session_id: str) -> List[Dict[str, Any]]:
        cls.initialize_db()
        with cls._get_conn() as conn:
            row = conn.execute(
                "SELECT messages_json FROM chat_sessions WHERE session_id = ?",
                (session_id,),
            ).fetchone()
            if not row:
                return []
            try:
                return json.loads(row["messages_json"])
            except json.JSONDecodeError:
                return []

    @classmethod
    def delete_chat_session(cls, session_id: str) -> None:
        cls.initialize_db()
        with cls._get_conn() as conn:
            conn.execute("DELETE FROM chat_sessions WHERE session_id = ?", (session_id,))
            conn.commit()

    @staticmethod
    def generate_session_id() -> str:
        return f"sess_{uuid.uuid4().hex[:10]}"

    # =========================================================================
    # PHẦN 2: KHO TRI THỨC KINH NGHIỆM SỬA LỖI (EPISODIC MEMORY)
    # =========================================================================

    @staticmethod
    def _extract_error_tags(state: Dict[str, Any]) -> List[str]:
        combined_logs = "\n".join(
            [
                "\n".join(state.get("error_history", [])),
                state.get("ruff_output", ""),
                state.get("plan", ""),
                state.get("fix_instruction", ""),
            ]
        )
        py_errors = re.findall(
            r"\b(?:SyntaxError|IndentationError|NameError|TypeError|ValueError|"
            r"KeyError|IndexError|AttributeError|ZeroDivisionError|AssertionError|RecursionError)\b",
            combined_logs,
        )
        ruff_codes = re.findall(r"\b[EWFBC]\d{3,4}\b", combined_logs)
        tags = list(dict.fromkeys(py_errors + ruff_codes))
        return tags or ["Logic / Code Quality"]

    @staticmethod
    def _build_lesson_summary(state: Dict[str, Any], tags: List[str]) -> str:
        parts: List[str] = [f"Nhóm lỗi: {', '.join(tags)}."]

        plan_text = state.get("plan", "").strip()
        if plan_text:
            first_meaningful = [
                line.strip("-*# ")
                for line in plan_text.splitlines()
                if len(line.strip()) > 15 and not line.strip().startswith("#")
            ]
            if first_meaningful:
                parts.append(f"Phân tích gốc: {first_meaningful[0][:180]}")

        fix_note = state.get("fix_instruction", "").strip()
        if fix_note:
            clean_fix = " ".join(fix_note.splitlines())[:200]
            parts.append(f"Hướng xử lý đạt chuẩn: {clean_fix}")

        final_resp = state.get("final_response", "")
        bullet_fixes = re.findall(r"^\s*[-*]\s+(.+)$", final_resp, re.MULTILINE)
        if bullet_fixes:
            summary_bullets = "; ".join(b.strip() for b in bullet_fixes[:3])
            parts.append(f"Điểm đã sửa: {summary_bullets[:260]}")

        return " | ".join(parts)

    @classmethod
    def record_solved_case(cls, state: Dict[str, Any]) -> bool:
        """Lưu bài học kinh nghiệm từ ca chạy thành công vào kho tri thức."""
        if not state.get("passed"):
            return False

        fixed_code = state.get("code", "").strip()
        original_code = state.get("original_code", "").strip()
        requirement = state.get("requirement", "").strip()
        if not fixed_code:
            return False

        cls.initialize_db()
        fingerprint = f"{state.get('task_type')}|{original_code}|{fixed_code}"
        case_hash = hashlib.sha256(fingerprint.encode("utf-8")).hexdigest()[:16]

        tags = cls._extract_error_tags(state)
        lesson_summary = cls._build_lesson_summary(state, tags)
        now = datetime.now().strftime("%Y-%m-%d %H:%M:%S")

        with cls._get_conn() as conn:
            conn.execute(
                """
                INSERT OR REPLACE INTO bug_knowledge_base
                (case_hash, created_at, task_type, requirement, error_tags,
                 original_code, fixed_code, lesson_summary)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    case_hash,
                    now,
                    state.get("task_type", "fix_bug"),
                    requirement,
                    ", ".join(tags),
                    original_code,
                    fixed_code,
                    lesson_summary,
                ),
            )
            conn.commit()
        return True

    @staticmethod
    def _tokenize(text: str) -> set[str]:
        tokens = re.findall(r"[A-Za-z_][A-Za-z0-9_]*", text.lower())
        return {t for t in tokens if len(t) > 1 and t not in STOP_TOKENS}

    @classmethod
    def retrieve_relevant_lessons(
        cls,
        requirement: str,
        source_code: str,
        top_k: int = 3,
    ) -> str:
        """Truy xuất và tổng hợp các trường hợp cũ tương tự để tiêm vào ngữ cảnh Agent."""
        cls.initialize_db()
        with cls._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM bug_knowledge_base ORDER BY created_at DESC LIMIT 100"
            ).fetchall()

        if not rows:
            return ""

        query_tokens = cls._tokenize(f"{requirement}\n{source_code}")
        scored_cases: List[tuple[float, sqlite3.Row]] = []

        for row in rows:
            case_text = f"{row['requirement']}\n{row['original_code']}\n{row['error_tags']}"
            case_tokens = cls._tokenize(case_text)

            if not query_tokens or not case_tokens:
                jaccard = 0.0
            else:
                jaccard = len(query_tokens & case_tokens) / len(query_tokens | case_tokens)

            code_ratio = 0.0
            if source_code.strip() and row["original_code"].strip():
                code_ratio = difflib.SequenceMatcher(
                    None, source_code[:600], row["original_code"][:600]
                ).ratio()

            total_score = 0.65 * jaccard + 0.35 * code_ratio
            if total_score >= 0.14:
                scored_cases.append((total_score, row))

        scored_cases.sort(key=lambda item: item[0], reverse=True)
        selected = scored_cases[:top_k]

        if not selected:
            return ""

        lines = [
            "KINH NGHIỆM TỔNG HỢP TỪ CÁC CA ĐÃ SỬA THÀNH CÔNG TRƯỚC ĐÓ (tham khảo mẫu lỗi & cách xử lý, không chép nhầm tên biến):"
        ]
        for idx, (score, row) in enumerate(selected, start=1):
            lines.append(
                f"- Ca tương tự #{idx} (Độ tương đồng {int(score * 100)}% | {row['error_tags']}): "
                f"{row['lesson_summary']}"
            )
        return "\n".join(lines)

    @classmethod
    def list_all_lessons(cls) -> List[Dict[str, Any]]:
        cls.initialize_db()
        with cls._get_conn() as conn:
            rows = conn.execute(
                "SELECT * FROM bug_knowledge_base ORDER BY created_at DESC"
            ).fetchall()
            return [dict(r) for r in rows]

    @classmethod
    def clear_knowledge_base(cls) -> None:
        cls.initialize_db()
        with cls._get_conn() as conn:
            conn.execute("DELETE FROM bug_knowledge_base")
            conn.commit()