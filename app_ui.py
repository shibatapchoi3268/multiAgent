import os

# Chuyển toàn bộ thư mục tạm và cache sinh mã của comtypes/UIAutomation sang ổ D
os.makedirs(r"D:\temp", exist_ok=True)
os.makedirs(r"D:\comtypes_gen", exist_ok=True)
os.environ["TEMP"] = r"D:\temp"
os.environ["TMP"] = r"D:\temp"

try:
    import comtypes.client
    import comtypes.gen

    comtypes.client.gen_dir = r"D:\comtypes_gen"
    comtypes.gen.__path__ = [r"D:\comtypes_gen", *list(comtypes.gen.__path__)]
except Exception:
    pass

import asyncio
import concurrent.futures
import difflib
import re
import sys
import time
from datetime import datetime
from pathlib import Path
from typing import Any, Tuple

import streamlit as st

from core.orchestrator import MainOrchestrator
from core.project_context import ProjectContextManager
from graph import build_graph
from ui.chat_view import ChatViewComponent
from ui.session_manager import SessionManager
from ui.sidebar import SidebarComponent
from ui.stream_handler import AgentStreamHandler
from ui.theme import ThemeManager

try:
    from core.workflow_graph import build_autonomous_workflow
except ImportError:
    build_autonomous_workflow = None  # type: ignore

try:
    from tools.app_control_agent import AppControlAgent
except ImportError:
    AppControlAgent = None  # type: ignore

try:
    from tools.pc_control_agent import PCControlAgent
except ImportError:
    PCControlAgent = None  # type: ignore

try:
    from tools.web_research_agent import WebResearchAgent
except ImportError:
    WebResearchAgent = None  # type: ignore

try:
    from tools.multi_file_editor import MultiFileEditorAgent
except ImportError:
    MultiFileEditorAgent = None  # type: ignore

DEFAULT_PROJECT_DIR = r"D:\multiAgent"
BACKUP_ROOT_DIR = r"D:\multiAgent_backups"
CODE_OUTPUT_DIR = Path(r"D:\multiAgent\generated_workspace")


@st.cache_resource
def get_compiled_graph():
    return build_graph()


@st.cache_resource
def get_multi_file_editor():
    if MultiFileEditorAgent is None:
        return None
    return MultiFileEditorAgent(backup_root=BACKUP_ROOT_DIR, llm_role_name="code")


@st.cache_resource
def get_project_context_manager():
    return ProjectContextManager(cache_root=str(Path(BACKUP_ROOT_DIR) / "project_contexts"))


@st.cache_resource
def get_autonomous_workflow():
    editor = get_multi_file_editor()
    if build_autonomous_workflow is None or editor is None:
        return None
    return build_autonomous_workflow(
        multi_editor=editor,
        web_research_cls=WebResearchAgent,
        app_control_cls=AppControlAgent,
    )


def _run_async(coro: Any) -> Any:
    """Chạy hàm async (Playwright WebResearchAgent) an toàn trên Windows bên trong Streamlit."""
    def _worker():
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_worker).result()


class MultiAgentApp:
    """Lớp điều khiển chính trên giao diện Web Streamlit (không cần Zalo)."""

    # Khớp đúng yêu cầu CHỈ tạo tệp trống (không kèm yêu cầu viết hàm/nội dung)
    _NATURAL_CREATE_FILE_RE = re.compile(
        r"^(?:(?:hãy|làm\s+ơn|vui\s+lòng|giúp\s+(?:tôi|mình|anh|em)|tôi\s+(?:chỉ\s+)?(?:muốn|cần)|chỉ)\s+)*"
        r"(?:tạo\s+mới|tạo|create|new|make)\s+"
        r"(?:(?:giúp|cho)\s+(?:tôi|mình|anh|em)\s+)?"
        r"(?:một\s+|1\s+)?"
        r"(?:file|tệp\s+tin|tệp)\s+"
        r"(?:mới\s+|trống\s+|rỗng\s+)?"
        r"(?:tên\s+(?:là\s+)?)?"
        r"[\"'`]?([^\s\"'`<>|?*]+\.[A-Za-z0-9_]+)[\"'`]?"
        r"(?:\s+(?:trong|ở|tại)\s+(?:thư\s+mục\s+|folder\s+)?[\"'`]?([A-Za-z]:\\[^\"'`]+?)[\"'`]?)?"
        r"(?:\s+(?:trống|rỗng|empty|thôi|đi|nhé|nha|nhá|(?:giúp|cho)\s+(?:tôi|mình)|(?:và|rồi)?\s*mở\s+(?:trong|trên|lên|bằng)\s+(?:vs\s*code|vscode)|trong\s+(?:vs\s*code|vscode)))*"
        r"[\s.!?]*$",
        re.IGNORECASE,
    )

    def __init__(self) -> None:
        ThemeManager.apply()
        SessionManager.initialize()
        self.sidebar = SidebarComponent()
        self.chat_view = ChatViewComponent()
        self.stream_handler = AgentStreamHandler(get_compiled_graph())
        self.multi_editor = get_multi_file_editor()
        self.project_ctx = get_project_context_manager()
        self.autonomous_workflow = get_autonomous_workflow()

        st.session_state.setdefault("project_dir", DEFAULT_PROJECT_DIR)
        st.session_state.setdefault("project_goal", "")
        st.session_state.setdefault("read_full_project", True)
        st.session_state.setdefault("attach_project_brief", True)
        st.session_state.setdefault("enable_ruff_check", True)
        st.session_state.setdefault("enable_coverage", True)
        st.session_state.setdefault("min_coverage", 0)
        st.session_state.setdefault("auto_rollback_on_fail", True)
        st.session_state.setdefault("auto_max_fix_attempts", 2)
        st.session_state.setdefault("auto_open_vscode", True)
        st.session_state.setdefault("vscode_visual_mode", "diff")
        st.session_state.setdefault("pending_action", None)
        st.session_state.setdefault("last_media", [])
        st.session_state.setdefault("last_edit_comparisons", None)
        st.session_state.setdefault("activity_log", [])

    @staticmethod
    def _extract_code_and_text(message: str) -> Tuple[str, str]:
        match = re.search(r"```(?:python)?\s*(.*?)\s*```", message, re.DOTALL)
        if match:
            code = match.group(1).strip()
            text = message.replace(match.group(0), "").strip()
            return code, text or "Kiểm tra và sửa lỗi đoạn mã nguồn này."
        return "", message

    @staticmethod
    def _find_first_changed_line(original: str, updated: str) -> int:
        """Tìm số dòng đầu tiên (1-indexed) thay đổi giữa bản cũ và bản mới."""
        orig_lines = original.splitlines()
        new_lines = updated.splitlines()
        matcher = difflib.SequenceMatcher(None, orig_lines, new_lines)
        for tag, _i1, _i2, j1, _j2 in matcher.get_opcodes():
            if tag != "equal":
                return max(1, min(j1 + 1, max(1, len(new_lines))))
        return 1

    @staticmethod
    def _resolve_target_path(file_path: str, project_dir: str) -> Path:
        raw = Path(file_path.strip().strip('"').strip("'"))
        if raw.is_absolute():
            return raw.resolve()
        return (Path(project_dir).resolve() / raw).resolve()

    @staticmethod
    def _read_text_safe(path_str: str | None) -> str:
        if not path_str:
            return ""
        p = Path(path_str)
        if not p.is_file():
            return ""
        try:
            return p.read_text(encoding="utf-8", errors="replace").replace("\r\n", "\n")
        except OSError:
            return ""

    # ------------------------------------------------------------------
    # Tạo dữ liệu đối chiếu 2 cột (Trước / Sau) & bảng tóm tắt dòng sửa
    # ------------------------------------------------------------------
    @staticmethod
    def _format_line_range(start: int, end: int, empty_label: str) -> str:
        if end < start:
            return empty_label
        if start == end:
            return f"Dòng {start}"
        return f"Dòng {start}–{end}"

    @classmethod
    def _build_file_comparison(
        cls,
        rel: str,
        abs_path: str,
        before_text: str,
        after_text: str,
        is_new: bool = False,
        is_delete: bool = False,
        context_lines: int = 2,
        max_full_preview_lines: int = 120,
        project_dir: str = "",
    ) -> dict[str, Any]:
        """Phân tích từng mục sửa (file, dải dòng cũ/mới, 2 cột đối chiếu JSON-safe để lưu SQLite)."""
        before_lines = before_text.replace("\r\n", "\n").splitlines()
        after_lines = after_text.replace("\r\n", "\n").splitlines()

        if is_new:
            shown = after_lines[:max_full_preview_lines]
            left_rows: list[list[str]] = [["", "pad", "(Tệp tạo mới — chưa tồn tại trước đó)"]]
            right_rows: list[list[str]] = [[str(idx), "add", line] for idx, line in enumerate(shown, start=1)]
            if len(after_lines) > max_full_preview_lines:
                right_rows.append(
                    ["...", "pad", f"... (ẩn {len(after_lines) - max_full_preview_lines} dòng tiếp theo)"]
                )
            while len(left_rows) < len(right_rows):
                left_rows.append(["", "pad", ""])
            new_rng = f"Dòng 1–{len(after_lines)}" if after_lines else "Tệp trống (0 dòng)"
            return {
                "rel": rel,
                "abs_path": abs_path,
                "project_dir": project_dir,
                "status": "Tạo mới",
                "added": len(after_lines),
                "removed": 0,
                "first_line": 1,
                "old_lines_summary": "Chưa có",
                "new_lines_summary": new_rng,
                "hunks": [
                    {
                        "index": 1,
                        "action": "Tạo tệp mới",
                        "old_range": "Chưa tồn tại",
                        "new_range": new_rng,
                        "jump_line": 1,
                        "left_rows": left_rows,
                        "right_rows": right_rows,
                    }
                ],
            }

        if is_delete:
            shown = before_lines[:max_full_preview_lines]
            left_rows = [[str(idx), "del", line] for idx, line in enumerate(shown, start=1)]
            if len(before_lines) > max_full_preview_lines:
                left_rows.append(
                    ["...", "pad", f"... (ẩn {len(before_lines) - max_full_preview_lines} dòng tiếp theo)"]
                )
            right_rows = [["", "pad", "(Tệp đã được xóa bỏ)"]]
            while len(right_rows) < len(left_rows):
                right_rows.append(["", "pad", ""])
            old_rng = f"Dòng 1–{len(before_lines)}" if before_lines else "Tệp trống"
            return {
                "rel": rel,
                "abs_path": abs_path,
                "project_dir": project_dir,
                "status": "Xóa",
                "added": 0,
                "removed": len(before_lines),
                "first_line": 1,
                "old_lines_summary": old_rng,
                "new_lines_summary": "Đã xóa",
                "hunks": [
                    {
                        "index": 1,
                        "action": "Xóa tệp",
                        "old_range": old_rng,
                        "new_range": "Đã xóa",
                        "jump_line": 1,
                        "left_rows": left_rows,
                        "right_rows": right_rows,
                    }
                ],
            }

        matcher = difflib.SequenceMatcher(None, before_lines, after_lines)
        hunks: list[dict[str, Any]] = []
        old_summaries: list[str] = []
        new_summaries: list[str] = []
        added_total = 0
        removed_total = 0
        first_line = 1

        for h_idx, group in enumerate(matcher.get_grouped_opcodes(n=context_lines), start=1):
            change_ops = [op for op in group if op[0] != "equal"]
            if not change_ops:
                continue

            o_start = min(op[1] for op in change_ops) + 1
            o_end = max(op[2] for op in change_ops)
            n_start = min(op[3] for op in change_ops) + 1
            n_end = max(op[4] for op in change_ops)

            if h_idx == 1:
                first_line = max(1, min(n_start, max(1, len(after_lines))))

            tags = {op[0] for op in change_ops}
            if tags == {"insert"}:
                action_lbl = "Thêm mới"
            elif tags == {"delete"}:
                action_lbl = "Xóa bỏ"
            else:
                action_lbl = "Chỉnh sửa"

            old_empty = "chèn ở đầu tệp" if o_start <= 1 else f"chèn sau dòng {o_start - 1}"
            new_empty = f"xóa tại dòng {max(1, n_start)}"
            old_rng = cls._format_line_range(o_start, o_end, empty_label=old_empty)
            new_rng = cls._format_line_range(n_start, n_end, empty_label=new_empty)
            old_summaries.append(old_rng)
            new_summaries.append(new_rng)

            left_rows = []
            right_rows = []

            for tag, i1, i2, j1, j2 in group:
                if tag == "equal":
                    for offset in range(i2 - i1):
                        left_rows.append([str(i1 + offset + 1), "eq", before_lines[i1 + offset]])
                        right_rows.append([str(j1 + offset + 1), "eq", after_lines[j1 + offset]])
                elif tag == "replace":
                    left_slice = before_lines[i1:i2]
                    right_slice = after_lines[j1:j2]
                    removed_total += len(left_slice)
                    added_total += len(right_slice)
                    span = max(len(left_slice), len(right_slice))
                    for k in range(span):
                        if k < len(left_slice):
                            left_rows.append([str(i1 + k + 1), "del", left_slice[k]])
                        else:
                            left_rows.append(["", "pad", ""])
                        if k < len(right_slice):
                            right_rows.append([str(j1 + k + 1), "add", right_slice[k]])
                        else:
                            right_rows.append(["", "pad", ""])
                elif tag == "delete":
                    removed_total += i2 - i1
                    for k in range(i1, i2):
                        left_rows.append([str(k + 1), "del", before_lines[k]])
                        right_rows.append(["", "pad", ""])
                elif tag == "insert":
                    added_total += j2 - j1
                    for k in range(j1, j2):
                        left_rows.append(["", "pad", ""])
                        right_rows.append([str(k + 1), "add", after_lines[k]])

            hunks.append(
                {
                    "index": h_idx,
                    "action": action_lbl,
                    "old_range": old_rng,
                    "new_range": new_rng,
                    "jump_line": max(1, min(n_start, max(1, len(after_lines)))),
                    "left_rows": left_rows,
                    "right_rows": right_rows,
                }
            )

        return {
            "rel": rel,
            "abs_path": abs_path,
            "project_dir": project_dir,
            "status": "Sửa",
            "added": added_total,
            "removed": removed_total,
            "first_line": first_line,
            "old_lines_summary": ", ".join(old_summaries) or "Không đổi",
            "new_lines_summary": ", ".join(new_summaries) or "Không đổi",
            "hunks": hunks,
        }

    @classmethod
    def _build_comparisons_from_preview(
        cls,
        preview_details: list[dict[str, Any]],
        project_dir: str = "",
    ) -> list[dict[str, Any]]:
        comparisons: list[dict[str, Any]] = []
        for item in preview_details:
            is_new = bool(item.get("is_new", False))
            is_delete = bool(item.get("is_delete", False))
            before_text = "" if is_new else cls._read_text_safe(item.get("abs_path"))
            after_text = "" if is_delete else cls._read_text_safe(item.get("preview_path"))
            comparisons.append(
                cls._build_file_comparison(
                    rel=str(item.get("rel") or Path(item.get("abs_path", "")).name),
                    abs_path=str(item.get("abs_path") or ""),
                    before_text=before_text,
                    after_text=after_text,
                    is_new=is_new,
                    is_delete=is_delete,
                    project_dir=project_dir,
                )
            )
        return comparisons

    @classmethod
    def _build_comparisons_from_committed(
        cls,
        file_details: list[dict[str, Any]],
        project_dir: str = "",
    ) -> list[dict[str, Any]]:
        """Gộp danh sách tệp đã ghi (kể cả khi một tệp bị sửa qua nhiều vòng tự chủ) thành bản đối chiếu trước/sau."""
        grouped: dict[str, dict[str, Any]] = {}
        order: list[str] = []
        for item in file_details:
            abs_p = str(item.get("abs_path") or "")
            if not abs_p:
                continue
            if abs_p not in grouped:
                grouped[abs_p] = {
                    "rel": str(item.get("rel") or Path(abs_p).name),
                    "abs_path": abs_p,
                    "backup_path": item.get("backup_path"),
                    "is_new": bool(item.get("is_new", False)),
                }
                order.append(abs_p)

        comparisons: list[dict[str, Any]] = []
        for abs_p in order:
            meta = grouped[abs_p]
            is_new = bool(meta["is_new"])
            before_text = "" if is_new else cls._read_text_safe(meta.get("backup_path"))
            after_text = cls._read_text_safe(abs_p)
            comparisons.append(
                cls._build_file_comparison(
                    rel=meta["rel"],
                    abs_path=abs_p,
                    before_text=before_text,
                    after_text=after_text,
                    is_new=is_new,
                    is_delete=False,
                    project_dir=project_dir,
                )
            )
        return comparisons

    @staticmethod
    def _format_comparisons_markdown_table(comparisons: list[dict[str, Any]]) -> str:
        """Tạo bảng Markdown liệt kê rõ từng tệp và số dòng đã thay đổi để lưu vào lịch sử chat."""
        if not comparisons:
            return ""
        lines = [
            "| Tệp đã thay đổi | Thao tác | Vị trí dòng cũ | Vị trí dòng mới | Thêm / Bớt |",
            "|---|---|---|---|---|",
        ]
        for comp in comparisons:
            lines.append(
                f"| `{comp['rel']}` | **{comp['status']}** | {comp['old_lines_summary']} | "
                f"{comp['new_lines_summary']} | `+{comp['added']} / -{comp['removed']}` |"
            )
        return "\n".join(lines)

    @staticmethod
    def _log_activity(
        action: str,
        target: str,
        detail: str,
        file_path: str = "",
        line: int = 1,
        status: str = "✅",
        project_dir: str = "",
    ) -> None:
        """Ghi lại mọi thao tác AI đã thực hiện vào bảng theo dõi trong phiên."""
        logs = st.session_state.setdefault("activity_log", [])
        logs.insert(
            0,
            {
                "time": datetime.now().strftime("%H:%M:%S"),
                "status": status,
                "action": action,
                "target": target,
                "detail": detail,
                "file_path": file_path,
                "project_dir": project_dir,
                "line": max(1, int(line or 1)),
            },
        )
        del logs[30:]

    @staticmethod
    def _parse_auto_workflow_command(cmd: str, default_dir: str) -> tuple[str, str] | None:
        text = cmd.strip()
        lower = text.lower()
        body = ""
        for prefix in ("/auto ", "/workflow ", "tự chủ ", "tu chu "):
            if lower.startswith(prefix):
                body = text[len(prefix) :].strip()
                break
        if not body:
            return None
        if "|" in body:
            left, right = body.split("|", 1)
            cand_dir = left.strip().strip('"').strip("'")
            if cand_dir and Path(cand_dir).is_dir() and right.strip():
                return cand_dir, right.strip()
        return default_dir, body

    @staticmethod
    def _parse_multi_edit_command(cmd: str, default_dir: str) -> tuple[str, str] | None:
        text = cmd.strip()
        lower = text.lower()
        body = ""
        for prefix in ("/edit ", "/multi_edit ", "sửa đa tệp ", "sua da tep ", "sửa nhiều tệp ", "sua nhieu tep "):
            if lower.startswith(prefix):
                body = text[len(prefix) :].strip()
                break
        if not body:
            return None
        if "|" in body:
            left, right = body.split("|", 1)
            cand_dir = left.strip().strip('"').strip("'")
            if cand_dir and Path(cand_dir).is_dir() and right.strip():
                return cand_dir, right.strip()
        return default_dir, body

    @staticmethod
    def _parse_new_file_command(cmd: str, default_dir: str) -> tuple[str, str] | None:
        text = cmd.strip()
        lower = text.lower()
        body = ""
        for prefix in ("/newfile ", "/new ", "/create "):
            if lower.startswith(prefix):
                body = text[len(prefix) :].strip()
                break
        if not body:
            return None
        if "|" in body:
            left, right = body.split("|", 1)
            cand_dir = left.strip().strip('"').strip("'")
            if cand_dir and Path(cand_dir).is_dir() and right.strip():
                return cand_dir, right.strip()
        return default_dir, body

    @classmethod
    def _parse_natural_create_file(cls, cmd: str, default_dir: str) -> tuple[str, str] | None:
        """Bắt câu lệnh tiếng Việt tự nhiên CHỈ yêu cầu tạo tệp trống (tránh bị đẩy sang Code Agent)."""
        m = cls._NATURAL_CREATE_FILE_RE.match(cmd.strip())
        if not m:
            return None
        target_file = m.group(1).strip()
        explicit_dir = (m.group(2) or "").strip()
        proj_dir = explicit_dir if (explicit_dir and Path(explicit_dir).is_dir()) else default_dir
        return proj_dir, target_file

    @staticmethod
    def _parse_rollback_command(cmd: str) -> tuple[bool, str | None]:
        text = cmd.strip()
        lower = text.lower()
        if lower in {"/rollback", "rollback", "hoàn tác đa tệp", "hoan tac da tep", "hoàn tác sửa đa tệp"}:
            return True, None
        if lower.startswith("/rollback "):
            tx_id = text[len("/rollback ") :].strip()
            return True, (tx_id or None)
        return False, None

    @staticmethod
    def _open_preview_in_vscode(
        preview_details: list[dict[str, Any]],
        project_dir: str | None = None,
    ) -> int:
        """Mở Diff xanh/đỏ bản xem trước trong ĐÚNG cửa sổ VS Code của project_dir."""
        if AppControlAgent is None or not preview_details:
            return 0
        opened = 0
        for item in preview_details[:4]:
            try:
                if item.get("is_new"):
                    AppControlAgent.open_in_vscode(
                        item["preview_path"],
                        line=1,
                        focus=True,
                        workspace_dir=project_dir,
                    )
                else:
                    AppControlAgent.open_diff_in_vscode(
                        left_path=item["abs_path"],
                        right_path=item["preview_path"],
                        focus=True,
                        jump_to_first_diff=True,
                        workspace_dir=project_dir,
                    )
                opened += 1
            except Exception:
                pass
        return opened

    def _discard_pending_multi_edit(self) -> None:
        if self.multi_editor is None:
            return
        if hasattr(self.multi_editor, "discard_pending"):
            self.multi_editor.discard_pending()
        else:
            self.multi_editor.pending_path.unlink(missing_ok=True)

    def _handle_create_file_tracked(
        self,
        target_file: str,
        project_dir: str,
        content: str = "",
        line: int = 1,
    ) -> str:
        """Tạo tệp có hiển thị tiến độ từng bước theo thời gian thực và ghi vào Nhật ký AI."""
        if AppControlAgent is None:
            return "⚠️ Chưa cấu hình `tools/app_control_agent.py`."

        resolved_path = self._resolve_target_path(target_file, project_dir)
        existed_before = resolved_path.exists()
        focus_vscode = bool(st.session_state.get("auto_open_vscode", True))

        with st.status(f"📄 Đang tạo tệp `{resolved_path.name}`...", expanded=True) as status:
            st.write(f"1️⃣ **Xác định đường dẫn:** `{resolved_path}`")
            if existed_before:
                st.write("2️⃣ **Kiểm tra trùng tệp:** Tệp đã tồn tại — giữ nguyên nội dung cũ để an toàn.")
            else:
                mode_desc = (
                    f"ghi {len(content.splitlines())} dòng theo yêu cầu"
                    if content
                    else "tạo tệp trống (0 dòng, không tự thêm code)"
                )
                st.write(f"2️⃣ **Ghi tệp lên đĩa:** {mode_desc}.")

            try:
                msg = AppControlAgent.create_file_in_vscode(
                    file_path=target_file,
                    content=content,
                    project_dir=project_dir,
                    overwrite=False,
                    line=line,
                    focus=focus_vscode,
                )
            except Exception as e:
                status.update(label=f"❌ Lỗi tạo tệp `{target_file}`", state="error")
                self._log_activity("Tạo tệp", target_file, f"Lỗi: {e}", status="❌", project_dir=project_dir)
                return f"❌ Lỗi khi tạo tệp trong VS Code: `{e}`"

            if focus_vscode:
                st.write(f"3️⃣ **Hiển thị trên màn hình:** Đã bật VS Code và đặt con trỏ tại dòng `{line}`.")
            status.update(label=f"✅ Hoàn tất tạo & mở `{resolved_path.name}`", state="complete")

        detail_text = (
            "Tệp đã có sẵn — chỉ mở lại trong VS Code"
            if existed_before
            else (
                "Tệp trống (0 dòng) & mở VS Code"
                if not content
                else f"Tạo tệp ({len(content.splitlines())} dòng) & mở VS Code"
            )
        )
        self._log_activity(
            action="Tạo tệp",
            target=resolved_path.name,
            detail=detail_text,
            file_path=str(resolved_path),
            line=line,
            project_dir=project_dir,
        )
        return (
            f"✅ **{msg}**\n"
            f"- **Đường dẫn:** `{resolved_path}`\n"
            f"- **Trạng thái nội dung:** {'Giữ nguyên tệp sẵn có' if existed_before else ('Tệp trống (0 dòng)' if not content else f'{len(content.splitlines())} dòng')}\n"
            f"- **Màn hình VS Code:** {'Đã đưa lên trước & trỏ dòng ' + str(line) if focus_vscode else 'Tắt tự mở'}"
        )

    def _run_autonomous_workflow(
        self,
        project_dir: str,
        goal: str,
        test_command: str = "",
    ) -> dict[str, Any]:
        """Chạy chuỗi Đa tác nhân tự chủ (Test+Cov -> Edit -> Ruff -> Loop) và trả về gói kết quả đầy đủ."""
        if self.autonomous_workflow is None:
            return {
                "report_md": "⚠️ Chưa cấu hình `core/workflow_graph.py` hoặc `tools/multi_file_editor.py`.",
                "comparisons": [],
                "metrics": {},
                "review_report": "",
            }

        proj_path = Path(project_dir).resolve()
        if not proj_path.is_dir():
            return {
                "report_md": f"❌ Không tìm thấy thư mục dự án: `{proj_path}`",
                "comparisons": [],
                "metrics": {},
                "review_report": "",
            }

        cached_brief = self.project_ctx.load_cached_brief(str(proj_path))
        brief_text = str(cached_brief.get("brief") or "") if cached_brief else ""
        max_fixes = int(st.session_state.get("auto_max_fix_attempts", 2))
        max_steps = max(8, max_fixes * 4 + 3)

        initial_state = {
            "goal": goal,
            "project_dir": str(proj_path),
            "project_brief": brief_text,
            "user_goal": str(st.session_state.get("project_goal", "")),
            "preferred_test_cmd": test_command.strip(),
            "read_full_project": bool(st.session_state.get("read_full_project", True)),
            "auto_open_vscode": bool(st.session_state.get("auto_open_vscode", True)),
            "vscode_visual_mode": str(st.session_state.get("vscode_visual_mode", "diff")),
            "enable_ruff_check": bool(st.session_state.get("enable_ruff_check", True)),
            "enable_coverage": bool(st.session_state.get("enable_coverage", True)),
            "min_coverage": float(st.session_state.get("min_coverage", 0)),
            "observations": [],
            "last_error_sig": "",
            "repeated_error_count": 0,
            "last_test_passed": None,
            "last_test_output": "",
            "coverage_percent": None,
            "coverage_report": "",
            "last_ruff_passed": None,
            "last_ruff_output": "",
            "ruff_issue_count": 0,
            "ruff_checked_after_last_edit": False,
            "tx_ids": [],
            "touched_files": [],
            "next_agent": "finish",
            "current_instruction": goal,
            "supervisor_reason": "",
            "step_count": 0,
            "max_steps": max_steps,
            "fix_attempts": 0,
            "max_fix_attempts": max_fixes,
            "auto_rollback_on_fail": bool(st.session_state.get("auto_rollback_on_fail", True)),
            "final_summary": "",
        }

        t0 = time.perf_counter()
        trace_lines: list[str] = []
        final_summary = ""
        last_test_passed: bool | None = None
        coverage_percent: float | None = None
        coverage_report = ""
        last_ruff_passed: bool | None = None
        last_ruff_output = ""
        ruff_issue_count = 0
        fix_attempts = 0
        all_touched_files: list[dict[str, Any]] = []
        rolled_back = False

        with st.status(f"🤖 Đang chạy chuỗi Đa tác nhân tự chủ tại `{proj_path.name}`...", expanded=True) as status:
            if proj_path == Path(__file__).resolve().parent:
                st.warning(
                    "⚠️ Đang chạy chế độ tự chủ trên chính thư mục ứng dụng Streamlit hiện tại — "
                    "khuyến nghị trỏ Sidebar sang thư mục dự án riêng (VD: `D:\\demo_project`) để tránh tự reload."
                )

            try:
                for event in self.autonomous_workflow.stream(initial_state):
                    for node_name, patch in event.items():
                        if node_name == "supervisor":
                            nxt = patch.get("next_agent", "finish")
                            reason = patch.get("supervisor_reason", "")
                            line_md = f"🧠 **Supervisor** → `{nxt}`" + (f" — {reason}" if reason else "")
                            st.write(line_md)
                            trace_lines.append(line_md)

                        elif node_name in {"web_research", "multi_file_edit", "run_tests", "quality_check"}:
                            obs_list = patch.get("observations") or []
                            last_obs = obs_list[-1] if obs_list else {}
                            agent_name = last_obs.get("agent", node_name)
                            summary_snippet = str(last_obs.get("summary", "")).strip().splitlines()
                            first_line_txt = summary_snippet[0][:220] if summary_snippet else "Hoàn tất bước."
                            icon_map = {
                                "web_research": "🔎",
                                "multi_file_edit": "🛠️",
                                "run_tests": "🧪",
                                "quality_check": "✨",
                            }
                            line_md = f"{icon_map.get(node_name, '⚙️')} **{agent_name}**: {first_line_txt}"
                            st.write(line_md)
                            trace_lines.append(line_md)

                            if node_name == "run_tests":
                                last_test_passed = patch.get("last_test_passed")
                                coverage_percent = patch.get("coverage_percent")
                                coverage_report = str(patch.get("coverage_report") or "")
                            elif node_name == "quality_check":
                                last_ruff_passed = patch.get("last_ruff_passed")
                                last_ruff_output = str(patch.get("last_ruff_output") or "")
                                ruff_issue_count = int(patch.get("ruff_issue_count", 0))
                            elif node_name == "multi_file_edit":
                                fix_attempts = int(patch.get("fix_attempts", fix_attempts))
                                touched = patch.get("touched_files") or []
                                if touched:
                                    all_touched_files = list(touched)
                                if "last_test_passed" in patch:
                                    last_test_passed = patch.get("last_test_passed")
                                if "last_ruff_passed" in patch:
                                    last_ruff_passed = patch.get("last_ruff_passed")
                                    if last_ruff_passed is None:
                                        last_ruff_output = ""
                                        ruff_issue_count = 0

                        elif node_name == "finalize":
                            final_summary = str(patch.get("final_summary") or "").strip()
                            if "Tự động hoàn tác" in final_summary:
                                rolled_back = True

                if last_test_passed is True and last_ruff_passed is True:
                    state_label = "✅ Hoàn tất (Pytest PASS · Ruff Clean)"
                elif last_test_passed is True and last_ruff_passed is False:
                    state_label = f"⚠️ Hoàn tất (Pytest PASS · Còn {ruff_issue_count} cảnh báo Ruff)"
                elif last_test_passed is True:
                    state_label = "✅ Chuỗi Đa tác nhân hoàn tất (Test PASS)"
                elif last_test_passed is False:
                    state_label = "⚠️ Chuỗi Đa tác nhân dừng (Test chưa PASS)"
                else:
                    state_label = "✅ Hoàn tất chuỗi Đa tác nhân"

                status.update(label=state_label, state="complete")
            except Exception as exc:
                status.update(label="❌ Lỗi khi chạy chuỗi Đa tác nhân", state="error")
                self._log_activity(
                    "Đa tác nhân tự chủ",
                    proj_path.name,
                    f"Lỗi: {exc}",
                    status="❌",
                    project_dir=str(proj_path),
                )
                return {
                    "report_md": f"❌ Lỗi trong quá trình chạy chuỗi Đa tác nhân tự chủ: `{exc}`",
                    "comparisons": [],
                    "metrics": {},
                    "review_report": "",
                }

        elapsed_sec = round(time.perf_counter() - t0, 2)
        comparisons: list[dict[str, Any]] = []
        if all_touched_files and not rolled_back:
            comparisons = self._build_comparisons_from_committed(
                all_touched_files,
                project_dir=str(proj_path),
            )

        quality_sections: list[str] = []
        if coverage_report:
            cov_title = (
                f"#### 📊 Báo cáo độ phủ kiểm thử (`pytest-cov`: {coverage_percent:.0f}%)"
                if coverage_percent is not None
                else "#### 📊 Báo cáo độ phủ kiểm thử (`pytest-cov`)"
            )
            if coverage_report.lstrip().startswith("⚠️"):
                quality_sections.append(f"{cov_title}\n{coverage_report}")
            else:
                quality_sections.append(f"{cov_title}\n```text\n{coverage_report}\n```")
        if last_ruff_output:
            ruff_title = (
                "#### ✨ Kết quả phân tích tĩnh Ruff (Sạch — 0 lỗi)"
                if last_ruff_passed is True
                else (
                    f"#### ⚠️ Kết quả phân tích tĩnh Ruff ({ruff_issue_count} cảnh báo)"
                    if last_ruff_passed is False
                    else "#### 🔎 Thông báo Ruff"
                )
            )
            if last_ruff_output.lstrip().startswith("⚠️"):
                quality_sections.append(f"{ruff_title}\n{last_ruff_output}")
            else:
                quality_sections.append(f"{ruff_title}\n```text\n{last_ruff_output}\n```")
        review_report = "\n\n".join(quality_sections)

        metrics = {
            "passed": last_test_passed,
            "coverage_percent": coverage_percent,
            "review_passed": last_ruff_passed,
            "ruff_issues": ruff_issue_count,
            "iterations": max(1, fix_attempts),
            "elapsed_sec": elapsed_sec,
        }

        last_touched_path = comparisons[0]["abs_path"] if comparisons else ""
        last_touched_line = comparisons[0].get("first_line", 1) if comparisons else 1
        badge = (
            "✅"
            if (last_test_passed is True and last_ruff_passed is not False)
            else ("⚠️" if (last_test_passed is False or last_ruff_passed is False) else "🤖")
        )
        cov_log = f" | Cov: {coverage_percent:.0f}%" if coverage_percent is not None else ""
        ruff_log = (
            " | Ruff: Clean"
            if last_ruff_passed is True
            else (f" | Ruff: {ruff_issue_count} lỗi" if last_ruff_passed is False else "")
        )
        self._log_activity(
            action="Đa tác nhân tự chủ",
            target=proj_path.name,
            detail=(
                f"{len(trace_lines)} bước | Sửa {len(comparisons)} tệp | "
                f"Test: {'PASS' if last_test_passed is True else ('FAIL' if last_test_passed is False else 'N/A')}"
                f"{cov_log}{ruff_log}"
            ),
            file_path=last_touched_path,
            line=last_touched_line,
            status=badge,
            project_dir=str(proj_path),
        )

        trace_md = "\n".join(f"{i + 1}. {line}" for i, line in enumerate(trace_lines))
        table_md = self._format_comparisons_markdown_table(comparisons)
        changes_section = f"\n\n**Chi tiết tệp & vị trí dòng đã sửa:**\n{table_md}" if table_md else ""
        report_md = (
            f"### {badge} Kết quả Chuỗi Đa Tác Nhân Tự Chủ (`{proj_path}`)\n"
            f"**Lộ trình thực thi:**\n{trace_md}"
            f"{changes_section}\n\n"
            f"**Tổng kết:**\n{final_summary or 'Hoàn tất quy trình.'}"
        )
        return {
            "report_md": report_md,
            "comparisons": comparisons,
            "metrics": metrics,
            "review_report": review_report,
        }

    def _render_and_save_autonomous_result(self, result: dict[str, Any]) -> None:
        """Hiển thị thanh huy hiệu (Pytest + Coverage + Ruff), đối chiếu 2 cột, báo cáo tĩnh và lưu SQLite."""
        st.session_state["last_edit_comparisons"] = None
        st.session_state["last_media"] = []
        self.chat_view.render_assistant_payload(
            content=result["report_md"],
            review_report=result.get("review_report", ""),
            metrics=result.get("metrics", {}),
            edit_comparisons=result.get("comparisons", []),
            msg_index=len(SessionManager.get_messages()),
            is_latest=True,
        )
        SessionManager.add_assistant_message(
            content=result["report_md"],
            review_report=result.get("review_report", ""),
            metrics=result.get("metrics", {}),
            edit_comparisons=result.get("comparisons", []),
        )

    def _render_local_tools_sidebar(self) -> None:
        """Bổ sung cấu hình thư mục dự án, mục tiêu, quét ngữ cảnh, tự chủ & kiểu trỏ VS Code trên Sidebar."""
        with st.sidebar:
            st.divider()
            st.subheader("🛠️ Công cụ máy cục bộ")
            st.session_state["project_dir"] = (
                st.text_input(
                    "Thư mục dự án mặc định",
                    value=st.session_state["project_dir"],
                    help="Dùng cho Đa tác nhân tự chủ, Sửa đa tệp, Quét hiểu dự án và Tạo/Mở tệp trong VS Code.",
                ).strip()
                or DEFAULT_PROJECT_DIR
            )

            st.session_state["project_goal"] = st.text_area(
                "Mục tiêu ứng dụng (tùy chọn)",
                value=st.session_state["project_goal"],
                placeholder="VD: Trợ lý ảo cá nhân quản lý Zalo, tự động viết/sửa code đa tệp và điều khiển Windows...",
                height=80,
                help="Hoặc tạo tệp PROJECT_GOAL.md ngay trong thư mục dự án.",
            )

            st.session_state["read_full_project"] = st.checkbox(
                "Đọc toàn bộ mã nguồn khi sửa/thêm code",
                value=st.session_state["read_full_project"],
            )
            st.session_state["attach_project_brief"] = st.checkbox(
                "Gắn Hồ sơ dự án vào mọi câu hỏi/lệnh",
                value=st.session_state["attach_project_brief"],
            )

            if st.button("🧠 Quét & hiểu toàn bộ dự án", use_container_width=True):
                proj_dir = st.session_state["project_dir"]
                if not Path(proj_dir).is_dir():
                    st.error(f"Không tìm thấy thư mục dự án: `{proj_dir}`")
                else:
                    with st.status(f"🔎 Đang đọc toàn bộ `{proj_dir}`...", expanded=True) as status:
                        try:
                            data = self.project_ctx.get_or_build_project_brief(
                                root_dir=proj_dir,
                                user_goal=st.session_state["project_goal"],
                                llm_role_name="code",
                                force_refresh=True,
                            )
                            s = data["stats"]
                            st.write(
                                f"Đã đọc đầy đủ **{s['files_full']}/{s['files_total']}** tệp "
                                f"(~{s['est_tokens']:,} tokens). "
                                f"Ẩn tệp nhạy cảm: `{', '.join(s['skipped_sensitive']) or 'không có'}`."
                            )
                            if s.get("files_summary_only"):
                                st.write(
                                    f"Tóm tắt ký hiệu cho **{s['files_summary_only']}** tệp còn lại do vượt ngưỡng dung lượng."
                                )
                            status.update(label="✅ Đã cập nhật Hồ sơ hiểu dự án", state="complete")
                            self._log_activity(
                                "Quét dự án",
                                Path(proj_dir).name,
                                f"Đọc {s['files_full']}/{s['files_total']} tệp (~{s['est_tokens']:,} tokens)",
                                project_dir=proj_dir,
                            )
                            SessionManager.add_assistant_message(
                                content=f"### 🧠 Hồ sơ hiểu dự án (`{proj_dir}`)\n\n{data['brief']}"
                            )
                            st.rerun()
                        except Exception as e:
                            status.update(label="❌ Lỗi quét dự án", state="error")
                            self._log_activity(
                                "Quét dự án",
                                Path(proj_dir).name,
                                f"Lỗi: {e}",
                                status="❌",
                                project_dir=proj_dir,
                            )
                            st.error(f"Không quét được dự án: `{e}`")

            if self.autonomous_workflow is not None:
                st.session_state["enable_ruff_check"] = st.checkbox(
                    "Tự động kiểm tra tĩnh (Ruff) sau khi Test PASS",
                    value=st.session_state["enable_ruff_check"],
                )
                st.session_state["enable_coverage"] = st.checkbox(
                    "Đo độ phủ kiểm thử (pytest-cov)",
                    value=st.session_state["enable_coverage"],
                )
                st.session_state["min_coverage"] = int(
                    st.number_input(
                        "Ngưỡng Coverage tối thiểu (%) — 0 = chỉ báo cáo",
                        min_value=0,
                        max_value=100,
                        value=int(st.session_state["min_coverage"]),
                        step=5,
                        disabled=not st.session_state["enable_coverage"],
                    )
                )
                st.session_state["auto_rollback_on_fail"] = st.checkbox(
                    "Tự hoàn tác (Auto-rollback) nếu chuỗi tự sửa vẫn FAIL",
                    value=st.session_state["auto_rollback_on_fail"],
                )
                st.session_state["auto_max_fix_attempts"] = int(
                    st.number_input(
                        "Số vòng tự sửa tối đa (Chuỗi đa tác nhân)",
                        min_value=1,
                        max_value=5,
                        value=int(st.session_state["auto_max_fix_attempts"]),
                        step=1,
                    )
                )

            st.session_state["auto_open_vscode"] = st.checkbox(
                "Tự bật VS Code & trỏ thẳng tới vị trí sửa",
                value=st.session_state["auto_open_vscode"],
            )

            mode_label = st.radio(
                "Kiểu hiển thị trên VS Code sau khi sửa",
                options=[
                    "Diff xanh/đỏ (thấy rõ thêm/bớt)",
                    "Nhảy thẳng con trỏ tới dòng vừa sửa",
                ],
                index=0 if st.session_state["vscode_visual_mode"] == "diff" else 1,
                disabled=not st.session_state["auto_open_vscode"],
            )
            st.session_state["vscode_visual_mode"] = "diff" if mode_label.startswith("Diff") else "jump"

            if st.button("↩️ Hoàn tác sửa đa tệp gần nhất", use_container_width=True):
                reply = self._execute_rollback(None)
                SessionManager.add_assistant_message(content=reply)
                st.rerun()

            st.caption("Lệnh nhanh: `/auto` | `/edit` | `/newfile` | `/rollback` | `/newchat`")

    def _render_project_brief_banner(self) -> None:
        """Hiển thị nhanh Hồ sơ hiểu dự án đang được cache cho thư mục hiện tại."""
        cached = self.project_ctx.load_cached_brief(st.session_state["project_dir"])
        if not cached or not cached.get("brief"):
            return
        s = cached.get("stats", {})
        with st.expander(
            f"🧠 Hồ sơ dự án đang nạp ({s.get('files_full', 0)}/{s.get('files_total', 0)} tệp | "
            f"~{s.get('est_tokens', 0):,} tokens | cập nhật {cached.get('updated_at', '')})",
            expanded=False,
        ):
            if cached.get("user_goal"):
                st.caption(f"🎯 **Mục tiêu:** {cached['user_goal']}")
            if s.get("skipped_sensitive"):
                st.caption(f"🔒 Đã ẩn tệp nhạy cảm: `{', '.join(s['skipped_sensitive'][:10])}`")
            st.markdown(cached["brief"])

    def _render_activity_tracker(self) -> None:
        """Bảng theo dõi trực quan toàn bộ việc AI đã làm trong phiên."""
        logs = st.session_state.get("activity_log") or []
        if not logs:
            return

        with st.expander(f"📋 Theo dõi việc AI đã làm ({len(logs)} thao tác gần nhất)", expanded=False):
            for idx, entry in enumerate(logs[:12]):
                c1, c2 = st.columns([5, 1.3])
                path_part = f" — `{entry['file_path']}`" if entry.get("file_path") else ""
                c1.markdown(
                    f"`{entry['time']}` {entry['status']} **{entry['action']}** · "
                    f"`{entry['target']}`: {entry['detail']}{path_part}"
                )
                fpath = entry.get("file_path", "")
                if fpath and Path(fpath).is_file() and AppControlAgent is not None:
                    if c2.button("🎯 Mở VS Code", key=f"act_open_{idx}", use_container_width=True):
                        try:
                            saved_proj = str(entry.get("project_dir") or "").strip()
                            cur_proj = str(st.session_state.get("project_dir") or "").strip()
                            if saved_proj and Path(saved_proj).is_dir():
                                ws_dir = saved_proj
                            elif (
                                cur_proj
                                and Path(cur_proj).is_dir()
                                and Path(fpath).resolve().is_relative_to(Path(cur_proj).resolve())
                            ):
                                ws_dir = cur_proj
                            else:
                                ws_dir = str(Path(fpath).resolve().parent)

                            AppControlAgent.open_in_vscode(
                                fpath,
                                line=entry.get("line", 1),
                                focus=True,
                                workspace_dir=ws_dir,
                            )
                        except Exception as exc:
                            st.toast(f"Không mở được VS Code: {exc}")

            if st.button("🧹 Xóa nhật ký theo dõi", key="clear_activity_log"):
                st.session_state["activity_log"] = []
                st.rerun()

    def _execute_rollback(self, tx_id: str | None) -> str:
        if self.multi_editor is None:
            return "⚠️ Chưa cấu hình mô-đun `tools/multi_file_editor.py`."
        with st.status("↩️ Đang hoàn tác bản sửa đa tệp...", expanded=True) as status:
            try:
                rb_res = self.multi_editor.rollback(tx_id)
                prefix = "↩️" if rb_res.get("ok") else "⚠️"
                st.write(f"1️⃣ {rb_res['summary']}")
                status.update(
                    label=f"{prefix} Hoàn tác xong",
                    state="complete" if rb_res.get("ok") else "error",
                )
                if rb_res.get("ok"):
                    st.session_state["last_edit_comparisons"] = None
                self._log_activity(
                    "Hoàn tác",
                    str(rb_res.get("tx_id") or tx_id or "gần nhất"),
                    rb_res["summary"],
                    status="↩️" if rb_res.get("ok") else "⚠️",
                )
                return f"{prefix} {rb_res['summary']}"
            except Exception as e:
                status.update(label="❌ Lỗi hoàn tác", state="error")
                self._log_activity("Hoàn tác", str(tx_id or "gần nhất"), f"Lỗi: {e}", status="❌")
                return f"❌ Lỗi khi hoàn tác: `{e}`"

    def _prepare_multi_file_preview(self, project_dir: str, instruction: str) -> str:
        """Chạy dry_run sửa đa tệp, lập bảng vị trí dòng + dữ liệu đối chiếu 2 cột và mở Diff trên VS Code."""
        if self.multi_editor is None:
            return "⚠️ Chưa tìm thấy `tools/multi_file_editor.py`."

        read_full = bool(st.session_state.get("read_full_project", True))
        user_goal = str(st.session_state.get("project_goal", ""))

        with st.status(f"🛠️ Đang lập kế hoạch & tạo bản vá xem trước tại `{project_dir}`...", expanded=True) as status:
            step1_label = (
                "1️⃣ Quét toàn bộ mã nguồn, nạp Hồ sơ dự án & sơ đồ import, sinh bản vá trên RAM (chưa ghi đè ổ cứng)."
                if read_full
                else "1️⃣ Quét Repo Map & Hồ sơ dự án, sinh bản vá trên RAM (chưa ghi đè ổ cứng)."
            )
            st.write(step1_label)
            try:
                res = self.multi_editor.edit_multi_files(
                    project_dir,
                    instruction,
                    dry_run=True,
                    read_full_project=read_full,
                    user_goal=user_goal,
                )
            except Exception as e:
                status.update(label="❌ Lỗi tạo bản vá đa tệp", state="error")
                self._log_activity(
                    "Xem trước sửa đa tệp",
                    project_dir,
                    f"Lỗi: {e}",
                    status="❌",
                    project_dir=project_dir,
                )
                return f"❌ Lỗi khi lập kế hoạch/tạo bản vá đa tệp: `{e}`"

            if not res.get("ok"):
                status.update(label="⚠️ Không tạo được bản vá hợp lệ", state="error")
                return f"❌ {res.get('summary', 'Không tạo được bản vá hợp lệ.')}"

            cs = res.get("context_stats") or {}
            context_note = ""
            if cs:
                if cs.get("has_project_brief"):
                    cache_note = "từ cache" if cs.get("brief_from_cache") else "vừa phân tích mới"
                else:
                    cache_note = "chưa tạo (dùng trực tiếp mã nguồn)"
                hidden_note = (
                    f" | Ẩn nhạy cảm: `{', '.join(cs['skipped_sensitive'][:6])}`"
                    if cs.get("skipped_sensitive")
                    else ""
                )
                context_text = (
                    f"Đã nạp **{cs.get('files_full', 0)}/{cs.get('files_total', 0)}** tệp đầy đủ "
                    f"(~{cs.get('est_tokens', 0):,} tokens) | Hồ sơ dự án: `{cache_note}`{hidden_note}"
                )
                st.write(f"📚 {context_text}")
                context_note = f"\n- **Ngữ cảnh đã đọc:** {context_text}"

            files = res.get("files", [])
            preview_details = res.get("preview_details", [])
            comparisons = self._build_comparisons_from_preview(
                preview_details,
                project_dir=project_dir,
            )
            st.write(f"2️⃣ Đã kiểm tra cú pháp thành công **{len(files)}** tệp và phân tích đối chiếu từng dòng sửa.")

            vscode_preview_note = ""
            if st.session_state.get("auto_open_vscode") and preview_details:
                opened = self._open_preview_in_vscode(preview_details, project_dir=project_dir)
                if opened > 0:
                    st.write(
                        f"3️⃣ Đã bật VS Code (cửa sổ `{Path(project_dir).name}`) mở **Diff xanh/đỏ ({opened} tệp)** "
                        f"và cuộn tới đoạn sửa đầu tiên."
                    )
                    vscode_preview_note = (
                        f"\n- 👁️ **Đã bật VS Code (cửa sổ `{Path(project_dir).name}`) mở Diff xem trước "
                        f"({opened} tệp) và trỏ tới đoạn sửa đầu tiên.**"
                    )

            status.update(label=f"⚠️ Sẵn sàng duyệt sửa {len(files)} tệp (chờ xác nhận)", state="complete")

        diff_preview = str(res.get("diff_preview") or "").strip()
        preview_file = Path(BACKUP_ROOT_DIR) / "last_preview.diff"
        preview_file.parent.mkdir(parents=True, exist_ok=True)
        preview_file.write_text(diff_preview, encoding="utf-8")

        st.session_state["pending_action"] = {
            "type": "multi_file_edit",
            "project_dir": project_dir,
            "files": files,
            "preview_details": preview_details,
            "comparisons": comparisons,
            "plan": res.get("plan", ""),
            "diff_preview": diff_preview,
        }
        self._log_activity(
            "Xem trước đa tệp",
            f"{len(files)} tệp",
            f"Đọc {cs.get('files_full', 0)}/{cs.get('files_total', 0)} tệp | Chờ xác nhận: {', '.join(files[:4])}"
            if cs
            else f"Chờ xác nhận: {', '.join(files[:4])}",
            file_path=preview_details[0]["abs_path"] if preview_details else "",
            line=preview_details[0].get("first_line", 1) if preview_details else 1,
            status="👁️",
            project_dir=project_dir,
        )

        table_md = self._format_comparisons_markdown_table(comparisons)
        return (
            f"### ⚠️ Xem trước sửa đa tệp ({len(files)} tệp)\n"
            f"- **Thư mục:** `{project_dir}`"
            f"{context_note}\n"
            f"- **Kế hoạch:** {res.get('plan', '')}"
            f"{vscode_preview_note}\n\n"
            f"{table_md}\n\n"
            f"👉 Xem chi tiết **đối chiếu 2 cột (Trước / Sau)** ở khung xác nhận bên dưới rồi bấm "
            f"**✅ Xác nhận / Áp dụng** (hoặc nhắn `OK` / `HUY`)."
        )

    def _execute_pending_action(self, task: dict[str, Any]) -> str:
        """Thực thi tác vụ đã được người dùng xác nhận, chuyển bảng đối chiếu 2 cột qua buffer để lưu SQLite."""
        try:
            t_type = task["type"]

            if t_type == "multi_file_edit":
                if self.multi_editor is None:
                    return "⚠️ Chưa cấu hình `tools/multi_file_editor.py`."
                apply_res = self.multi_editor.apply_pending()
                prefix = "✅" if apply_res.get("ok") else "⚠️"
                reply = f"{prefix} {apply_res['summary']}"

                if apply_res.get("ok"):
                    proj_root_str = str(
                        Path(
                            task.get("project_dir")
                            or st.session_state.get("project_dir")
                            or DEFAULT_PROJECT_DIR
                        ).resolve()
                    )
                    details = apply_res.get("file_details") or []
                    comparisons = task.get("comparisons") or self._build_comparisons_from_committed(
                        details,
                        project_dir=proj_root_str,
                    )
                    if comparisons:
                        st.session_state["last_edit_comparisons"] = {
                            "title": f"Đối chiếu 2 cột sau khi áp dụng ({len(comparisons)} tệp · tx: {apply_res.get('tx_id', '')})",
                            "items": comparisons,
                        }
                        table_md = self._format_comparisons_markdown_table(comparisons)
                        if table_md:
                            reply += f"\n\n**Chi tiết tệp & vị trí dòng đã áp dụng:**\n{table_md}"

                    for item in details:
                        self._log_activity(
                            action="Tạo tệp (đa tệp)" if item.get("is_new") else "Sửa tệp",
                            target=item.get("rel", Path(item["abs_path"]).name),
                            detail=f"Đã ghi (tx: {apply_res.get('tx_id', '')}, dòng {item.get('first_line', 1)})",
                            file_path=item["abs_path"],
                            line=item.get("first_line", 1),
                            project_dir=proj_root_str,
                        )

                    if st.session_state.get("auto_open_vscode") and AppControlAgent:
                        show_diff = st.session_state.get("vscode_visual_mode") == "diff"
                        opened = 0
                        if details:
                            for item in details[:5]:
                                try:
                                    AppControlAgent.reveal_edit_in_vscode(
                                        file_path=item["abs_path"],
                                        line=item.get("first_line", 1),
                                        backup_path=item.get("backup_path"),
                                        show_diff=show_diff and (not item.get("is_new")),
                                        focus=True,
                                        workspace_dir=proj_root_str,
                                    )
                                    opened += 1
                                except Exception:
                                    pass
                        else:
                            raw_files = apply_res.get("files") or task.get("files", [])
                            proj_root = Path(proj_root_str)
                            for fitem in raw_files[:5]:
                                fpath = Path(fitem)
                                if not fpath.is_absolute():
                                    fpath = (proj_root / fpath).resolve()
                                if fpath.is_file():
                                    try:
                                        AppControlAgent.open_in_vscode(
                                            str(fpath),
                                            focus=True,
                                            workspace_dir=proj_root_str,
                                        )
                                        opened += 1
                                    except Exception:
                                        pass

                        if opened > 0:
                            mode_text = "chế độ Diff xanh/đỏ" if show_diff else "đúng dòng vừa sửa"
                            reply += (
                                f"\n- 🎯 Đã trỏ màn hình VS Code (cửa sổ `{Path(proj_root_str).name}`) "
                                f"tới **{opened}** tệp ({mode_text})."
                            )
                return reply

            if t_type == "pc_shell":
                if PCControlAgent is None:
                    return "⚠️ Chưa cấu hình `tools/pc_control_agent.py`."
                output = PCControlAgent.run_powershell(task["command"])
                self._log_activity("Chạy PowerShell", task.get("desc", "Lệnh Windows"), task["command"][:80])
                return f"✅ Kết quả thực thi PowerShell:\n```\n{output}\n```"

            if t_type == "pc_power":
                if PCControlAgent is None:
                    return "⚠️ Chưa cấu hình `tools/pc_control_agent.py`."
                mode_label = "Sleep" if task["mode"] == "sleep" else "tắt máy sau 60 giây"
                PCControlAgent.power_action(task["mode"])
                self._log_activity("Nguồn máy tính", task["mode"], f"Kích hoạt {mode_label}", status="⚡")
                return f"⚡ Đã kích hoạt chế độ **{mode_label}**."

            return "⚠️ Loại tác vụ chờ xác nhận không hợp lệ."
        except Exception as e:
            self._log_activity("Thực thi tác vụ", task.get("type", ""), f"Lỗi: {e}", status="❌")
            return f"❌ Thực thi thất bại: `{e}`"

    def _render_pending_confirmation_box(self) -> None:
        """Hiển thị hộp xác nhận kèm bảng đối chiếu 2 cột (Trước / Sau) khi có tác vụ đang chờ."""
        pending = st.session_state.get("pending_action")
        if not pending:
            return

        with st.container(border=True):
            t_type = pending["type"]
            if t_type == "multi_file_edit":
                st.warning(
                    f"⚠️ **Đang chờ xác nhận SỬA ĐA TỆP** ({len(pending.get('files', []))} tệp) "
                    f"tại `{pending.get('project_dir')}`"
                )
                comparisons = pending.get("comparisons") or []
                if comparisons:
                    st.markdown("#### 🔍 Đối chiếu chi tiết các mục sửa (2 cột: Trước / Sau)")
                    self.chat_view.render_side_by_side_comparisons(
                        comparisons=comparisons,
                        key_prefix="pending_cmp",
                        expand_first=True,
                    )
                elif pending.get("diff_preview"):
                    with st.expander("Xem chi tiết Diff trước khi áp dụng", expanded=True):
                        st.code(pending["diff_preview"], language="diff")
            elif t_type == "pc_shell":
                st.warning(f"⚠️ **Đang chờ xác nhận chạy lệnh PowerShell:** {pending.get('desc', '')}")
                st.code(pending.get("command", ""), language="powershell")
            elif t_type == "pc_power":
                label = "đưa laptop vào Sleep" if pending["mode"] == "sleep" else "tắt nguồn laptop (60s)"
                st.warning(f"⚠️ **Xác nhận {label}?**")

            has_vscode_preview = (
                t_type == "multi_file_edit"
                and bool(pending.get("preview_details"))
                and AppControlAgent is not None
            )

            if has_vscode_preview:
                col1, col2, col3 = st.columns([2, 2, 1.5])
                if col1.button("👁️ Mở lại Diff trên VS Code", use_container_width=True):
                    self._open_preview_in_vscode(
                        pending["preview_details"],
                        project_dir=pending.get("project_dir"),
                    )
                confirm_col, cancel_col = col2, col3
            else:
                confirm_col, cancel_col = st.columns(2)

            if confirm_col.button("✅ Xác nhận / Áp dụng", type="primary", use_container_width=True):
                task = st.session_state["pending_action"]
                st.session_state["pending_action"] = None
                with st.spinner("⚙️ Đang thực thi..."):
                    reply = self._execute_pending_action(task)
                saved_cmps: list[dict[str, Any]] = []
                if task.get("type") == "multi_file_edit":
                    saved_cmps = (st.session_state.get("last_edit_comparisons") or {}).get("items") or []
                    st.session_state["last_edit_comparisons"] = None
                SessionManager.add_assistant_message(content=reply, edit_comparisons=saved_cmps)
                st.rerun()

            if cancel_col.button("🚫 Hủy bỏ", use_container_width=True):
                if t_type == "multi_file_edit":
                    self._discard_pending_multi_edit()
                st.session_state["pending_action"] = None
                self._log_activity("Hủy thao tác", t_type, "Người dùng đã bấm Hủy bỏ", status="🚫")
                SessionManager.add_assistant_message(content="🚫 Đã hủy thao tác chờ xác nhận.")
                st.rerun()

    def _render_last_media(self) -> None:
        """Hiển thị ảnh chụp màn hình hoặc ảnh Web Research vừa tạo ở lượt gần nhất."""
        media_items = st.session_state.get("last_media") or []
        valid_items = [m for m in media_items if m.get("path") and Path(m["path"]).is_file()]
        if not valid_items:
            return

        with st.expander(f"🖼️ Hình ảnh kết quả gần nhất ({len(valid_items)})", expanded=True):
            for item in valid_items:
                st.image(item["path"], caption=item.get("caption", ""), use_container_width=True)

    def _reply_and_save(
        self,
        text: str,
        media: list[dict[str, str]] | None = None,
        edit_comparisons: list[dict[str, Any]] | None = None,
    ) -> None:
        st.markdown(text)
        if edit_comparisons:
            self.chat_view.render_side_by_side_comparisons(
                comparisons=edit_comparisons,
                key_prefix=f"live_cmp_{len(SessionManager.get_messages())}",
                expand_first=True,
            )
        if media:
            for item in media:
                if item.get("path") and Path(item["path"]).is_file():
                    st.image(item["path"], caption=item.get("caption", ""), use_container_width=True)
            st.session_state["last_media"] = media
        else:
            st.session_state["last_media"] = []
        SessionManager.add_assistant_message(
            content=text,
            edit_comparisons=edit_comparisons,
        )

    def run(self) -> None:
        config = self.sidebar.render()
        self._render_local_tools_sidebar()

        ThemeManager.render_header()
        st.caption(
            f"🧠 Điều phối: **{config.main_model_label}**  |  "
            f"💻 Code Agent: **{config.code_model_label}**  |  "
            f"📂 Dự án: `{st.session_state['project_dir']}`"
        )
        self._render_project_brief_banner()
        self._render_activity_tracker()

        messages = SessionManager.get_messages()
        self.chat_view.render_history(messages)
        self._render_last_media()
        self._render_pending_confirmation_box()

        user_prompt = st.chat_input(
            "Trò chuyện, tự sửa & chạy test (/auto), sửa đa tệp, mở Word/VS Code, tra cứu web..."
        )
        if not user_prompt:
            return

        if user_prompt.strip().lower() in {"/newchat", "/clear", "/reset"}:
            pending = st.session_state.get("pending_action")
            if pending and pending.get("type") == "multi_file_edit":
                self._discard_pending_multi_edit()
            SessionManager.start_new_session()
            st.rerun()
            return

        display_user_msg = user_prompt
        if config.pasted_code:
            display_user_msg = f"{user_prompt}\n\n```python\n{config.pasted_code}\n```"

        SessionManager.add_user_message(display_user_msg)
        with st.chat_message("user"):
            st.markdown(display_user_msg)

        normalized = user_prompt.strip().lower()
        default_dir = st.session_state["project_dir"]

        with st.chat_message("assistant"):
            # 0. Xử lý xác nhận qua tin nhắn chữ nếu đang có pending_action
            if st.session_state.get("pending_action") is not None:
                if normalized in {"ok", "có", "co", "xác nhận", "đồng ý", "áp dụng", "ap dung"}:
                    task = st.session_state["pending_action"]
                    st.session_state["pending_action"] = None
                    with st.spinner("⚙️ Đang thực thi..."):
                        reply = self._execute_pending_action(task)
                    saved_cmps: list[dict[str, Any]] = []
                    if task.get("type") == "multi_file_edit":
                        saved_cmps = (st.session_state.get("last_edit_comparisons") or {}).get("items") or []
                        st.session_state["last_edit_comparisons"] = None
                    self._reply_and_save(reply, edit_comparisons=saved_cmps)
                    st.rerun()
                    return
                if normalized in {"huy", "hủy", "không", "khong", "cancel"}:
                    if st.session_state["pending_action"]["type"] == "multi_file_edit":
                        self._discard_pending_multi_edit()
                    st.session_state["pending_action"] = None
                    self._log_activity("Hủy thao tác", "pending_action", "Người dùng nhắn hủy", status="🚫")
                    self._reply_and_save("🚫 Đã hủy thao tác.")
                    st.rerun()
                    return

            # 1. Lệnh trực tiếp & yêu cầu tạo tệp trống tự nhiên
            direct_auto = self._parse_auto_workflow_command(user_prompt, default_dir)
            if direct_auto is not None:
                proj_dir, goal_text = direct_auto
                auto_res = self._run_autonomous_workflow(proj_dir, goal_text)
                self._render_and_save_autonomous_result(auto_res)
                return

            direct_edit = self._parse_multi_edit_command(user_prompt, default_dir)
            if direct_edit is not None:
                proj_dir, instruction = direct_edit
                reply = self._prepare_multi_file_preview(proj_dir, instruction)
                self._reply_and_save(reply)
                if st.session_state.get("pending_action"):
                    st.rerun()
                return

            new_file_cmd = self._parse_new_file_command(user_prompt, default_dir)
            if new_file_cmd is None and not config.pasted_code:
                new_file_cmd = self._parse_natural_create_file(user_prompt, default_dir)
            if new_file_cmd is not None:
                proj_dir, target_file = new_file_cmd
                reply = self._handle_create_file_tracked(
                    target_file=target_file,
                    project_dir=proj_dir,
                    content="",
                    line=1,
                )
                self._reply_and_save(reply)
                return

            is_rollback, rollback_tx = self._parse_rollback_command(user_prompt)
            if is_rollback:
                self._reply_and_save(self._execute_rollback(rollback_tx))
                return

            # 2. Nạp Hồ sơ dự án & mục tiêu (nếu đang bật) trước khi gọi MainOrchestrator
            msg_for_ai = user_prompt
            cached_brief = None
            user_goal_text = str(st.session_state.get("project_goal", "")).strip()
            attach_brief = bool(st.session_state.get("attach_project_brief", True))
            if attach_brief:
                cached_brief = self.project_ctx.load_cached_brief(default_dir)
                ctx_parts: list[str] = []
                if user_goal_text:
                    ctx_parts.append(f"Mục tiêu ứng dụng: {user_goal_text[:800]}")
                if cached_brief and cached_brief.get("brief"):
                    ctx_parts.append(cached_brief["brief"][:2500])
                if ctx_parts:
                    msg_for_ai = (
                        f"[NGỮ CẢNH DỰ ÁN HIỆN TẠI — {default_dir}]\n"
                        + "\n\n".join(ctx_parts)
                        + "\n[HẾT NGỮ CẢNH]\n\n"
                        f"Yêu cầu của người dùng:\n{user_prompt}"
                    )

            try:
                with st.spinner("🧠 Mô hình chính đang tiếp nhận và phân tích yêu cầu..."):
                    decision = MainOrchestrator.process_message(
                        user_message=msg_for_ai,
                        attached_code=config.pasted_code,
                        chat_history=messages,
                        forced_mode=config.routing_mode,
                    )
            except Exception as e:
                err_msg = f"❌ Lỗi kết nối tới Mô hình chính: `{e}`"
                st.error(err_msg)
                SessionManager.add_assistant_message(content=err_msg)
                return

            # --- NHÁNH A: TRÒ CHUYỆN THÔNG THƯỜNG ---
            if decision.action == "chat":
                self._reply_and_save(decision.chat_reply)
                return

            # --- NHÁNH B1: CHUỖI ĐA TÁC NHÂN TỰ CHỦ LIÊN HOÀN ---
            if decision.action == "autonomous_workflow":
                proj_dir = str(getattr(decision, "project_dir", "") or "").strip() or default_dir
                goal_text = (
                    str(getattr(decision, "workflow_goal", "") or "").strip()
                    or str(getattr(decision, "refined_requirement", "") or "").strip()
                    or user_prompt
                )
                test_cmd = str(getattr(decision, "test_command", "") or "").strip()
                auto_res = self._run_autonomous_workflow(proj_dir, goal_text, test_command=test_cmd)
                self._render_and_save_autonomous_result(auto_res)
                return

            # --- NHÁNH B2: SỬA ĐA TỆP & HOÀN TÁC ---
            if decision.action == "multi_file_edit":
                proj_dir = str(getattr(decision, "project_dir", "") or "").strip() or default_dir
                instruction = (
                    str(getattr(decision, "edit_instruction", "") or "").strip()
                    or str(getattr(decision, "refined_requirement", "") or "").strip()
                    or user_prompt
                )
                reply = self._prepare_multi_file_preview(proj_dir, instruction)
                self._reply_and_save(reply)
                if st.session_state.get("pending_action"):
                    st.rerun()
                return

            if decision.action == "multi_file_rollback":
                tx_id = str(getattr(decision, "tx_id", "") or "").strip() or None
                self._reply_and_save(self._execute_rollback(tx_id))
                return

            # --- NHÁNH C: ĐIỀU KHIỂN ỨNG DỤNG (WORD, EXCEL, VS CODE, VISUAL STUDIO, UI) ---
            if decision.action == "app_control":
                if AppControlAgent is None:
                    self._reply_and_save("⚠️ Chưa cấu hình `tools/app_control_agent.py`.")
                    return

                mode = decision.app_mode
                if mode == "vscode_create":
                    proj_dir = getattr(decision, "project_dir", "") or default_dir
                    reply = self._handle_create_file_tracked(
                        target_file=decision.app_target,
                        project_dir=proj_dir,
                        content=getattr(decision, "app_content", ""),
                        line=decision.app_line or 1,
                    )
                    self._reply_and_save(reply)
                    return

                with st.status(f"🖥️ Đang điều khiển ứng dụng (`{mode}`)...", expanded=True) as status:
                    try:
                        proj_dir = getattr(decision, "project_dir", "") or default_dir
                        if mode == "workflow":
                            st.write(
                                f"1️⃣ Mở/focus ứng dụng **{decision.app_name}** và chạy {len(decision.app_steps or [])} bước."
                            )
                            msg = AppControlAgent.run_app_workflow(
                                decision.app_name,
                                decision.app_window,
                                decision.app_steps or [],
                            )
                        elif mode == "vscode_open":
                            st.write(f"1️⃣ Mở `{decision.app_target}` trong VS Code (dòng `{decision.app_line or 1}`).")
                            msg = AppControlAgent.open_in_vscode(
                                target_path=decision.app_target,
                                line=decision.app_line,
                                base_dir=proj_dir,
                                focus=True,
                                workspace_dir=proj_dir,
                            )
                        elif mode == "vscode_cmd":
                            st.write(f"1️⃣ Thực thi lệnh Command Palette: `{decision.app_target}`.")
                            msg = AppControlAgent.run_vscode_command(
                                decision.app_target,
                                workspace_dir=proj_dir,
                            )
                        elif mode == "ui_click":
                            st.write(f"1️⃣ Bấm nút `{decision.app_target}` trong cửa sổ `{decision.app_window}`.")
                            msg = AppControlAgent.click_ui_button(decision.app_window, decision.app_target)
                        elif mode == "ui_hotkey":
                            st.write(f"1️⃣ Gửi phím tắt `{decision.app_target}` tới `{decision.app_window}`.")
                            msg = AppControlAgent.send_hotkey_to_window(decision.app_window, decision.app_target)
                        elif mode == "ui_type":
                            st.write(f"1️⃣ Nhập văn bản vào cửa sổ `{decision.app_window}`.")
                            msg = AppControlAgent.type_text_in_window(
                                decision.app_window,
                                decision.app_target,
                                decision.app_press_enter,
                            )
                        else:
                            msg = "Chế độ điều khiển ứng dụng không hợp lệ."

                        media: list[dict[str, str]] = []
                        if PCControlAgent is not None:
                            st.write("2️⃣ Chụp ảnh màn hình xác nhận kết quả thao tác.")
                            time.sleep(0.8)
                            shot_path = PCControlAgent.take_screenshot()
                            media.append({"path": shot_path, "caption": f"Ảnh màn hình sau thao tác: {msg}"})

                        status.update(label="✅ Hoàn tất điều khiển ứng dụng", state="complete")
                        self._log_activity(
                            action=f"Ứng dụng ({mode})",
                            target=decision.app_name or decision.app_target or decision.app_window,
                            detail=msg,
                            file_path=str(
                                self._resolve_target_path(decision.app_target, proj_dir)
                            )
                            if mode == "vscode_open" and decision.app_target
                            else "",
                            line=decision.app_line or 1,
                            project_dir=proj_dir if mode in {"vscode_open", "vscode_cmd"} else "",
                        )
                        self._reply_and_save(f"✅ {msg}", media=media)
                    except Exception as e:
                        status.update(label="❌ Lỗi điều khiển ứng dụng", state="error")
                        self._log_activity(
                            f"Ứng dụng ({mode})",
                            decision.app_target or decision.app_name,
                            f"Lỗi: {e}",
                            status="❌",
                        )
                        self._reply_and_save(f"❌ Lỗi điều khiển ứng dụng: `{e}`")
                return

            # --- NHÁNH D: NGHIÊN CỨU WEB & TÌM ẢNH ---
            if decision.action == "web_research":
                if WebResearchAgent is None:
                    self._reply_and_save("⚠️ Chưa cấu hình `tools/web_research_agent.py`.")
                    return
                label = "hình ảnh" if decision.research_type == "images" else "thông tin & nguồn tham khảo"
                with st.status(f"🔎 Đang tìm kiếm {label} cho \"{decision.research_query}\"...", expanded=True) as status:
                    try:
                        st.write(f"1️⃣ Truy vấn tìm kiếm `{decision.research_type}` trên trình duyệt.")
                        report, screenshots = _run_async(
                            WebResearchAgent.research(
                                query=decision.research_query,
                                search_type=decision.research_type,
                                max_sources=3,
                                max_screenshots=2,
                            )
                        )
                        media = [
                            {"path": s["path"], "caption": f"{s.get('title', '')} — {s.get('url', '')}"}
                            for s in screenshots
                            if s.get("path")
                        ]
                        st.write(f"2️⃣ Thu thập xong báo cáo và **{len(media)}** ảnh chụp minh họa.")
                        status.update(label="✅ Hoàn tất tra cứu web", state="complete")
                        self._log_activity(
                            "Tra cứu web",
                            decision.research_query,
                            f"Thu thập {len(media)} ảnh & báo cáo",
                        )
                        self._reply_and_save(report, media=media)
                    except Exception as e:
                        status.update(label="❌ Lỗi tra cứu web", state="error")
                        self._log_activity("Tra cứu web", decision.research_query, f"Lỗi: {e}", status="❌")
                        self._reply_and_save(f"❌ Lỗi khi tìm kiếm web: `{e}`")
                return

            # --- NHÁNH E: ĐIỀU KHIỂN LAPTOP WINDOWS ---
            if decision.action in {"pc_screenshot", "pc_system", "pc_open", "pc_find_file", "pc_power", "pc_shell"}:
                if PCControlAgent is None:
                    self._reply_and_save("⚠️ Chưa cấu hình `tools/pc_control_agent.py`.")
                    return
                try:
                    if decision.action == "pc_screenshot":
                        img_path = PCControlAgent.take_screenshot()
                        self._log_activity("Chụp màn hình", Path(img_path).name, img_path)
                        self._reply_and_save(
                            "📸 Đã chụp ảnh màn hình laptop hiện tại.",
                            media=[{"path": img_path, "caption": img_path}],
                        )
                    elif decision.action == "pc_system":
                        status_txt = PCControlAgent.get_system_status()
                        self._log_activity("Kiểm tra máy tính", "System Status", "Đã đọc CPU/RAM/Ổ đĩa")
                        self._reply_and_save(f"💻 **Trạng thái laptop:**\n```\n{status_txt}\n```")
                    elif decision.action == "pc_open":
                        msg = PCControlAgent.open_target(decision.pc_target)
                        self._log_activity("Mở mục tiêu", decision.pc_target, msg)
                        self._reply_and_save(f"✅ {msg}")
                    elif decision.action == "pc_find_file":
                        files = PCControlAgent.search_files(decision.pc_keyword)
                        self._log_activity("Tìm tệp", decision.pc_keyword, f"Tìm thấy {len(files)} kết quả")
                        if not files:
                            self._reply_and_save(f"Không tìm thấy tệp nào khớp với `{decision.pc_keyword}`.")
                        else:
                            listing = "\n".join(f"{i + 1}. `{p}`" for i, p in enumerate(files))
                            self._reply_and_save(f"📂 Tìm thấy **{len(files)}** tệp:\n{listing}")
                    elif decision.action == "pc_power":
                        mode = decision.pc_power_mode
                        if mode in {"lock", "cancel_shutdown"}:
                            msg = PCControlAgent.power_action(mode)
                            self._log_activity("Nguồn máy tính", mode, msg, status="🔒")
                            self._reply_and_save(f"🔒 {msg}")
                        else:
                            st.session_state["pending_action"] = {"type": "pc_power", "mode": mode}
                            label = "đưa laptop vào Sleep" if mode == "sleep" else "tắt nguồn laptop (sau 60s)"
                            self._reply_and_save(f"⚠️ Xác nhận **{label}**? Bấm nút bên dưới hoặc nhắn `OK` / `HUY`.")
                            st.rerun()
                    elif decision.action == "pc_shell":
                        st.session_state["pending_action"] = {
                            "type": "pc_shell",
                            "command": decision.pc_ps_command,
                            "desc": decision.pc_description,
                        }
                        self._reply_and_save(
                            f"⚠️ **Xác nhận chạy lệnh Windows:**\n"
                            f"- Tác vụ: {decision.pc_description}\n"
                            f"```powershell\n{decision.pc_ps_command}\n```\n"
                            f"👉 Bấm **✅ Xác nhận / Áp dụng** bên dưới hoặc nhắn `OK` / `HUY`."
                        )
                        st.rerun()
                except Exception as e:
                    self._log_activity("Điều khiển PC", decision.action, f"Lỗi: {e}", status="❌")
                    self._reply_and_save(f"❌ Lỗi điều khiển Windows: `{e}`")
                return

            # --- NHÁNH F: ZALO / MẠNG XÃ HỘI (TẠM TẮT KHI CHẠY TRÊN WEB UI) ---
            if decision.action in {"zalo_read", "zalo_send", "social_send"}:
                self._reply_and_save(
                    "ℹ️ Chế độ gửi/đọc tin nhắn Zalo & Mạng xã hội đang tạm tắt khi chạy trực tiếp trên giao diện Web cục bộ."
                )
                return

            # --- NHÁNH G: LẬP TRÌNH PYTHON ĐƠN TỆP (CỤM AGENT STREAMING) ---
            st.info(f"🔀 {decision.handoff_note}")

            extracted_code, clean_text = self._extract_code_and_text(user_prompt)
            source_code = config.pasted_code or extracted_code
            requirement_for_agents = decision.refined_requirement or clean_text

            if attach_brief:
                context_notes: list[str] = []
                if user_goal_text:
                    context_notes.append(f"Mục tiêu ứng dụng:\n{user_goal_text[:800]}")
                if cached_brief and cached_brief.get("brief"):
                    context_notes.append(f"Hồ sơ dự án hiện tại:\n{cached_brief['brief'][:1500]}")
                if context_notes:
                    requirement_for_agents = (
                        f"{requirement_for_agents}\n\n"
                        f"[Bối cảnh ứng dụng đang phát triển]\n" + "\n\n".join(context_notes)
                    )

            if decision.task_type == "fix_bug" and not source_code:
                source_code = user_prompt

            final_state, metrics = self.stream_handler.execute(
                task_type=decision.task_type,
                requirement=requirement_for_agents,
                source_code=source_code,
                max_retries=config.max_retries,
            )

            final_reply = final_state.get("final_response")
            if not final_reply:
                fallback_code = final_state.get("code", "")
                reason = (
                    metrics.get("runtime_error")
                    or final_state.get("stop_reason")
                    or "Không nhận được phản hồi tổng hợp."
                )
                final_reply = (
                    f"### Mã nguồn đã sửa\n```python\n{fallback_code}\n```\n\n"
                    f"### Giải thích những phần đã sửa\n- Hệ thống dừng ở **Lần {final_state.get('iteration', 0)}** do: `{reason}`."
                )

            final_code = final_state.get("code", "")
            tests_code = final_state.get("tests", "")
            attempt_logs = final_state.get("attempt_logs", [])
            review_report = final_state.get("review_report", "")

            # Tự lưu file, lập bảng đối chiếu 2 cột & bật VS Code trỏ thẳng vào vị trí sửa
            vscode_note = ""
            single_table_md = ""
            single_cmps: list[dict[str, Any]] = []
            if final_code.strip():
                fname = decision.code_filename or "generated_script.py"
                saved_file = (CODE_OUTPUT_DIR / fname).resolve()
                clean_final = final_code.strip() + "\n"

                if decision.task_type == "fix_bug" and source_code.strip():
                    single_comparison = self._build_file_comparison(
                        rel=fname,
                        abs_path=str(saved_file),
                        before_text=source_code.strip() + "\n",
                        after_text=clean_final,
                        is_new=False,
                        is_delete=False,
                        project_dir=DEFAULT_PROJECT_DIR,
                    )
                    single_cmps = [single_comparison]
                    single_table_md = "\n\n**Vị trí đã chỉnh sửa:**\n" + self._format_comparisons_markdown_table(
                        single_cmps
                    )

                if st.session_state.get("auto_open_vscode") and AppControlAgent:
                    try:
                        CODE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
                        saved_file.write_text(clean_final, encoding="utf-8")

                        if decision.task_type == "fix_bug" and source_code.strip():
                            before_dir = Path(BACKUP_ROOT_DIR) / "single_fix_before"
                            before_dir.mkdir(parents=True, exist_ok=True)
                            before_file = before_dir / fname
                            before_file.write_text(source_code.strip() + "\n", encoding="utf-8")

                            first_line = self._find_first_changed_line(source_code, clean_final)
                            show_diff = st.session_state.get("vscode_visual_mode") == "diff"
                            AppControlAgent.reveal_edit_in_vscode(
                                file_path=str(saved_file),
                                line=first_line,
                                backup_path=str(before_file),
                                show_diff=show_diff,
                                focus=True,
                                workspace_dir=DEFAULT_PROJECT_DIR,
                            )
                            mode_text = "Diff xanh/đỏ" if show_diff else f"dòng {first_line}"
                            vscode_note = f"\n\n🎯 *Đã lưu và trỏ màn hình VS Code ({mode_text}):* `{saved_file}`"
                            self._log_activity(
                                "Sửa lỗi Python",
                                fname,
                                f"Lưu & mở VS Code ({mode_text})",
                                str(saved_file),
                                first_line,
                                project_dir=DEFAULT_PROJECT_DIR,
                            )
                        else:
                            AppControlAgent.open_in_vscode(
                                str(saved_file),
                                line=1,
                                focus=True,
                                workspace_dir=DEFAULT_PROJECT_DIR,
                            )
                            vscode_note = f"\n\n📂 *Đã lưu và mở trong VS Code:* `{saved_file}`"
                            self._log_activity(
                                "Sinh code Python",
                                fname,
                                f"Ghi {len(clean_final.splitlines())} dòng & mở VS Code",
                                str(saved_file),
                                1,
                                project_dir=DEFAULT_PROJECT_DIR,
                            )
                    except Exception:
                        pass

            full_assistant_content = f"> 🔀 *{decision.handoff_note}*\n\n{final_reply}{single_table_md}{vscode_note}"

            st.session_state["last_edit_comparisons"] = None
            st.session_state["last_media"] = []
            self.chat_view.render_assistant_payload(
                content=full_assistant_content,
                original_code=source_code if decision.task_type == "fix_bug" else "",
                final_code=final_code,
                tests_code=tests_code,
                attempt_logs=attempt_logs,
                review_report=review_report,
                metrics=metrics,
                edit_comparisons=single_cmps,
                msg_index=len(SessionManager.get_messages()),
                is_latest=True,
            )

            SessionManager.add_assistant_message(
                content=full_assistant_content,
                original_code=source_code if decision.task_type == "fix_bug" else "",
                final_code=final_code,
                tests_code=tests_code,
                attempt_logs=attempt_logs,
                review_report=review_report,
                metrics=metrics,
                edit_comparisons=single_cmps,
            )


if __name__ == "__main__":
    app = MultiAgentApp()
    app.run()