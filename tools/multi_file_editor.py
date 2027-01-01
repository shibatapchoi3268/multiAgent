import ast
import difflib
import json
import os
import re
import shutil
from datetime import datetime
from pathlib import Path
from typing import Any

# Chuyển thư mục tạm sang ổ D
os.makedirs(r"D:\temp", exist_ok=True)
os.environ["TEMP"] = r"D:\temp"
os.environ["TMP"] = r"D:\temp"

from core.llm import invoke_llm, llm_role
from core.project_context import ProjectContextManager


class MultiFileEditorAgent:
    """Tác nhân sửa đa tệp theo cơ chế Transaction có ngữ cảnh toàn dự án."""

    PLAN_PROMPT = """Bạn là Kiến trúc sư phần mềm (Planner).
Bạn đã được cung cấp Hồ sơ hiểu dự án, sơ đồ import và toàn bộ nội dung mã nguồn dự án (hoặc bản tóm tắt với dự án lớn).
Dựa vào yêu cầu và toàn cảnh ứng dụng, hãy chọn chính xác các tệp liên quan và lập kế hoạch thêm/sửa/xóa đồng bộ.

Trả về DUY NHẤT một JSON hợp lệ theo mẫu (không kèm giải thích ngoài JSON):
{
  "plan": "Mô tả ngắn gọn mục tiêu thay đổi, tác động lên luồng ứng dụng và thứ tự phụ thuộc giữa các tệp",
  "edit_files": ["path/to/file1.py"],
  "read_only_files": ["path/to/ref.py"],
  "create_files": ["path/to/new_file.py"],
  "delete_files": []
}

Quy tắc:
- Đường dẫn tương đối theo thư mục gốc dự án, dùng dấu /.
- Chỉ đưa vào edit_files những tệp thực sự cần sửa và đã tồn tại trong dự án.
- BẮT BUỘC đưa vào read_only_files các tệp chứa định nghĩa/interface/hàm gọi liên quan để bước Patcher giữ khớp tham số và import 100%.
- Giữ phạm vi tối thiểu (chỉ những tệp cần thiết)."""

    PATCH_PROMPT = """Bạn là Kỹ sư lập trình cao cấp (Multi-File Patcher).
Hãy dựa vào Hồ sơ hiểu dự án, sơ đồ import và nội dung các tệp liên quan để tạo bản vá CHÍNH XÁC theo một trong các định dạng đánh dấu bên dưới (KHÔNG giải thích ngoài các khối).

1) Ghi đè trọn nội dung tệp đã có (khuyên dùng cho tệp ngắn dưới 250 dòng để tránh lệch khớp dòng):
<<<WRITE_FILE: duong/dan/tuong_doi.py>>>
(Toàn bộ nội dung tệp sau khi sửa)
<<<END_WRITE_FILE>>>

2) Hoặc sửa từng đoạn trong tệp đã có:
<<<FILE: duong/dan/tuong_doi.py>>>
<<<SEARCH>>>
(Chép NGUYÊN VĂN từng dòng code gốc, đủ ngữ cảnh để xuất hiện DUY NHẤT 1 lần trong tệp)
<<<DIVIDER>>>
(Code mới thay thế; để trống nếu muốn xóa đoạn gốc)
<<<END_EDIT>>>
<<<END_FILE>>>

3) Tạo tệp mới:
<<<CREATE_FILE: duong/dan/tep_moi.py>>>
(Toàn bộ nội dung tệp mới)
<<<END_CREATE_FILE>>>

4) Xóa tệp:
<<<DELETE_FILE: duong/dan/tep_cu.py>>>

Quy tắc bắt buộc:
- Dùng đúng đường dẫn tương đối theo thư mục gốc dự án (VD: pricing.py).
- Nếu dùng <<<SEARCH>>>, giữ đúng khoảng trắng thụt lề (indentation) của mã gốc.
- Đảm bảo import, tên hàm, tham số và kiểu trả về khớp nhau giữa TẤT CẢ các tệp sửa, tạo mới và các tệp gọi tới chúng.
- Không sửa lan man phần không liên quan."""

    FALLBACK_JSON_PATCH_PROMPT = """Bạn là Kỹ sư lập trình cao cấp (Multi-File Patcher).
Lần trước định dạng bản vá bị lỗi. Lần này hãy trả về DUY NHẤT một JSON hợp lệ (không thêm văn bản bên ngoài JSON) chứa TOÀN BỘ nội dung sau khi sửa của từng tệp cần thay đổi:
{
  "writes": [
    {
      "path": "duong/dan/tuong_doi.py",
      "content": "toàn bộ nội dung tệp sau khi sửa (dùng \\n cho xuống dòng)"
    }
  ],
  "deletes": []
}

Quy tắc bắt buộc:
- Trường "content" phải là TOÀN BỘ nội dung tệp hoàn chỉnh, chạy được ngay, không cắt bớt bằng "...".
- Chỉ liệt kê các tệp thực sự cần sửa hoặc tạo mới, dùng đường dẫn tương đối theo gốc dự án."""

    # Biểu thức chính quy chịu lỗi khoảng trắng / chữ hoa-thường / markdown bao quanh thẻ
    _RE_FILE = re.compile(r"^<<<\s*FILE\s*:\s*(.+?)\s*>>>$", re.IGNORECASE)
    _RE_WRITE_FILE = re.compile(
        r"^<<<\s*(?:WRITE_FILE|UPDATE_FILE|REPLACE_FILE|OVERWRITE_FILE)\s*:\s*(.+?)\s*>>>$",
        re.IGNORECASE,
    )
    _RE_CREATE_FILE = re.compile(r"^<<<\s*CREATE_FILE\s*:\s*(.+?)\s*>>>$", re.IGNORECASE)
    _RE_DELETE_FILE = re.compile(r"^<<<\s*DELETE_FILE\s*:\s*(.+?)\s*>>>$", re.IGNORECASE)
    _RE_SEARCH = re.compile(r"^(?:<<<\s*SEARCH\s*>>>|<{5,}\s*SEARCH.*)$", re.IGNORECASE)
    _RE_DIVIDER = re.compile(r"^(?:<<<\s*(?:DIVIDER|REPLACE|SEPARATOR)\s*>>>|={5,})$", re.IGNORECASE)
    _RE_END_EDIT = re.compile(r"^(?:<<<\s*END_EDIT\s*>>>|>{5,}\s*REPLACE.*)$", re.IGNORECASE)
    _RE_END_FILE = re.compile(r"^<<<\s*END_FILE\s*>>>$", re.IGNORECASE)
    _RE_END_WRITE = re.compile(
        r"^<<<\s*END_(?:WRITE|UPDATE|REPLACE|OVERWRITE)_FILE\s*>>>$", re.IGNORECASE
    )
    _RE_END_CREATE = re.compile(r"^<<<\s*END_CREATE_FILE\s*>>>$", re.IGNORECASE)

    def __init__(
        self,
        backup_root: str = r"D:\multiAgent_backups",
        llm_role_name: str = "code",
    ):
        self.backup_root = Path(backup_root)
        self.backup_root.mkdir(parents=True, exist_ok=True)
        self.pending_path = self.backup_root / "pending_tx.json"
        self.preview_dir = self.backup_root / "preview_staged"
        self.llm_role_name = llm_role_name
        self.context_manager = ProjectContextManager(
            cache_root=str(self.backup_root / "project_contexts")
        )

    # ------------------------------------------------------------------
    # Tiện ích an toàn đường dẫn, ghi tệp & JSON
    # ------------------------------------------------------------------
    @staticmethod
    def _normalize_rel_path(root_dir: Path, raw_path: str) -> str:
        cleaned = raw_path.strip().strip("`\"'").replace("\\", "/")
        if not cleaned:
            return ""
        # Nếu LLM trả về đường dẫn tuyệt đối nằm trong dự án -> đổi về tương đối
        try:
            cand = Path(cleaned)
            if cand.is_absolute():
                rel = cand.resolve().relative_to(root_dir.resolve())
                return rel.as_posix()
        except Exception:
            pass
        while cleaned.startswith("./"):
            cleaned = cleaned[2:]
        return cleaned.lstrip("/")

    @classmethod
    def _safe_resolve(cls, root_dir: Path, rel_path: str) -> Path:
        normalized = cls._normalize_rel_path(root_dir, rel_path)
        if not normalized:
            raise ValueError("Đường dẫn tệp trống.")
        full = (root_dir / normalized).resolve()
        if not full.is_relative_to(root_dir.resolve()):
            raise ValueError(f"Từ chối thao tác ngoài thư mục dự án: {rel_path}")
        return full

    @staticmethod
    def _write_text_exact(path: Path, content: str) -> None:
        """Ghi nguyên văn chuỗi ký tự xuống đĩa (tránh nhân đôi CRLF trên Windows)."""
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w", encoding="utf-8", newline="") as f:
            f.write(content)

    @staticmethod
    def _strip_reasoning_tags(raw: str) -> str:
        """Loại bỏ khối <think>...</think> hoặc <thought>...</thought> nếu mô hình suy luận in ra."""
        return re.sub(r"<(?:think|thought)>.*?</(?:think|thought)>", "", raw, flags=re.DOTALL | re.IGNORECASE).strip()

    @classmethod
    def _extract_json(cls, raw: str) -> dict[str, Any]:
        cleaned = cls._strip_reasoning_tags(raw)
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start == -1 or end == -1 or end <= start:
            raise ValueError(f"LLM không trả về JSON hợp lệ:\n{cleaned[:300]}")
        return json.loads(cleaned[start : end + 1])

    def _call_llm(self, system_prompt: str, user_prompt: str) -> str:
        with llm_role(self.llm_role_name):
            return invoke_llm(system_prompt, user_prompt).strip()

    def _cleanup_preview_dir(self) -> None:
        shutil.rmtree(self.preview_dir, ignore_errors=True)

    def discard_pending(self) -> None:
        """Xóa bản nháp đang chờ xác nhận và dọn thư mục Diff xem trước."""
        self.pending_path.unlink(missing_ok=True)
        self._cleanup_preview_dir()

    # ------------------------------------------------------------------
    # Bước 1: Quét cây dự án & tạo Repo Map giàu ngữ cảnh
    # ------------------------------------------------------------------
    def build_repo_map(self, root_dir: str, max_files: int = 160) -> str:
        scan = self.context_manager.scan_project(root_dir, max_files=max_files)
        return self.context_manager.build_repo_map_from_scan(scan)

    # ------------------------------------------------------------------
    # Bước 2: Lập kế hoạch dựa trên toàn bộ ngữ cảnh dự án
    # ------------------------------------------------------------------
    def select_files_and_plan(
        self,
        root_dir: str,
        instruction: str,
        scan: dict[str, Any] | None = None,
        project_brief: str = "",
        full_code_context: str = "",
        user_goal: str = "",
    ) -> dict[str, Any]:
        if scan is None:
            scan = self.context_manager.scan_project(root_dir)

        repo_map = self.context_manager.build_repo_map_from_scan(scan)
        import_graph_text = self.context_manager.build_import_graph_text(scan)

        sections = [f"Yêu cầu thay đổi:\n{instruction}"]
        if user_goal.strip():
            sections.append(f"Mục tiêu ứng dụng do người dùng mô tả:\n{user_goal.strip()}")
        if project_brief.strip():
            sections.append(f"HỒ SƠ HIỂU DỰ ÁN:\n{project_brief.strip()}")
        sections.append(f"BẢN ĐỒ DỰ ÁN (Repo Map):\n{repo_map}")
        sections.append(f"SƠ ĐỒ PHỤ THUỘC IMPORT:\n{import_graph_text}")
        if full_code_context.strip():
            sections.append(f"NỘI DUNG MÃ NGUỒN TOÀN DỰ ÁN:\n{full_code_context}")

        raw = self._call_llm(self.PLAN_PROMPT, "\n\n".join(sections))
        data = self._extract_json(raw)

        root = Path(root_dir).resolve()

        def _filter_paths(items: Any, check_exists: bool, must_be_file: bool = True) -> list[str]:
            out: list[str] = []
            for item in (items if isinstance(items, list) else []):
                if not isinstance(item, str):
                    continue
                norm = self._normalize_rel_path(root, item)
                if not norm:
                    continue
                try:
                    full = self._safe_resolve(root, norm)
                except ValueError:
                    continue
                if check_exists:
                    if (must_be_file and full.is_file()) or (not must_be_file and full.exists()):
                        out.append(norm)
                else:
                    if not full.exists():
                        out.append(norm)
            return list(dict.fromkeys(out))

        edit_files = _filter_paths(data.get("edit_files", []), check_exists=True, must_be_file=True)
        read_only = [
            f
            for f in _filter_paths(data.get("read_only_files", []), check_exists=True, must_be_file=True)
            if f not in edit_files
        ]
        create_files = _filter_paths(data.get("create_files", []), check_exists=False)
        delete_files = _filter_paths(data.get("delete_files", []), check_exists=True, must_be_file=True)

        return {
            "plan": str(data.get("plan") or "").strip(),
            "edit_files": edit_files,
            "read_only_files": read_only,
            "create_files": create_files,
            "delete_files": delete_files,
        }

    # ------------------------------------------------------------------
    # Bước 3: Phân tích cú pháp khối Patch (Marker + JSON + Markdown dự phòng)
    # ------------------------------------------------------------------
    @staticmethod
    def _clean_marker_line(line: str) -> str:
        s = line.strip()
        # Gỡ định dạng bold/backtick bao quanh thẻ (VD: **<<<FILE: a.py>>>** hoặc `<<<SEARCH>>>`)
        if s.startswith("**") and s.endswith("**") and len(s) > 4:
            s = s[2:-2].strip()
        if s.startswith("`") and s.endswith("`") and len(s) > 2:
            s = s[1:-1].strip()
        return s

    @staticmethod
    def _strip_wrapping_code_fence(lines: list[str]) -> list[str]:
        """Nếu LLM bọc nội dung bên trong thẻ bằng ```python ... ``` thì gỡ cặp fence ngoài cùng."""
        if not lines:
            return lines
        start = 0
        end = len(lines) - 1
        while start <= end and not lines[start].strip():
            start += 1
        while end >= start and not lines[end].strip():
            end -= 1
        if end > start and lines[start].strip().startswith("```") and lines[end].strip() == "```":
            return lines[start + 1 : end]
        return lines

    @classmethod
    def _parse_json_patch_fallback(cls, raw_output: str) -> dict[str, Any]:
        edits: dict[str, list[tuple[str, str]]] = {}
        writes: dict[str, str] = {}
        creates: dict[str, str] = {}
        deletes: list[str] = []

        try:
            data = cls._extract_json(raw_output)
        except Exception:
            return {"edits": edits, "writes": writes, "creates": creates, "deletes": deletes}

        if not isinstance(data, dict):
            return {"edits": edits, "writes": writes, "creates": creates, "deletes": deletes}

        for item in data.get("writes") or []:
            if isinstance(item, dict) and item.get("path") and isinstance(item.get("content"), str):
                p = str(item["path"]).strip().replace("\\", "/")
                content = item["content"]
                writes[p] = content if content.endswith("\n") else content + "\n"

        for item in data.get("creates") or []:
            if isinstance(item, dict) and item.get("path") and isinstance(item.get("content"), str):
                p = str(item["path"]).strip().replace("\\", "/")
                content = item["content"]
                creates[p] = content if content.endswith("\n") else content + "\n"

        for item in data.get("edits") or []:
            if isinstance(item, dict) and item.get("path"):
                p = str(item["path"]).strip().replace("\\", "/")
                if isinstance(item.get("search"), str) and isinstance(item.get("replace"), str):
                    edits.setdefault(p, []).append((item["search"], item["replace"]))
                elif isinstance(item.get("content"), str):
                    content = item["content"]
                    writes[p] = content if content.endswith("\n") else content + "\n"

        for item in data.get("deletes") or []:
            if isinstance(item, str) and item.strip():
                p = item.strip().replace("\\", "/")
                if p not in deletes:
                    deletes.append(p)

        return {"edits": edits, "writes": writes, "creates": creates, "deletes": deletes}

    @classmethod
    def _parse_markdown_codeblock_fallback(
        cls,
        raw_output: str,
        expected_files: list[str] | None = None,
    ) -> dict[str, Any]:
        """Dự phòng khi LLM trả lời bằng khối mã Markdown thông thường kèm tên tệp."""
        writes: dict[str, str] = {}
        expected = [f.strip().replace("\\", "/") for f in (expected_files or []) if f.strip()]
        if not expected:
            return {"edits": {}, "writes": writes, "creates": {}, "deletes": []}

        # Tìm các khối ```lang\n...\n```
        fence_re = re.compile(r"```([^\n`]*)\n(.*?)```", re.DOTALL)
        matches = list(fence_re.finditer(raw_output))
        if not matches:
            return {"edits": {}, "writes": writes, "creates": {}, "deletes": []}

        # Gắn tên tệp theo header ngay phía trên khối code hoặc trên chính dòng ```lang:path
        for m in matches:
            header_info = m.group(1).strip()
            code_body = m.group(2)
            if not code_body.strip():
                continue

            prefix_window = raw_output[max(0, m.start() - 220) : m.start()]
            context_hint = f"{prefix_window}\n{header_info}".replace("\\", "/")

            matched_file = None
            for ef in expected:
                if ef in context_hint or Path(ef).name in context_hint:
                    matched_file = ef
                    break

            if matched_file:
                writes[matched_file] = code_body if code_body.endswith("\n") else code_body + "\n"

        # Nếu chỉ có đúng 1 tệp cần sửa và có đúng 1 khối code phù hợp
        if not writes and len(expected) == 1 and len(matches) == 1:
            body = matches[0].group(2)
            if body.strip():
                writes[expected[0]] = body if body.endswith("\n") else body + "\n"

        return {"edits": {}, "writes": writes, "creates": {}, "deletes": []}

    @classmethod
    def parse_patch_blocks(
        cls,
        raw_output: str,
        expected_files: list[str] | None = None,
    ) -> dict[str, Any]:
        cleaned = cls._strip_reasoning_tags(raw_output)
        edits: dict[str, list[tuple[str, str]]] = {}
        writes: dict[str, str] = {}
        creates: dict[str, str] = {}
        deletes: list[str] = []

        state = "IDLE"
        current_file = ""
        search_buf: list[str] = []
        replace_buf: list[str] = []
        file_buf: list[str] = []

        def _flush_active() -> None:
            nonlocal state, search_buf, replace_buf, file_buf
            if state == "IN_REPLACE" and current_file:
                s_lines = cls._strip_wrapping_code_fence(search_buf)
                r_lines = cls._strip_wrapping_code_fence(replace_buf)
                edits.setdefault(current_file, []).append(("\n".join(s_lines), "\n".join(r_lines)))
            elif state == "IN_WRITE" and current_file:
                w_lines = cls._strip_wrapping_code_fence(file_buf)
                writes[current_file] = "\n".join(w_lines) + "\n"
            elif state == "IN_CREATE" and current_file:
                c_lines = cls._strip_wrapping_code_fence(file_buf)
                creates[current_file] = "\n".join(c_lines) + "\n"
            search_buf = []
            replace_buf = []
            file_buf = []

        for raw_line in cleaned.splitlines():
            marker = cls._clean_marker_line(raw_line)

            # Kiểm tra thẻ bắt đầu tệp mới (cho phép tự chốt khối cũ nếu LLM quên thẻ đóng)
            m_file = cls._RE_FILE.match(marker)
            m_write = cls._RE_WRITE_FILE.match(marker)
            m_create = cls._RE_CREATE_FILE.match(marker)
            m_delete = cls._RE_DELETE_FILE.match(marker)

            if m_file:
                _flush_active()
                current_file = m_file.group(1).strip().strip("`\"'").replace("\\", "/")
                edits.setdefault(current_file, [])
                state = "IN_FILE"
                continue

            if m_write:
                _flush_active()
                current_file = m_write.group(1).strip().strip("`\"'").replace("\\", "/")
                file_buf = []
                state = "IN_WRITE"
                continue

            if m_create:
                _flush_active()
                current_file = m_create.group(1).strip().strip("`\"'").replace("\\", "/")
                file_buf = []
                state = "IN_CREATE"
                continue

            if m_delete:
                _flush_active()
                del_path = m_delete.group(1).strip().strip("`\"'").replace("\\", "/")
                if del_path and del_path not in deletes:
                    deletes.append(del_path)
                state = "IDLE"
                continue

            if state == "IN_WRITE":
                if cls._RE_END_WRITE.match(marker) or cls._RE_END_FILE.match(marker):
                    _flush_active()
                    state = "IDLE"
                else:
                    file_buf.append(raw_line)

            elif state == "IN_CREATE":
                if cls._RE_END_CREATE.match(marker) or cls._RE_END_FILE.match(marker):
                    _flush_active()
                    state = "IDLE"
                else:
                    file_buf.append(raw_line)

            elif state == "IN_FILE":
                if cls._RE_SEARCH.match(marker):
                    search_buf = []
                    state = "IN_SEARCH"
                elif cls._RE_END_FILE.match(marker):
                    state = "IDLE"

            elif state == "IN_SEARCH":
                if cls._RE_DIVIDER.match(marker):
                    replace_buf = []
                    state = "IN_REPLACE"
                else:
                    search_buf.append(raw_line)

            elif state == "IN_REPLACE":
                if cls._RE_END_EDIT.match(marker):
                    _flush_active()
                    state = "IN_FILE"
                elif cls._RE_END_FILE.match(marker):
                    _flush_active()
                    state = "IDLE"
                elif cls._RE_SEARCH.match(marker):
                    _flush_active()
                    search_buf = []
                    state = "IN_SEARCH"
                else:
                    replace_buf.append(raw_line)

        _flush_active()
        edits = {k: v for k, v in edits.items() if v}

        if any([edits, writes, creates, deletes]):
            return {"edits": edits, "writes": writes, "creates": creates, "deletes": deletes}

        # Dự phòng 1: JSON patch
        json_ops = cls._parse_json_patch_fallback(cleaned)
        if any([json_ops["edits"], json_ops["writes"], json_ops["creates"], json_ops["deletes"]]):
            return json_ops

        # Dự phòng 2: Khối mã Markdown kèm tên tệp
        return cls._parse_markdown_codeblock_fallback(cleaned, expected_files=expected_files)

    # ------------------------------------------------------------------
    # Bước 4: Áp dụng thử trên RAM, kiểm tra cú pháp & ghi nguyên tử
    # ------------------------------------------------------------------
    @staticmethod
    def _validate_content(rel_path: str, content: str) -> str | None:
        ext = Path(rel_path).suffix.lower()
        if ext == ".py":
            try:
                ast.parse(content, filename=rel_path)
            except SyntaxError as exc:
                return f"Lỗi cú pháp Python tại {rel_path} (dòng {exc.lineno}): {exc.msg}"
        elif ext == ".json":
            try:
                json.loads(content)
            except json.JSONDecodeError as exc:
                return f"Lỗi cú pháp JSON tại {rel_path} (dòng {exc.lineno}): {exc.msg}"
        return None

    @staticmethod
    def _find_first_changed_line(original: str, updated: str) -> int:
        orig_lines = original.splitlines()
        new_lines = updated.splitlines()
        matcher = difflib.SequenceMatcher(None, orig_lines, new_lines)
        for tag, _i1, _i2, j1, _j2 in matcher.get_opcodes():
            if tag != "equal":
                return max(1, min(j1 + 1, max(1, len(new_lines))))
        return 1

    @staticmethod
    def _apply_search_replace_tolerant(content: str, search_text: str, replace_text: str) -> tuple[str | None, str | None]:
        """Khớp nguyên văn trước; nếu lệch khoảng trắng cuối dòng thì khớp theo từng dòng đã rstrip."""
        count = content.count(search_text)
        if count == 1:
            return content.replace(search_text, replace_text, 1), None
        if count > 1:
            return None, f"đoạn SEARCH xuất hiện {count} lần — cần thêm dòng ngữ cảnh."

        # Dự phòng khớp theo từng dòng bỏ khoảng trắng cuối dòng
        src_lines = content.splitlines()
        needle_lines = [l.rstrip() for l in search_text.splitlines()]
        # Bỏ dòng trống thừa ở đầu/cuối khối SEARCH nếu có
        while needle_lines and needle_lines[0] == "":
            needle_lines.pop(0)
        while needle_lines and needle_lines[-1] == "":
            needle_lines.pop()

        if not needle_lines:
            return None, "khối SEARCH trống."

        n = len(needle_lines)
        matches: list[int] = []
        for idx in range(0, len(src_lines) - n + 1):
            window = [src_lines[idx + k].rstrip() for k in range(n)]
            if window == needle_lines:
                matches.append(idx)

        if len(matches) == 1:
            pos = matches[0]
            rep_lines = replace_text.splitlines()
            merged = src_lines[:pos] + rep_lines + src_lines[pos + n :]
            trailing_nl = "\n" if content.endswith("\n") else ""
            return "\n".join(merged) + trailing_nl, None
        if len(matches) > 1:
            return None, f"đoạn SEARCH khớp {len(matches)} vị trí — cần thêm dòng ngữ cảnh."

        return None, f"không tìm thấy đoạn SEARCH khớp nguyên văn:\n{search_text[:200]}"

    def stage_and_validate(self, root_dir: str, ops: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        root = Path(root_dir).resolve()
        errors: list[str] = []
        staged_writes: dict[str, dict[str, Any]] = {}
        staged_deletes: list[str] = []
        diffs: list[str] = []

        # 1) Các tệp ghi đè trọn nội dung (<<<WRITE_FILE>>> / JSON / Markdown fallback)
        for raw_rel, new_content in ops.get("writes", {}).items():
            rel = self._normalize_rel_path(root, raw_rel)
            try:
                full = self._safe_resolve(root, rel)
            except ValueError as exc:
                errors.append(str(exc))
                continue

            updated = new_content.replace("\r\n", "\n")
            syn_err = self._validate_content(rel, updated)
            if syn_err:
                errors.append(syn_err)
                continue

            if full.is_file():
                raw_text = full.read_text(encoding="utf-8")
                use_crlf = "\r\n" in raw_text
                original = raw_text.replace("\r\n", "\n")
                if updated == original:
                    errors.append(f"{rel}: nội dung sau khi sửa giống hệt bản gốc (chưa có thay đổi).")
                    continue

                diff_lines = list(
                    difflib.unified_diff(
                        original.splitlines(),
                        updated.splitlines(),
                        fromfile=f"a/{rel}",
                        tofile=f"b/{rel}",
                        lineterm="",
                        n=2,
                    )
                )
                added = sum(1 for l in diff_lines if l.startswith("+") and not l.startswith("+++"))
                removed = sum(1 for l in diff_lines if l.startswith("-") and not l.startswith("---"))
                diffs.append(f"[SỬA] {rel} (+{added} / -{removed} dòng)\n" + "\n".join(diff_lines[:40]))

                first_line = self._find_first_changed_line(original, updated)
                final_text = updated.replace("\n", "\r\n") if use_crlf else updated
                staged_writes[rel] = {
                    "content": final_text,
                    "is_new": False,
                    "first_line": first_line,
                }
            else:
                line_count = len(updated.splitlines())
                diffs.append(f"[TẠO MỚI] {rel} ({line_count} dòng)")
                staged_writes[rel] = {
                    "content": updated,
                    "is_new": True,
                    "first_line": 1,
                }

        # 2) Các tệp sửa theo khối SEARCH/DIVIDER
        for raw_rel, chunks in ops.get("edits", {}).items():
            rel = self._normalize_rel_path(root, raw_rel)
            if rel in staged_writes:
                continue
            try:
                full = self._safe_resolve(root, rel)
            except ValueError as exc:
                errors.append(str(exc))
                continue

            if not full.is_file():
                errors.append(f"Không tìm thấy tệp cần sửa: {rel}")
                continue

            raw_text = full.read_text(encoding="utf-8")
            use_crlf = "\r\n" in raw_text
            original = raw_text.replace("\r\n", "\n")
            updated = original

            file_ok = True
            for idx, (search_text, replace_text) in enumerate(chunks, start=1):
                if not search_text.strip():
                    errors.append(f"{rel} (khối #{idx}): khối SEARCH trống.")
                    file_ok = False
                    break
                next_text, err_msg = self._apply_search_replace_tolerant(updated, search_text, replace_text)
                if err_msg or next_text is None:
                    errors.append(f"{rel} (khối #{idx}): {err_msg}")
                    file_ok = False
                    break
                updated = next_text

            if not file_ok:
                continue

            if updated == original:
                errors.append(f"{rel}: không có thay đổi nào sau khi áp dụng bản vá.")
                continue

            syn_err = self._validate_content(rel, updated)
            if syn_err:
                errors.append(syn_err)
                continue

            diff_lines = list(
                difflib.unified_diff(
                    original.splitlines(),
                    updated.splitlines(),
                    fromfile=f"a/{rel}",
                    tofile=f"b/{rel}",
                    lineterm="",
                    n=2,
                )
            )
            added = sum(1 for l in diff_lines if l.startswith("+") and not l.startswith("+++"))
            removed = sum(1 for l in diff_lines if l.startswith("-") and not l.startswith("---"))
            diffs.append(f"[SỬA] {rel} (+{added} / -{removed} dòng)\n" + "\n".join(diff_lines[:40]))

            first_line = self._find_first_changed_line(original, updated)
            final_text = updated.replace("\n", "\r\n") if use_crlf else updated
            staged_writes[rel] = {
                "content": final_text,
                "is_new": False,
                "first_line": first_line,
            }

        # 3) Các tệp tạo mới
        for raw_rel, content in ops.get("creates", {}).items():
            rel = self._normalize_rel_path(root, raw_rel)
            if rel in staged_writes:
                continue
            try:
                full = self._safe_resolve(root, rel)
            except ValueError as exc:
                errors.append(str(exc))
                continue

            if full.exists():
                errors.append(f"Tệp tạo mới đã tồn tại: {rel} (hãy dùng khối <<<WRITE_FILE>>> hoặc <<<FILE>>> để sửa).")
                continue

            clean_content = content.replace("\r\n", "\n")
            syn_err = self._validate_content(rel, clean_content)
            if syn_err:
                errors.append(syn_err)
                continue

            line_count = len(clean_content.splitlines())
            diffs.append(f"[TẠO MỚI] {rel} ({line_count} dòng)")
            staged_writes[rel] = {
                "content": clean_content,
                "is_new": True,
                "first_line": 1,
            }

        # 4) Các tệp xóa
        for raw_rel in ops.get("deletes", []):
            rel = self._normalize_rel_path(root, raw_rel)
            try:
                full = self._safe_resolve(root, rel)
            except ValueError as exc:
                errors.append(str(exc))
                continue
            if not full.is_file():
                errors.append(f"Không tìm thấy tệp cần xóa: {rel}")
                continue
            staged_deletes.append(rel)
            diffs.append(f"[XÓA] {rel}")

        staged = {
            "root_dir": str(root),
            "writes": staged_writes,
            "deletes": staged_deletes,
            "diff_preview": "\n\n".join(diffs),
        }
        return staged, errors

    def _build_committed_file_details(
        self, staged: dict[str, Any], tx_id: str
    ) -> tuple[list[str], list[dict[str, Any]]]:
        root = Path(staged["root_dir"]).resolve()
        orig_dir = self.backup_root / tx_id / "originals"
        touched_paths: list[str] = []
        file_details: list[dict[str, Any]] = []

        for rel, meta in staged["writes"].items():
            abs_path = self._safe_resolve(root, rel)
            bak_path = orig_dir / rel
            touched_paths.append(str(abs_path))
            file_details.append(
                {
                    "rel": rel,
                    "abs_path": str(abs_path),
                    "backup_path": str(bak_path) if (not meta.get("is_new") and bak_path.is_file()) else None,
                    "first_line": int(meta.get("first_line", 1)),
                    "is_new": bool(meta.get("is_new", False)),
                }
            )

        return touched_paths, file_details

    def commit_staged(self, staged: dict[str, Any], plan: str = "") -> str:
        root = Path(staged["root_dir"]).resolve()
        tx_id = datetime.now().strftime("%Y%m%d_%H%M%S")
        tx_dir = self.backup_root / tx_id
        orig_dir = tx_dir / "originals"
        orig_dir.mkdir(parents=True, exist_ok=True)

        manifest: dict[str, Any] = {
            "tx_id": tx_id,
            "root_dir": str(root),
            "plan": plan,
            "modified": [],
            "created": [],
            "deleted": [],
            "rolled_back": False,
        }

        for rel, meta in staged["writes"].items():
            full = self._safe_resolve(root, rel)
            if meta["is_new"]:
                manifest["created"].append(rel)
            else:
                bak_path = orig_dir / rel
                bak_path.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(full, bak_path)
                manifest["modified"].append(rel)

        for rel in staged["deletes"]:
            full = self._safe_resolve(root, rel)
            bak_path = orig_dir / rel
            bak_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(full, bak_path)
            manifest["deleted"].append(rel)

        manifest_path = tx_dir / "manifest.json"
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

        try:
            for rel, meta in staged["writes"].items():
                full = self._safe_resolve(root, rel)
                self._write_text_exact(full, meta["content"])

            for rel in staged["deletes"]:
                full = self._safe_resolve(root, rel)
                if full.exists():
                    full.unlink()
        except Exception:
            self._restore_from_manifest(tx_dir)
            raise

        return tx_id

    def _restore_from_manifest(self, tx_dir: Path) -> list[str]:
        manifest_path = tx_dir / "manifest.json"
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        root = Path(manifest["root_dir"]).resolve()
        orig_dir = tx_dir / "originals"
        restored: list[str] = []

        for rel in manifest.get("modified", []) + manifest.get("deleted", []):
            src = orig_dir / rel
            if src.is_file():
                dst = self._safe_resolve(root, rel)
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(src, dst)
                restored.append(f"khôi phục {rel}")

        for rel in manifest.get("created", []):
            dst = self._safe_resolve(root, rel)
            if dst.exists():
                dst.unlink()
                restored.append(f"gỡ tệp mới {rel}")

        manifest["rolled_back"] = True
        manifest_path.write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
        return restored

    def rollback(self, tx_id: str | None = None) -> dict[str, Any]:
        if tx_id:
            target = self.backup_root / tx_id
            if not (target / "manifest.json").is_file():
                return {"ok": False, "summary": f"Không tìm thấy bản sao lưu '{tx_id}'."}
        else:
            candidates = sorted(
                (p for p in self.backup_root.iterdir() if p.is_dir() and (p / "manifest.json").is_file()),
                reverse=True,
            )
            target = None
            for cand in candidates:
                meta = json.loads((cand / "manifest.json").read_text(encoding="utf-8"))
                if not meta.get("rolled_back"):
                    target = cand
                    break
            if target is None:
                return {"ok": False, "summary": "Không còn giao dịch sửa đa tệp nào để hoàn tác."}

        actions = self._restore_from_manifest(target)
        return {
            "ok": True,
            "tx_id": target.name,
            "summary": f"Đã hoàn tác giao dịch [{target.name}]: " + ", ".join(actions),
        }

    def apply_pending(self) -> dict[str, Any]:
        if not self.pending_path.is_file():
            return {"ok": False, "summary": "Hiện không có bản sửa đa tệp nào đang chờ xác nhận."}

        payload = json.loads(self.pending_path.read_text(encoding="utf-8"))
        staged = payload["staged"]
        tx_id = self.commit_staged(staged, plan=payload.get("plan", ""))
        self.discard_pending()

        touched_paths, file_details = self._build_committed_file_details(staged, tx_id)
        total = len(staged["writes"]) + len(staged["deletes"])
        return {
            "ok": True,
            "tx_id": tx_id,
            "files": touched_paths,
            "file_details": file_details,
            "summary": f"Đã áp dụng xong {total} tệp (mã sao lưu: {tx_id}).\n{payload.get('plan', '')}",
        }

    # ------------------------------------------------------------------
    # Hàm điều phối chính (có nạp Hồ sơ dự án & toàn bộ mã nguồn)
    # ------------------------------------------------------------------
    def _build_patch_context(
        self,
        root: Path,
        instruction: str,
        plan_info: dict[str, Any],
        previous_errors: list[str] | None = None,
        project_brief: str = "",
        import_graph_text: str = "",
        repo_map_text: str = "",
        user_goal: str = "",
    ) -> str:
        blocks: list[str] = [
            f"Yêu cầu:\n{instruction}",
            f"Kế hoạch:\n{plan_info['plan']}",
            f"Tệp cần sửa: {plan_info['edit_files']}",
            f"Tệp cần tạo mới: {plan_info['create_files']}",
            f"Tệp cần xóa: {plan_info['delete_files']}",
        ]

        if user_goal.strip():
            blocks.append(f"MỤC TIÊU ỨNG DỤNG:\n{user_goal.strip()}")
        if project_brief.strip():
            blocks.append(f"HỒ SƠ HIỂU DỰ ÁN:\n{project_brief.strip()}")
        if import_graph_text.strip():
            blocks.append(f"SƠ ĐỒ PHỤ THUỘC IMPORT:\n{import_graph_text.strip()}")
        if repo_map_text.strip():
            blocks.append(f"TỔNG QUAN CÁC TỆP KHÁC TRONG DỰ ÁN:\n{repo_map_text.strip()}")

        if previous_errors:
            blocks.append("LỖI LẦN TRƯỚC CẦN SỬA LẠI NGAY:\n" + "\n".join(previous_errors))

        for rel in plan_info["edit_files"]:
            content = self._safe_resolve(root, rel).read_text(encoding="utf-8")
            blocks.append(f"=== TỆP CẦN SỬA: {rel} ===\n{content}")

        for rel in plan_info["read_only_files"]:
            content = self._safe_resolve(root, rel).read_text(encoding="utf-8")
            blocks.append(f"=== TỆP THAM KHẢO (CHỈ ĐỌC): {rel} ===\n{content}")

        return "\n\n".join(blocks)

    def edit_multi_files(
        self,
        root_dir: str,
        instruction: str,
        dry_run: bool = False,
        max_retries: int = 2,
        read_full_project: bool = True,
        user_goal: str = "",
        force_refresh_brief: bool = False,
        max_total_chars: int = 180_000,
    ) -> dict[str, Any]:
        """
        Quy trình trọn gói sửa đa tệp với ngữ cảnh toàn dự án:
        - Hỗ trợ cả khối đánh dấu <<<WRITE_FILE>>> / <<<FILE>>>, JSON patch và Markdown code block dự phòng.
        - Tự động chuyển sang chế độ JSON Patch ở lần thử lại nếu mô hình không tuân thủ thẻ đánh dấu.
        """
        root = Path(root_dir).resolve()
        if not root.is_dir():
            return {"ok": False, "summary": f"Không tìm thấy thư mục dự án: {root}"}

        scan = self.context_manager.scan_project(str(root))
        repo_map_text = self.context_manager.build_repo_map_from_scan(scan)
        import_graph_text = self.context_manager.build_import_graph_text(scan)
        effective_goal = "\n".join(
            p for p in (user_goal.strip(), scan.get("user_goal_file", "").strip()) if p
        ).strip()

        project_brief = ""
        brief_from_cache = False
        try:
            brief_data = self.context_manager.get_or_build_project_brief(
                root_dir=str(root),
                user_goal=user_goal,
                llm_role_name=self.llm_role_name,
                force_refresh=force_refresh_brief,
                max_brief_chars=max_total_chars,
                scan=scan,
            )
            project_brief = brief_data.get("brief", "")
            brief_from_cache = bool(brief_data.get("from_cache"))
        except Exception as exc:
            print(f"[MultiFileEditor] Bỏ qua tạo Hồ sơ dự án do lỗi tạm: {exc}")

        full_code_context = ""
        if read_full_project:
            full_code_context, context_stats = self.context_manager.build_full_context_bundle(
                scan=scan,
                query=f"{effective_goal}\n{instruction}",
                max_total_chars=max_total_chars,
            )
        else:
            context_stats = {
                "files_total": len(scan.get("files", [])),
                "files_full": 0,
                "files_summary_only": len(scan.get("files", [])),
                "skipped_sensitive": scan.get("skipped_sensitive", []),
                "skipped_large": scan.get("skipped_large", []),
                "total_chars": len(repo_map_text),
                "est_tokens": max(1, len(repo_map_text) // 3),
                "fingerprint": scan.get("fingerprint", ""),
            }
        context_stats["has_project_brief"] = bool(project_brief)
        context_stats["brief_from_cache"] = brief_from_cache

        plan_info = self.select_files_and_plan(
            str(root),
            instruction,
            scan=scan,
            project_brief=project_brief,
            full_code_context=full_code_context,
            user_goal=effective_goal,
        )
        expected_targets = list(dict.fromkeys([*plan_info["edit_files"], *plan_info["create_files"]]))
        if not any([plan_info["edit_files"], plan_info["create_files"], plan_info["delete_files"]]):
            return {
                "ok": False,
                "context_stats": context_stats,
                "summary": "AI không tìm thấy tệp nào cần chỉnh sửa cho yêu cầu này.",
            }

        # Kiểm tra dung lượng các tệp cần sửa để quyết định có dùng JSON fallback ở lần thử lại hay không
        total_edit_chars = sum(
            self._safe_resolve(root, rel).stat().st_size
            for rel in plan_info["edit_files"]
            if self._safe_resolve(root, rel).is_file()
        )
        can_use_json_fallback = total_edit_chars <= 40_000

        last_errors: list[str] = []
        staged: dict[str, Any] | None = None

        for attempt in range(max_retries + 1):
            prompt = self._build_patch_context(
                root,
                instruction,
                plan_info,
                previous_errors=last_errors if attempt > 0 else None,
                project_brief=project_brief,
                import_graph_text=import_graph_text,
                repo_map_text=repo_map_text,
                user_goal=effective_goal,
            )
            system_prompt = (
                self.FALLBACK_JSON_PATCH_PROMPT
                if (attempt > 0 and can_use_json_fallback)
                else self.PATCH_PROMPT
            )
            raw_patches = self._call_llm(system_prompt, prompt)
            ops = self.parse_patch_blocks(raw_patches, expected_files=expected_targets)

            if not any([ops["edits"], ops["writes"], ops["creates"], ops["deletes"]]):
                snippet = raw_patches.replace("\n", " ")[:180]
                last_errors = [
                    "Phản hồi LLM không chứa khối bản vá hợp lệ "
                    f"(trích phản hồi: '{snippet}...')."
                ]
                continue

            staged_candidate, errors = self.stage_and_validate(str(root), ops)
            if not errors and (staged_candidate["writes"] or staged_candidate["deletes"]):
                staged = staged_candidate
                break
            last_errors = errors or ["Không tạo được thay đổi hợp lệ nào."]

        if staged is None:
            concise_err = " | ".join(e.replace("\n", " ") for e in last_errors[:3])
            return {
                "ok": False,
                "plan": plan_info["plan"],
                "errors": last_errors,
                "context_stats": context_stats,
                "summary": f"Không áp dụng thay đổi nào do lỗi kiểm tra: {concise_err}",
            }

        touched_files = list(staged["writes"].keys()) + list(staged["deletes"])

        if dry_run:
            self._cleanup_preview_dir()
            self.preview_dir.mkdir(parents=True, exist_ok=True)

            preview_details: list[dict[str, Any]] = []
            for rel, meta in staged["writes"].items():
                orig_abs = self._safe_resolve(root, rel)
                prev_file = self.preview_dir / rel
                self._write_text_exact(prev_file, meta["content"])
                preview_details.append(
                    {
                        "rel": rel,
                        "abs_path": str(orig_abs),
                        "preview_path": str(prev_file),
                        "first_line": int(meta.get("first_line", 1)),
                        "is_new": bool(meta.get("is_new", False)),
                        "is_delete": False,
                    }
                )

            for rel in staged["deletes"]:
                orig_abs = self._safe_resolve(root, rel)
                empty_file = self.preview_dir / f"{rel}.DELETED"
                self._write_text_exact(empty_file, "")
                preview_details.append(
                    {
                        "rel": rel,
                        "abs_path": str(orig_abs),
                        "preview_path": str(empty_file),
                        "first_line": 1,
                        "is_new": False,
                        "is_delete": True,
                    }
                )

            self.pending_path.write_text(
                json.dumps({"plan": plan_info["plan"], "staged": staged}, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            return {
                "ok": True,
                "dry_run": True,
                "plan": plan_info["plan"],
                "files": touched_files,
                "preview_details": preview_details,
                "diff_preview": staged["diff_preview"],
                "context_stats": context_stats,
                "summary": (
                    f"Bản xem trước ({len(touched_files)} tệp): {', '.join(touched_files)}\n"
                    f"Kế hoạch: {plan_info['plan']}\n"
                    "Nhắn 'áp dụng' để ghi thay đổi hoặc 'hủy' để bỏ."
                ),
            }

        tx_id = self.commit_staged(staged, plan=plan_info["plan"])
        touched_paths, file_details = self._build_committed_file_details(staged, tx_id)
        return {
            "ok": True,
            "dry_run": False,
            "tx_id": tx_id,
            "plan": plan_info["plan"],
            "files": touched_paths,
            "file_details": file_details,
            "diff_preview": staged["diff_preview"],
            "context_stats": context_stats,
            "summary": (
                f"Đã sửa đồng bộ {len(touched_files)} tệp (mã sao lưu: {tx_id}): "
                f"{', '.join(touched_files)}\nKế hoạch: {plan_info['plan']}"
            ),
        }