import difflib
import streamlit as st


class CodeDiffComponent:
    """Hiển thị so sánh thay đổi mã nguồn (Diff) và nút tải tệp kết quả."""

    @staticmethod
    def render_diff_and_downloads(
        original_code: str,
        final_code: str,
        tests_code: str = "",
        key_prefix: str = "msg",
    ) -> None:
        if not final_code:
            return

        # Hàng nút tải xuống trực tiếp
        col1, col2, _ = st.columns([1.2, 1.4, 3])
        with col1:
            st.download_button(
                label="⬇️ Tải solution.py",
                data=final_code,
                file_name="solution.py",
                mime="text/x-python",
                key=f"{key_prefix}_dl_sol",
                use_container_width=True,
            )
        if tests_code:
            with col2:
                st.download_button(
                    label="⬇️ Tải test_solution.py",
                    data=tests_code,
                    file_name="test_solution.py",
                    mime="text/x-python",
                    key=f"{key_prefix}_dl_test",
                    use_container_width=True,
                )

        # Chỉ hiển thị Diff nếu có mã gốc và mã đã có sự thay đổi
        if original_code and original_code.strip() != final_code.strip():
            diff_lines = list(
                difflib.unified_diff(
                    original_code.strip().splitlines(),
                    final_code.strip().splitlines(),
                    fromfile="Ban_goc.py",
                    tofile="Ban_da_sua.py",
                    lineterm="",
                )
            )
            if diff_lines:
                with st.expander("🔍 So sánh thay đổi từng dòng (Code Diff)", expanded=False):
                    st.code("\n".join(diff_lines), language="diff")