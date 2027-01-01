from core.base_agent import BaseAgent
from core.state import AgentState

agent = BaseAgent("planner", required_tasks=["create_new", "fix_bug"])


def planner_node(state: AgentState):
    print(f"\n--- [1] {agent.config.name} ({state['task_type']}) ---")
    content = f"Yêu cầu người dùng:\n{state['requirement']}"
    if state["task_type"] == "fix_bug" and state.get("code"):
        content += f"\n\nMã nguồn hiện tại cần sửa:\n```python\n{state['code']}\n```"

    if state.get("past_experiences"):
        content += f"\n\n{state['past_experiences']}"

    plan = agent.ask(state["task_type"], content)
    return {"plan": plan}