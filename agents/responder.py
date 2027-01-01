from core.base_agent import BaseAgent
from core.state import AgentState

agent = BaseAgent("responder", required_tasks=["create_new", "fix_bug"])


def responder_node(state: AgentState):
    print(f"\n--- [6] {agent.config.name}: Đang tổng hợp câu trả lời cho người dùng ---")
    status_text = (
        "ĐẠT TOÀN BỘ KIỂM THỬ (PASS)"
        if state["passed"]
        else f"CHƯA VƯỢT QUA HẾT KIỂM THỬ ({state.get('stop_reason') or 'Chạm giới hạn vòng lặp'})"
    )

    content = (
        f"Yêu cầu của người dùng:\n{state['requirement']}\n\n"
        f"Trạng thái Sandbox: {status_text} (sau {state['iteration']}/{state['max_retries']} lần)\n\n"
    )
    if state["task_type"] == "fix_bug" and state.get("original_code"):
        content += f"Mã nguồn gốc người dùng gửi:\n```python\n{state['original_code']}\n```\n\n"

    content += (
        f"Mã nguồn mới nhất sau khi Multi-Agent xử lý:\n```python\n{state['code']}\n```\n\n"
        f"Log kiểm thử cuối cùng:\n{state['test_output'][-1000:]}\n\n"
        f"Báo cáo phân tích tĩnh (Ruff & Reviewer):\n{state.get('review_report', 'Chưa chạy bước kiểm duyệt chất lượng.')}"
    )

    final_reply = agent.ask(state["task_type"], content)
    return {"final_response": final_reply}