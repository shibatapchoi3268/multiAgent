import streamlit as st


class ThemeManager:
    """Quản lý cấu hình trang, giao diện CSS và thành phần tiêu đề."""

    CUSTOM_CSS = """
    <style>
        .block-container {
            padding-top: 1.5rem;
            padding-bottom: 2rem;
        }
        .metric-badge {
            display: inline-block;
            padding: 0.2rem 0.65rem;
            margin-right: 0.4rem;
            margin-bottom: 0.4rem;
            border-radius: 999px;
            font-size: 0.82rem;
            font-weight: 500;
            background-color: rgba(128, 128, 128, 0.14);
            border: 1px solid rgba(128, 128, 128, 0.25);
        }
        .stChatMessage {
            border-radius: 12px;
        }
    </style>
    """

    MERMAID_FLOW = """
    graph LR
        U[Người dùng] --> P[Planner]
        P --> C[Coder]
        C --> T[Tester]
        T --> S[Sandbox Pytest]
        S -- Lỗi --> D[Debugger]
        D -- Sửa code --> C
        D -- Sửa test --> T
        S -- Đạt Test --> R[Reviewer + Ruff]
        R -- Cảnh báo --> C
        R -- Đạt chuẩn --> RES[Responder]
        RES --> U
    """

    @classmethod
    def apply(cls) -> None:
        st.set_page_config(
            page_title="Multi-Agent Auto-Dev & Debug",
            page_icon="🤖",
            layout="wide",
            initial_sidebar_state="expanded",
        )
        st.markdown(cls.CUSTOM_CSS, unsafe_allow_html=True)

    @classmethod
    def render_header(cls) -> None:
        col_title, col_arch = st.columns([5, 1.3])
        with col_title:
            st.title("Trợ lý Sửa lỗi & Phát triển Code (Multi-Agent)")
            st.caption("LangGraph Multi-Agent • Pytest Sandbox • Ruff Static Analysis")
        with col_arch:
            st.write("")
            with st.popover("📐 Luồng xử lý", use_container_width=True):
                st.markdown("**Kiến trúc điều phối 6 tác nhân:**")
                st.code(
                    "Planner → Coder → Tester → Sandbox ⇄ Debugger → Reviewer (Ruff) → Responder",
                    language="text",
                )
                st.caption(
                    "Hệ thống tự động kiểm thử trong môi trường cô lập và tra soát chuẩn PEP8/Ruff trước khi trả kết quả."
                )