import json
import re
from core.base_agent import BaseAgent
from core.state import AgentState

agent = BaseAgent("debugger", required_tasks=["create_new", "fix_bug"])


def debugger_node(state: AgentState):
    print(f"\n--- [5] {agent.config.name} ---")
    content = (
        f"Đặc tả:\n{state['plan']}\n\n"
        f"solution.py:\n```python\n{state['code']}\n```\n\n"
        f"test_solution.py:\n```python\n{state['tests']}\n```\n\n"
        f"Log lỗi mới nhất:\n{state['test_output'][-1500:]}"
    )

    if state.get("past_experiences"):
        content += f"\n\n{state['past_experiences']}"

    raw = agent.ask(state["task_type"], content)
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    try:
        parsed = json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        parsed = {}

    fault_source = parsed.get("fault_source", "code")
    if fault_source not in ("code", "test"):
        fault_source = "code"
    return {
        "fault_source": fault_source,
        "fix_instruction": parsed.get("fix_instruction", raw),
    }