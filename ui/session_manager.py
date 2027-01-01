from typing import Any, Dict, List, Optional
import streamlit as st
from core.memory_manager import MemoryManager


class SessionManager:
    """Quản lý trạng thái phiên làm việc hiện tại và đồng bộ lịch sử nhiều đoạn chat vào SQLite."""

    SESSION_ID_KEY = "active_session_id"
    SELECTOR_KEY = "history_session_selector"
    MESSAGES_KEY = "chat_messages"
    CODE_INPUT_KEY = "sidebar_code_input"

    DEFAULT_GREETING = (
        "Xin chào! Hãy nhập yêu cầu trò chuyện, sửa đa tệp, tự chạy test hoặc dán mã Python "
        "(hoặc tải tệp `.py` ở thanh bên trái) vào khung chat bên dưới."
    )

    @classmethod
    def _reset_transient_ui_state(cls) -> None:
        """Dọn sạch các trạng thái tạm của phiên cũ để không rò rỉ sang đoạn chat khác."""
        st.session_state["pending_action"] = None
        st.session_state["last_media"] = []
        st.session_state["last_edit_comparisons"] = None
        st.session_state["activity_log"] = []

    @classmethod
    def initialize(cls) -> None:
        MemoryManager.initialize_db()
        if cls.SESSION_ID_KEY not in st.session_state:
            existing_sessions = MemoryManager.list_chat_sessions()
            if existing_sessions:
                latest_id = existing_sessions[0]["session_id"]
                st.session_state[cls.SESSION_ID_KEY] = latest_id
                st.session_state[cls.SELECTOR_KEY] = latest_id
                st.session_state[cls.MESSAGES_KEY] = (
                    MemoryManager.load_chat_session(latest_id)
                    or [{"role": "assistant", "content": cls.DEFAULT_GREETING}]
                )
            else:
                new_id = MemoryManager.generate_session_id()
                st.session_state[cls.SESSION_ID_KEY] = new_id
                st.session_state[cls.SELECTOR_KEY] = new_id
                st.session_state[cls.MESSAGES_KEY] = [
                    {"role": "assistant", "content": cls.DEFAULT_GREETING}
                ]

        if cls.CODE_INPUT_KEY not in st.session_state:
            st.session_state[cls.CODE_INPUT_KEY] = ""

    @classmethod
    def get_current_session_id(cls) -> str:
        return st.session_state[cls.SESSION_ID_KEY]

    @classmethod
    def get_messages(cls) -> List[Dict[str, Any]]:
        return st.session_state.get(cls.MESSAGES_KEY, [])

    @classmethod
    def start_new_session(cls) -> None:
        new_id = MemoryManager.generate_session_id()
        st.session_state[cls.SESSION_ID_KEY] = new_id
        st.session_state[cls.SELECTOR_KEY] = new_id
        st.session_state[cls.MESSAGES_KEY] = [
            {"role": "assistant", "content": cls.DEFAULT_GREETING}
        ]
        st.session_state[cls.CODE_INPUT_KEY] = ""
        cls._reset_transient_ui_state()

    @classmethod
    def switch_session(cls, session_id: str) -> None:
        loaded = MemoryManager.load_chat_session(session_id)
        if loaded:
            st.session_state[cls.SESSION_ID_KEY] = session_id
            st.session_state[cls.SELECTOR_KEY] = session_id
            st.session_state[cls.MESSAGES_KEY] = loaded
            cls._reset_transient_ui_state()

    @classmethod
    def delete_session(cls, session_id: str) -> None:
        MemoryManager.delete_chat_session(session_id)
        if session_id == cls.get_current_session_id():
            remaining = MemoryManager.list_chat_sessions()
            if remaining:
                cls.switch_session(remaining[0]["session_id"])
            else:
                cls.start_new_session()

    @classmethod
    def add_user_message(cls, content: str) -> None:
        st.session_state[cls.MESSAGES_KEY].append({"role": "user", "content": content})
        MemoryManager.save_chat_session(
            session_id=cls.get_current_session_id(),
            messages=st.session_state[cls.MESSAGES_KEY],
        )

    @classmethod
    def add_assistant_message(
        cls,
        content: str,
        original_code: str = "",
        final_code: str = "",
        tests_code: str = "",
        attempt_logs: Optional[List[Dict[str, Any]]] = None,
        review_report: str = "",
        metrics: Optional[Dict[str, Any]] = None,
        edit_comparisons: Optional[List[Dict[str, Any]]] = None,
    ) -> None:
        st.session_state[cls.MESSAGES_KEY].append(
            {
                "role": "assistant",
                "content": content,
                "original_code": original_code,
                "final_code": final_code,
                "tests_code": tests_code,
                "attempt_logs": attempt_logs or [],
                "review_report": review_report,
                "metrics": metrics or {},
                "edit_comparisons": edit_comparisons or [],
            }
        )
        MemoryManager.save_chat_session(
            session_id=cls.get_current_session_id(),
            messages=st.session_state[cls.MESSAGES_KEY],
        )

    @classmethod
    def set_sidebar_code(cls, code: str) -> None:
        st.session_state[cls.CODE_INPUT_KEY] = code

    @classmethod
    def clear_history(cls) -> None:
        cls.delete_session(cls.get_current_session_id())