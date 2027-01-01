from core.base_agent import BaseAgent
from core.state import AgentState

agent = BaseAgent("coder", required_tasks=["create_new", "fix_bug"])

def coder_node(state: AgentState):
    print(f"\n--- [2] {agent.config.name} (Vòng {state['iteration'] + 1}) ---")
    if state["iteration"] == 0:
        content = f"Đặc tả:\n{state['plan']}"
        if state.get("code"):
            content += f"\n\nMã nguồn gốc:\n```python\n{state['code']}\n```"
    else:
        content = (
            f"Đặc tả:\n{state['plan']}\n\n"
            f"Mã nguồn hiện tại:\n```python\n{state['code']}\n```\n\n"
            f"Chỉ thị vá lỗi từ Debugger:\n{state['fix_instruction']}"
        )
    code = agent.extract_code(agent.ask(state["task_type"], content))
    return {"code": code}