import os
import subprocess
import sys
import tempfile
from core.state import AgentState


def sandbox_node(state: AgentState):
    next_iter = state["iteration"] + 1
    print(f"\n--- [4] SANDBOX (Lần {next_iter}/{state['max_retries']}) ---")

    with tempfile.TemporaryDirectory() as tmp_dir:
        with open(os.path.join(tmp_dir, "solution.py"), "w", encoding="utf-8") as f:
            f.write(state["code"])
        with open(os.path.join(tmp_dir, "test_solution.py"), "w", encoding="utf-8") as f:
            f.write(state["tests"])

        try:
            res = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "--tb=short"],
                cwd=tmp_dir,
                capture_output=True,
                text=True,
                timeout=10,
            )
            passed = res.returncode == 0
            output = (res.stdout + "\n" + res.stderr).strip()
        except subprocess.TimeoutExpired:
            passed = False
            output = "TimeoutError: Mã nguồn chạy quá 10 giây (nghi ngờ vòng lặp vô hạn trong code)."

    prev_logs = state.get("attempt_logs", [])
    is_duplicate = (not passed) and any(
        log["code"].strip() == state["code"].strip()
        and log["tests"].strip() == state["tests"].strip()
        for log in prev_logs
    )

    if passed:
        stop_reason = "Vượt qua toàn bộ kiểm thử"
    elif is_duplicate:
        stop_reason = "Dừng sớm: AI sinh lại đoạn code giống hệt lần trước (chặn lặp vô ích)"
    elif next_iter >= state["max_retries"]:
        stop_reason = f"Đã chạm giới hạn tối đa {state['max_retries']} lần thử"
    else:
        stop_reason = ""

    thought_label = (
        "Phân tích của Planner (Lần 1)"
        if next_iter == 1
        else f"Suy nghĩ & chỉ thị vá lỗi của Debugger (trước Lần {next_iter})"
    )
    thought_content = (
        state.get("plan", "")
        if next_iter == 1
        else f"Nguồn lỗi xác định: `{state.get('fault_source', 'code')}`\n\n{state.get('fix_instruction', '')}"
    )

    record = {
        "attempt": next_iter,
        "thought_label": thought_label,
        "thought": thought_content,
        "code": state["code"],
        "tests": state["tests"],
        "passed": passed,
        "test_output": output[-1500:],
    }

    print("Kết quả:", "ĐẠT (PASS)" if passed else "LỖI (FAIL)")
    history = state["error_history"] + ([] if passed else [output[-1000:]])

    return {
        "passed": passed,
        "test_output": output,
        "error_history": history,
        "attempt_logs": prev_logs + [record],
        "stop_reason": stop_reason,
        "iteration": next_iter,
    }