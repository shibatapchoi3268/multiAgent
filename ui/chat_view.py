import html
from pathlib import Path
from typing import Any, Dict, List
import streamlit as st
from ui.diff_viewer import CodeDiffComponent

try:
    from tools.app_control_agent import AppControlAgent
except ImportError:
    AppControlAgent = None  # type: ignore


class ChatViewComponent:
    """Quản lý hiển thị lịch sử hội thoại, đối chiếu 2 cột, thông số hiệu năng và chi tiết các lần sửa."""

    @staticmethod
    def render_metrics_bar(metrics: Dict[str, Any]) -> None:
        if not metrics:
            return
        badges: List[str] = []

        if metrics.get("passed") is True:
            badges.append("✅ Đạt Pytest")
        elif metrics.get("passed") is False:
            badges.append("⚠️ Chưa đạt hết test")

        cov = metrics.get("coverage_percent")
        if cov is not None:
            badges.append(f"📊 Coverage {float(cov):.0f}%")

        if metrics.get("review_passed") is True:
            badges.append("✨ Ruff Clean")
        elif metrics.get("review_passed") is False:
            issue_cnt = metrics.get("ruff_issues")
            badges.append(f"⚠️ Ruff: {issue_cnt} lỗi" if issue_cnt else "🔎 Đã kiểm tra Ruff")

        if metrics.get("iterations") is not None:
            badges.append(f"🔄 {metrics.get('iterations', 0)} lần chạy")
        if metrics.get("elapsed_sec") is not None:
            badges.append(f"⏱️ {metrics.get('elapsed_sec', 0)}s")

        if badges:
            st.markdown(
                "".join(f"<span class='metric-badge'>{b}</span>" for b in badges),
                unsafe_allow_html=True,
            )

    @staticmethod
    def render_attempt_tabs(attempt_logs: List[Dict[str, Any]]) -> None:
        if not attempt_logs:
            return

        tab_labels = [
            f"Lần {log['attempt']} ({'✅ Đạt' if log['passed'] else '❌ Lỗi'})"
            for log in attempt_logs
        ]
        tabs = st.tabs(tab_labels)

        for tab, log in zip(tabs, attempt_logs):
            with tab:
                st.markdown(f"**🧠 {log['thought_label']}:**")
                st.write(log["thought"] or "Không có ghi chú phân tích.")

                st.markdown(f"**💻 Mã nguồn (Lần {log['attempt']}):**")
                st.code(log["code"], language="python")

                st.markdown(f"**🧪 Kết quả test Sandbox (Lần {log['attempt']}):**")
                st.code(log["test_output"] or "(Không có log đầu ra)", language="text")

    @staticmethod
    def _render_code_pane_html(rows: List[Any]) -> str:
        """Hiển thị một cột mã nguồn có đánh số dòng và tô màu đỏ/xanh theo từng dòng."""
        row_divs: List[str] = []
        for row in rows:
            if not isinstance(row, (list, tuple)) or len(row) < 3:
                continue
            ln, kind, text = str(row[0]), str(row[1]), str(row[2])
            escaped = html.escape(text) if text != "" else " "
            ln_html = html.escape(ln) if ln else " "
            if kind == "del":
                bg = "rgba(239, 68, 68, 0.22)"
                border = "#ef4444"
                marker = "-"
                marker_color = "#fca5a5"
                text_color = "#fee2e2"
            elif kind == "add":
                bg = "rgba(16, 185, 129, 0.22)"
                border = "#10b981"
                marker = "+"
                marker_color = "#6ee7b7"
                text_color = "#d1fae5"
            elif kind == "pad":
                bg = "rgba(148, 163, 184, 0.08)"
                border = "transparent"
                marker = "·"
                marker_color = "#64748b"
                text_color = "#94a3b8"
            else:
                bg = "transparent"
                border = "transparent"
                marker = " "
                marker_color = "#64748b"
                text_color = "#e2e8f0"

            row_divs.append(
                f"<div style='display:flex; background:{bg}; border-left:3px solid {border}; padding:0 8px 0 4px;'>"
                f"<span style='min-width:38px; text-align:right; padding-right:8px; color:#94a3b8; user-select:none; flex-shrink:0;'>{ln_html}</span>"
                f"<span style='min-width:14px; color:{marker_color}; font-weight:700; user-select:none; flex-shrink:0;'>{marker}</span>"
                f"<span style='white-space:pre; color:{text_color};'>{escaped}</span>"
                f"</div>"
            )

        body = "".join(row_divs) or "<div style='padding:8px; color:#94a3b8;'>(Không có nội dung)</div>"
        return (
            "<div style='background:#0f172a; border:1px solid rgba(148,163,184,0.28); border-radius:8px; "
            "overflow-x:auto; max-height:360px; overflow-y:auto; font-family:Consolas,\"Courier New\",monospace; "
            "font-size:12.5px; line-height:1.5; padding:6px 0;'>"
            f"{body}"
            "</div>"
        )

    @classmethod
    def render_side_by_side_comparisons(
        cls,
        comparisons: List[Dict[str, Any]],
        key_prefix: str = "cmp",
        expand_first: bool = True,
    ) -> None:
        """Vẽ bảng đối chiếu 2 cột (Trước khi sửa | Sau khi sửa) cho từng tệp và từng mục sửa."""
        if not comparisons:
            return

        for f_idx, comp in enumerate(comparisons):
            hunks = comp.get("hunks") or []
            header_label = (
                f"📄 `{comp.get('rel', '')}` — **{comp.get('status', 'Sửa')}** "
                f"({comp.get('new_lines_summary', '')} · `+{comp.get('added', 0)} / -{comp.get('removed', 0)}` dòng · {len(hunks)} mục sửa)"
            )
            with st.expander(header_label, expanded=(expand_first and f_idx == 0)):
                meta_col, btn_col = st.columns([4.5, 1.5])
                meta_col.markdown(
                    f"- **Vị trí gốc:** {comp.get('old_lines_summary', '')}  \n"
                    f"- **Vị trí mới:** {comp.get('new_lines_summary', '')}"
                )
                abs_p = str(comp.get("abs_path") or "")
                if abs_p and Path(abs_p).is_file() and AppControlAgent is not None:
                    if btn_col.button(
                        f"🎯 Mở dòng {comp.get('first_line', 1)}",
                        key=f"{key_prefix}_open_file_{f_idx}",
                        use_container_width=True,
                    ):
                        try:
                            AppControlAgent.open_in_vscode(abs_p, line=comp.get("first_line", 1), focus=True)
                        except Exception as exc:
                            st.toast(f"Không mở được VS Code: {exc}")

                if not hunks:
                    st.info("Không phát hiện dòng thay đổi nội dung.")
                    continue

                for h_idx, hunk in enumerate(hunks):
                    h_head, h_btn = st.columns([4.8, 1.2])
                    h_head.markdown(
                        f"**Mục sửa #{hunk.get('index', h_idx + 1)} ({hunk.get('action', 'Sửa')})** · "
                        f"Gốc: `{hunk.get('old_range', '')}` → Mới: `{hunk.get('new_range', '')}`"
                    )
                    if abs_p and Path(abs_p).is_file() and AppControlAgent is not None and len(hunks) > 1:
                        if h_btn.button(
                            f"Dòng {hunk.get('jump_line', 1)}",
                            key=f"{key_prefix}_jump_{f_idx}_{h_idx}",
                            use_container_width=True,
                        ):
                            try:
                                AppControlAgent.open_in_vscode(abs_p, line=hunk.get("jump_line", 1), focus=True)
                            except Exception as exc:
                                st.toast(f"Không mở được VS Code: {exc}")

                    col_before, col_after = st.columns(2)
                    with col_before:
                        st.caption(f"🔴 Trước khi sửa ({hunk.get('old_range', '')})")
                        st.markdown(cls._render_code_pane_html(hunk.get("left_rows") or []), unsafe_allow_html=True)
                    with col_after:
                        st.caption(f"🟢 Sau khi sửa ({hunk.get('new_range', '')})")
                        st.markdown(cls._render_code_pane_html(hunk.get("right_rows") or []), unsafe_allow_html=True)

                    if h_idx < len(hunks) - 1:
                        st.divider()

    def render_assistant_payload(
        self,
        content: str,
        original_code: str = "",
        final_code: str = "",
        tests_code: str = "",
        attempt_logs: List[Dict[str, Any]] | None = None,
        review_report: str = "",
        metrics: Dict[str, Any] | None = None,
        edit_comparisons: List[Dict[str, Any]] | None = None,
        msg_index: int = 0,
        is_latest: bool = False,
    ) -> None:
        if metrics:
            self.render_metrics_bar(metrics)

        st.markdown(content)

        if edit_comparisons:
            self.render_side_by_side_comparisons(
                comparisons=edit_comparisons,
                key_prefix=f"msg_{msg_index}_cmp",
                expand_first=is_latest,
            )

        CodeDiffComponent.render_diff_and_downloads(
            original_code=original_code,
            final_code=final_code,
            tests_code=tests_code,
            key_prefix=f"msg_{msg_index}",
        )

        if attempt_logs:
            with st.expander("Xem chi tiết các lần sửa (Lần 1, 2, 3, 4)", expanded=False):
                self.render_attempt_tabs(attempt_logs)

        if review_report:
            with st.expander("🔎 Xem báo cáo phân tích tĩnh (Ruff) & Độ phủ kiểm thử", expanded=False):
                st.markdown(review_report)

    def render_history(self, messages: List[Dict[str, Any]]) -> None:
        total = len(messages)
        for idx, msg in enumerate(messages):
            with st.chat_message(msg["role"]):
                if msg["role"] == "user":
                    st.markdown(msg["content"])
                else:
                    self.render_assistant_payload(
                        content=msg["content"],
                        original_code=msg.get("original_code", ""),
                        final_code=msg.get("final_code", ""),
                        tests_code=msg.get("tests_code", ""),
                        attempt_logs=msg.get("attempt_logs", []),
                        review_report=msg.get("review_report", ""),
                        metrics=msg.get("metrics", {}),
                        edit_comparisons=msg.get("edit_comparisons", []),
                        msg_index=idx,
                        is_latest=(idx == total - 1),
                    )