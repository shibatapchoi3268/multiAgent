from dataclasses import dataclass
import streamlit as st
from core.memory_manager import MemoryManager
from core.model_manager import ModelManager
from ui.session_manager import SessionManager
from ui.settings_modal import ApiSettingsModal


@dataclass
class UIConfig:
    routing_mode: str
    max_retries: int
    pasted_code: str
    main_model_label: str
    code_model_label: str


class SidebarComponent:
    """Thành phần thanh điều hướng, lịch sử nhiều đoạn chat, kho tri thức & nút Setting API Key."""

    SAMPLE_CODES = {
        "-- Chọn mẫu thử nhanh --": "",
        "Mẫu 1: Lỗi cú pháp & tên biến": (
            "def calculate_order_summary(items, tax_rate=0.1)\n"
            "    subtotal = 0\n"
            "    valid_items = []\n"
            "    for item in items:\n"
            "        if item['price'] > 0 and item['quantity'] > 0:\n"
            "            subtotal += item['price'] * item['quantity']\n"
            "            valid_items.push(item['name'])\n"
            "    tax = subtotl * tax_rate\n"
            "    return {'count': len(valid_items), 'total': round(subtotal + tax, 2}\n"
        ),
        "Mẫu 2: Lỗi logic thuật toán": (
            "def find_second_largest(numbers):\n"
            "    if len(numbers) < 2:\n"
            "        return None\n"
            "    numbers.sort()\n"
            "    return numbers[-2]\n"
        ),
        "Mẫu 3: Lỗi chuẩn PEP8 / Ruff": (
            "import os\n"
            "import json\n\n"
            "def filter_active_users(users, default_tags=[]):\n"
            "    unused_var = 123\n"
            "    result = []\n"
            "    for u in users:\n"
            "        if u.get('active') == True and u.get('email') != None:\n"
            "            result.append(u['name'])\n"
            "    return result\n"
        ),
    }

    @staticmethod
    def _on_session_select_change() -> None:
        selected_sid = st.session_state.get(SessionManager.SELECTOR_KEY)
        if selected_sid and selected_sid != SessionManager.get_current_session_id():
            SessionManager.switch_session(selected_sid)

    def _render_history_and_memory_section(self) -> None:
        st.subheader("📜 Lịch sử & Tri thức AI")

        col_new, col_del = st.columns([2.4, 1])
        with col_new:
            if st.button(
                "➕ Đoạn chat mới",
                type="primary",
                use_container_width=True,
                key="new_chat_btn",
            ):
                SessionManager.start_new_session()
                st.rerun()
        with col_del:
            if st.button(
                "🗑️ Xóa",
                use_container_width=True,
                key="del_chat_btn",
                help="Xóa đoạn chat hiện tại",
            ):
                SessionManager.clear_history()
                st.rerun()

        sessions = MemoryManager.list_chat_sessions()
        current_sid = SessionManager.get_current_session_id()

        session_map = {s["session_id"]: s for s in sessions}
        session_ids = list(session_map.keys())
        if current_sid not in session_ids:
            session_ids.insert(0, current_sid)
            session_map[current_sid] = {
                "session_id": current_sid,
                "title": "✨ Đoạn chat mới (chưa có tin nhắn)",
                "updated_at": "",
            }

        # Đồng bộ khóa selectbox với phiên hiện hành trước khi render (chống lỗi nhảy về chat cũ)
        if st.session_state.get(SessionManager.SELECTOR_KEY) not in session_ids:
            st.session_state[SessionManager.SELECTOR_KEY] = current_sid
        elif st.session_state.get(SessionManager.SELECTOR_KEY) != current_sid:
            st.session_state[SessionManager.SELECTOR_KEY] = current_sid

        st.selectbox(
            f"Các phiên đã lưu ({len(sessions)}):",
            options=session_ids,
            format_func=lambda sid: (
                f"{session_map[sid]['title']}"
                + (f" ({session_map[sid]['updated_at']})" if session_map[sid].get("updated_at") else "")
            ),
            key=SessionManager.SELECTOR_KEY,
            on_change=self._on_session_select_change,
        )

        lessons = MemoryManager.list_all_lessons()
        with st.expander(f"🧠 Kho tri thức AI đã học ({len(lessons)} ca)", expanded=False):
            if not lessons:
                st.caption("Chưa có ca sửa lỗi nào được lưu. Khi code chạy đạt kiểm thử, AI sẽ tự tổng hợp kinh nghiệm tại đây.")
            else:
                for idx, item in enumerate(lessons[:10], start=1):
                    st.markdown(f"**#{idx} [{item['error_tags']}]**")
                    st.caption(item["lesson_summary"])
                if st.button("Xóa toàn bộ bộ nhớ kinh nghiệm", key="clear_kb_btn", use_container_width=True):
                    MemoryManager.clear_knowledge_base()
                    st.rerun()

    def _render_api_setting_entry(self) -> tuple[str, str]:
        st.subheader("🔑 Cấu hình API & Model")

        main_mdl = ModelManager.get_model_for_role("chat")
        code_mdl = ModelManager.get_model_for_role("code")

        st.caption(
            f"• **Mô hình chính:** `{main_mdl['model_name']}`\n"
            f"• **Quản lý Code:** `{code_mdl['model_name']}`"
        )

        if st.button(
            "⚙️ Setting API Key & Model",
            use_container_width=True,
            key="open_api_settings_btn",
        ):
            ApiSettingsModal.open()

        return (
            ModelManager.format_label(main_mdl),
            ModelManager.format_label(code_mdl),
        )

    def render(self) -> UIConfig:
        with st.sidebar:
            self._render_history_and_memory_section()
            st.divider()

            main_label, code_label = self._render_api_setting_entry()
            st.divider()

            st.subheader("⚙️ Chế độ điều phối")
            mode_options = {
                "auto": "🤖 Tự động (Gemini trò chuyện & phân việc Code)",
                "fix_bug": "🛠️ Ép buộc Sửa lỗi code (Gemma 31B)",
                "create_new": "✨ Ép buộc Viết code mới (Gemma 31B)",
                "only_chat": "💬 Chỉ trò chuyện với Gemini",
            }
            routing_mode = st.selectbox(
                "Luồng xử lý:",
                options=list(mode_options.keys()),
                index=0,
                format_func=lambda k: mode_options[k],
            )

            max_retries = st.slider(
                "Số lần cụm Agent tự sửa tối đa:",
                min_value=1,
                max_value=5,
                value=4,
            )

            st.divider()
            with st.expander("📎 Đính kèm mã Python cần sửa (tùy chọn)", expanded=False):
                uploaded_file = st.file_uploader("Tải tệp .py lên:", type=["py"])
                if uploaded_file is not None:
                    file_content = uploaded_file.read().decode("utf-8")
                    SessionManager.set_sidebar_code(file_content)

                selected_sample = st.selectbox(
                    "Hoặc nạp nhanh mẫu kiểm thử:",
                    options=list(self.SAMPLE_CODES.keys()),
                )
                if selected_sample != "-- Chọn mẫu thử nhanh --":
                    if st.button("Nạp mẫu vào ô code", use_container_width=True):
                        SessionManager.set_sidebar_code(self.SAMPLE_CODES[selected_sample])

                pasted_code = st.text_area(
                    "Mã nguồn đính kèm:",
                    key=SessionManager.CODE_INPUT_KEY,
                    height=180,
                    placeholder="Dán đoạn code Python dài tại đây (hoặc dán thẳng vào khung chat)...",
                )

        return UIConfig(
            routing_mode=routing_mode,
            max_retries=max_retries,
            pasted_code=pasted_code.strip(),
            main_model_label=main_label,
            code_model_label=code_label,
        )