import time
from typing import Any, Dict, Tuple
import streamlit as st
from core.memory_manager import MemoryManager
from core.state import AgentState


class AgentStreamHandler:
    """Điều phối thực thi Multi-Agent, truy xuất kinh nghiệm cũ và lưu bài học mới."""

    def __init__(self, compiled_graph: Any):
        self.graph = compiled_graph

    def execute(
        self,
        task_type: str,
        requirement: str,
        source_code: str,
        max_retries: int,
    ) -> Tuple[Dict[str, Any], Dict[str, Any]]:
        past_experiences = MemoryManager.retrieve_relevant_lessons(
            requirement=requirement,
            source_code=source_code,
            top_k=3,
        )

        initial_state: AgentState = {
            "task_type": task_type,  # type: ignore
            "requirement": requirement,
            "original_code": source_code,
            "plan": "",
            "code": source_code,
            "tests": "",
            "test_output": "",
            "passed": False,
            "fault_source": "",
            "fix_instruction": "",
            "error_history": [],
            "attempt_logs": [],
            "stop_reason": "",
            "iteration": 0,
            "max_retries": max_retries,
            "ruff_output": "",
            "review_report": "",
            "review_passed": False,
            "review_count": 0,
            "past_experiences": past_experiences,
            "final_response": "",
        }

        current_state: Dict[str, Any] = dict(initial_state)
        runtime_error = None
        hard_step_limit = max_retries * 5 + 12
        start_time = time.perf_counter()

        with st.status("🧠 Planner đang phân tích yêu cầu và tra cứu kinh nghiệm cũ...", expanded=True) as status:
            if past_experiences:
                st.info("📚 Đã tìm thấy các ca sửa lỗi tương tự trong lịch sử để AI tham khảo.")

            try:
                for event in self.graph.stream(
                    initial_state,
                    config={"recursion_limit": hard_step_limit},
                ):
                    for node_name, output in event.items():
                        current_state.update(output)
                        self._update_step_status(
                            node_name=node_name,
                            output=output,
                            current_state=current_state,
                            max_retries=max_retries,
                            status_box=status,
                        )

                if current_state["passed"]:
                    saved_lesson = MemoryManager.record_solved_case(current_state)
                    if saved_lesson:
                        st.write("💾 **Bộ nhớ AI:** Đã tổng hợp và lưu kinh nghiệm sửa lỗi mới.")
                    status.update(
                        label=f"✅ Hoàn tất xử lý (Đạt kiểm thử ở Lần {current_state['iteration']})",
                        state="complete",
                        expanded=False,
                    )
                else:
                    reason = current_state.get("stop_reason") or "Chạm giới hạn lần thử"
                    status.update(label=f"⚠️ Đã dừng ({reason})", state="complete", expanded=False)

            except Exception as e:
                runtime_error = str(e)
                status.update(label="❌ Dừng do lỗi kết nối / thực thi", state="error", expanded=True)

        elapsed_sec = round(time.perf_counter() - start_time, 1)
        metrics = {
            "elapsed_sec": elapsed_sec,
            "iterations": current_state.get("iteration", 0),
            "passed": current_state.get("passed", False),
            "review_passed": current_state.get("review_passed", False),
            "used_memory": bool(past_experiences),
            "runtime_error": runtime_error,
        }
        return current_state, metrics

    @staticmethod
    def _update_step_status(
        node_name: str,
        output: Dict[str, Any],
        current_state: Dict[str, Any],
        max_retries: int,
        status_box: Any,
    ) -> None:
        if node_name == "planner":
            st.write("✔️ **Planner:** Đã hoàn tất phân tích yêu cầu.")
            status_box.update(label="💻 Coder đang viết / sửa mã nguồn (Lần 1)...")

        elif node_name == "coder":
            attempt_no = current_state["iteration"] + 1
            st.write(f"✔️ **Coder:** Đã hoàn tất mã nguồn (Lần {attempt_no}).")
            if not current_state.get("tests"):
                status_box.update(label="🧪 Tester đang tạo kịch bản kiểm thử pytest...")
            else:
                status_box.update(label=f"⚙️ Sandbox đang test thử code (Lần {attempt_no})...")

        elif node_name == "tester":
            attempt_no = current_state["iteration"] + 1
            st.write("✔️ **Tester:** Đã chuẩn bị xong bộ kiểm thử.")
            status_box.update(label=f"⚙️ Sandbox đang test thử code (Lần {attempt_no})...")

        elif node_name == "sandbox":
            attempt_no = output["iteration"]
            if output.get("passed"):
                st.write(f"✔️ **Sandbox (Lần {attempt_no}):** Test thử code thành công!")
                status_box.update(label="🔎 Reviewer đang thực hiện tra soát quy tắc Ruff...")
            else:
                st.write(f"❌ **Sandbox (Lần {attempt_no}):** Code còn lỗi kiểm thử.")
                if output.get("stop_reason") or attempt_no >= max_retries:
                    status_box.update(label="💬 Responder đang tổng hợp kết quả...")
                else:
                    status_box.update(label="🔍 Debugger đang phân tích nguyên nhân lỗi...")

        elif node_name == "debugger":
            st.write(f"✔️ **Debugger:** Đã chẩn đoán lỗi (`{output.get('fault_source')}`).")
            if output.get("fault_source") == "test":
                status_box.update(label="🧪 Tester đang chỉnh sửa lại bộ kiểm thử...")
            else:
                next_no = current_state["iteration"] + 1
                status_box.update(label=f"💻 Coder đang vá lỗi mã nguồn (Lần {next_no})...")

        elif node_name == "reviewer":
            if output.get("review_passed"):
                st.write("✔️ **Reviewer:** Tra soát quy tắc Ruff đạt chuẩn.")
                status_box.update(label="💬 Responder đang tổng hợp kết quả...")
            else:
                st.write("⚠️ **Reviewer:** Phát hiện cảnh báo Ruff, gửi lại Coder tối ưu.")
                if current_state.get("review_count", 0) >= 2 or current_state["iteration"] >= max_retries:
                    status_box.update(label="💬 Responder đang tổng hợp kết quả...")
                else:
                    status_box.update(label="💻 Coder đang tối ưu code theo quy tắc Ruff...")

        elif node_name == "responder":
            st.write("✔️ **Responder:** Đã tổng hợp xong câu trả lời.")