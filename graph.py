from langgraph.graph import END, StateGraph
from agents.coder import coder_node
from agents.debugger import debugger_node
from agents.planner import planner_node
from agents.responder import responder_node
from agents.reviewer import reviewer_node
from agents.tester import tester_node
from core.state import AgentState
from tools.sandbox import sandbox_node


def route_after_coder(state: AgentState):
    return "sandbox" if state.get("tests") else "tester"


def route_after_sandbox(state: AgentState):
    if state["passed"]:
        return "reviewer"
    if state.get("stop_reason") or state["iteration"] >= state["max_retries"]:
        return "responder"
    return "debugger"


def route_after_debugger(state: AgentState):
    return "tester" if state["fault_source"] == "test" else "coder"


def route_after_reviewer(state: AgentState):
    if (
        state.get("review_passed")
        or state.get("review_count", 0) >= 2
        or state["iteration"] >= state["max_retries"]
    ):
        return "responder"
    return "coder"


def build_graph():
    workflow = StateGraph(AgentState)
    workflow.add_node("planner", planner_node)
    workflow.add_node("coder", coder_node)
    workflow.add_node("tester", tester_node)
    workflow.add_node("sandbox", sandbox_node)
    workflow.add_node("debugger", debugger_node)
    workflow.add_node("reviewer", reviewer_node)
    workflow.add_node("responder", responder_node)

    workflow.set_entry_point("planner")
    workflow.add_edge("planner", "coder")
    workflow.add_conditional_edges(
        "coder", route_after_coder, {"tester": "tester", "sandbox": "sandbox"}
    )
    workflow.add_edge("tester", "sandbox")
    workflow.add_conditional_edges(
        "sandbox",
        route_after_sandbox,
        {"reviewer": "reviewer", "responder": "responder", "debugger": "debugger"},
    )
    workflow.add_conditional_edges(
        "debugger", route_after_debugger, {"coder": "coder", "tester": "tester"}
    )
    workflow.add_conditional_edges(
        "reviewer", route_after_reviewer, {"coder": "coder", "responder": "responder"}
    )
    workflow.add_edge("responder", END)
    return workflow.compile()