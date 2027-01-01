import json
import os
import re
import subprocess
import sys
import tempfile
from core.base_agent import BaseAgent
from core.llm import llm_role
from core.state import AgentState

agent = BaseAgent("reviewer", required_tasks=["create_new", "fix_bug"])


def run_ruff_check(code: str) -> tuple[bool, str]:
    """Chạy công cụ phân tích tĩnh Ruff trên mã nguồn Python."""
    with tempfile.TemporaryDirectory() as tmp_dir:
        file_path = os.path.join(tmp_dir, "solution.py")
        with open(file_path, "w", encoding="utf-8") as f:
            f.write(code)

        res = subprocess.run(
            [
                sys.executable,
                "-m",
                "ruff",
                "check",
                "--select",
                "E,W,F,B,C90,SIM",
                "--ignore",
                "E501",
                "--no-cache",
                "--output-format=concise",
                "solution.py",
            ],
            cwd=tmp_dir,
            capture_output=True,
            text=True,
            timeout=10,
        )
        raw_out = (res.stdout + "\n" + res.stderr).strip()
        if res.returncode == 0:
            return True, "Ruff Static Analysis: Đạt chuẩn (0 lỗi, 0 cảnh báo)."
        return False, raw_out


def reviewer_node(state: AgentState):
    next_review = state.get("review_count", 0) + 1
    print(f"\n--- [5.5] {agent.config.name} + RUFF (Lần kiểm duyệt {next_review}) ---")

    ruff_ok, ruff_output = run_ruff_check(state["code"])
    print("Kết quả Ruff:", "SẠCH LỖI" if ruff_ok else f"\n{ruff_output}")

    content = (
        f"Yêu cầu bài toán:\n{state['requirement']}\n\n"
        f"Mã nguồn cần kiểm duyệt (đã vượt qua unit test):\n```python\n{state['code']}\n```\n\n"
        f"Kết quả phân tích tĩnh từ công cụ Ruff:\n{ruff_output}"
    )

    with llm_role("review"):
        raw = agent.ask(state["task_type"], content)

    match = re.search(r"\{.*\}", raw, re.DOTALL)
    try:
        parsed = json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        parsed = {}

    llm_passed = bool(parsed.get("review_passed", ruff_ok))
    # Ràng buộc cứng: nếu Ruff còn báo lỗi thì không bao giờ cho phép pass
    final_review_passed = ruff_ok and llm_passed

    summary = parsed.get("review_summary", "Đã hoàn tất phân tích tĩnh bằng Ruff.")
    fix_instruction = parsed.get("fix_instruction", "")
    if not ruff_ok and not fix_instruction:
        fix_instruction = f"Sửa toàn bộ các cảnh báo sau từ công cụ Ruff:\n{ruff_output}"

    review_report = (
        f"**Kết quả Ruff:** {'✅ Đạt (0 cảnh báo)' if ruff_ok else '⚠️ Phát hiện vấn đề cần tối ưu'}\n\n"
        f"```text\n{ruff_output}\n```\n\n"
        f"**Đánh giá của Reviewer Agent:** {summary}"
    )

    return {
        "ruff_output": ruff_output,
        "review_report": review_report,
        "review_passed": final_review_passed,
        "review_count": next_review,
        "fault_source": "review",
        "fix_instruction": fix_instruction,
    }