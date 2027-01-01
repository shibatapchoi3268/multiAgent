from core.base_agent import BaseAgent
from core.state import AgentState

agent = BaseAgent("tester", required_tasks=["create_new", "fix_bug"])

def tester_node(state: AgentState):
    print(f"\n--- [3] {agent.config.name} ---")
    if state.get("fault_source") == "test" and state.get("tests"):
        content = (
            f"Đặc tả:\n{state['plan']}\n\n"
            f"Tệp test bị lỗi:\n```python\n{state['tests']}\n```\n\n"
            f"Chỉ thị sửa test:\n{state['fix_instruction']}"
        )
    else:
        content = f"Đặc tả:\n{state['plan']}\n\nMã nguồn solution.py:\n```python\n{state['code']}\n```"
    tests = agent.extract_code(agent.ask(state["task_type"], content))
    return {"tests": tests}