from typing import Any, Dict, List, Literal, TypedDict

TaskType = Literal["create_new", "fix_bug"]

class AgentState(TypedDict):
    task_type: TaskType
    requirement: str
    original_code: str
    plan: str
    code: str
    tests: str
    test_output: str
    passed: bool
    fault_source: str
    fix_instruction: str
    error_history: List[str]
    attempt_logs: List[Dict[str, Any]]
    stop_reason: str
    iteration: int
    max_retries: int
    ruff_output: str
    review_report: str
    review_passed: bool
    review_count: int
    past_experiences: str
    final_response: str