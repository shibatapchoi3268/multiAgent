import json
import os
import re
import subprocess
import sys
import tempfile
import time
from typing import List, TypedDict

from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from langgraph.graph import END, StateGraph

load_dotenv()

# 1. Khởi tạo kết nối tới Gemma 4 31B (free) qua OpenRouter (BYOK)
llm = ChatOpenAI(
    model="google/gemma-4-31b-it:free",
    base_url="https://openrouter.ai/api/v1",
    api_key=os.environ["OPENROUTER_API_KEY"],
    temperature=0.1,
    default_headers={
        "HTTP-Referer": "http://localhost:3000",
        "X-Title": "Multi-Agent Auto-Dev",
    },
)


def call_llm(system_prompt: str, user_prompt: str) -> str:
    """Gọi LLM kèm giãn nhịp 2 giây và tự thử lại nếu gặp lỗi giới hạn tốc độ."""
    time.sleep(2)
    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_prompt),
    ]
    for attempt in range(3):
        try:
            return llm.invoke(messages).content
        except Exception as e:
            if "429" in str(e) or "503" in str(e):
                wait_s = 10 * (attempt + 1)
                print(f"[API] Tạm nghẽn, chờ {wait_s}s...")
                time.sleep(wait_s)
            else:
                raise e
    raise RuntimeError("Không thể nhận phản hồi từ API sau 3 lần thử.")


def extract_code(text: str) -> str:
    """Trích xuất mã Python sạch từ khối Markdown."""
    match = re.search(r"```(?:python)?\s*(.*?)\s*```", text, re.DOTALL)
    return match.group(1).strip() if match else text.strip()


# 2. Trạng thái dùng chung (Shared State)
class AgentState(TypedDict):
    requirement: str
    plan: str
    code: str
    tests: str
    test_output: str
    passed: bool
    fault_source: str
    fix_instruction: str
    error_history: List[str]
    iteration: int
    max_retries: int


# 3. Định nghĩa 4 Agent và nút thực thi Sandbox
def planner_node(state: AgentState):
    print("\n--- [1] PLANNER AGENT: Đang lập đặc tả kỹ thuật ---")
    sys_prompt = (
        "Bạn là Software Architect. Phân tích yêu cầu và trả về đặc tả ngắn gọn gồm: "
        "tên hàm chính xác, tham số, kiểu trả về và 4-5 trường hợp biên (edge cases) cần xử lý."
    )
    plan = call_llm(sys_prompt, f"Yêu cầu bài toán:\n{state['requirement']}")
    print(plan[:300] + "...\n")
    return {"plan": plan}


def coder_node(state: AgentState):
    print(f"\n--- [2] CODER AGENT (Vòng {state['iteration'] + 1}): Đang viết/vá mã nguồn ---")
    sys_prompt = (
        "Bạn là Senior Python Developer. Chỉ trả về đúng 1 khối mã ```python ... ``` hoàn chỉnh "
        "cho tệp solution.py, không thêm giải thích thừa."
    )
    if state["iteration"] == 0:
        user_prompt = f"Đặc tả kỹ thuật:\n{state['plan']}"
    else:
        user_prompt = (
            f"Đặc tả kỹ thuật:\n{state['plan']}\n\n"
            f"Mã nguồn hiện tại (solution.py):\n```python\n{state['code']}\n```\n\n"
            f"Chỉ thị vá lỗi từ Debugger:\n{state['fix_instruction']}\n\n"
            "Hãy sửa mã nguồn theo đúng chỉ thị và trả về toàn bộ tệp solution.py mới."
        )
    code = extract_code(call_llm(sys_prompt, user_prompt))
    return {"code": code}


def tester_node(state: AgentState):
    print("\n--- [3] TESTER AGENT: Đang sinh/cập nhật bộ kiểm thử pytest ---")
    sys_prompt = (
        "Bạn là QA Engineer. Viết unit test bằng pytest import từ module `solution`. "
        "Bao phủ cả trường hợp chuẩn và trường hợp biên. "
        "Chỉ trả về đúng 1 khối mã ```python ... ``` cho tệp test_solution.py."
    )
    if state.get("fault_source") == "test" and state.get("tests"):
        user_prompt = (
            f"Đặc tả:\n{state['plan']}\n\n"
            f"Tệp test cũ bị lỗi:\n```python\n{state['tests']}\n```\n\n"
            f"Chỉ thị sửa test từ Debugger:\n{state['fix_instruction']}"
        )
    else:
        user_prompt = (
            f"Đặc tả:\n{state['plan']}\n\n"
            f"Mã nguồn solution.py:\n```python\n{state['code']}\n```"
        )
    tests = extract_code(call_llm(sys_prompt, user_prompt))
    return {"tests": tests}


def sandbox_node(state: AgentState):
    next_iter = state["iteration"] + 1
    print(f"\n--- [4] SANDBOX: Đang thực thi pytest (Lần {next_iter}/{state['max_retries']}) ---")
    with tempfile.TemporaryDirectory() as tmp_dir:
        with open(os.path.join(tmp_dir, "solution.py"), "w", encoding="utf-8") as f:
            f.write(state["code"])
        with open(os.path.join(tmp_dir, "test_solution.py"), "w", encoding="utf-8") as f:
            f.write(state["tests"])

        try:
            result = subprocess.run(
                [sys.executable, "-m", "pytest", "-q", "--tb=short"],
                cwd=tmp_dir,
                capture_output=True,
                text=True,
                timeout=10,
            )
            passed = result.returncode == 0
            output = (result.stdout + "\n" + result.stderr).strip()
        except subprocess.TimeoutExpired:
            passed = False
            output = "TimeoutError: Mã nguồn chạy quá 10 giây (nghi ngờ vòng lặp vô hạn)."

    print("Trạng thái:", "ĐẠT (PASS)" if passed else "LỖI (FAIL)")
    if not passed:
        print("Log lỗi:\n", output[-600:])

    history = state["error_history"] + ([] if passed else [output[-1000:]])
    return {
        "passed": passed,
        "test_output": output,
        "error_history": history,
        "iteration": next_iter,
    }


def debugger_node(state: AgentState):
    print("\n--- [5] DEBUGGER AGENT: Đang phân tích nguyên nhân gốc ---")
    sys_prompt = (
        "Bạn là Debugger chuyên phân tích stack trace Python. "
        "Xác định nguyên nhân lỗi nằm ở mã nguồn (`code`) hay do tệp kiểm thử viết sai (`test`). "
        'Bắt buộc trả về đúng định dạng JSON: {"fault_source": "code" hoặc "test", "fix_instruction": "hướng dẫn sửa cụ thể"}'
    )
    user_prompt = (
        f"Đặc tả:\n{state['plan']}\n\n"
        f"solution.py:\n```python\n{state['code']}\n```\n\n"
        f"test_solution.py:\n```python\n{state['tests']}\n```\n\n"
        f"Log lỗi mới nhất:\n{state['test_output'][-1500:]}\n\n"
        f"Số lần lỗi trước đó: {len(state['error_history'])}"
    )
    raw = call_llm(sys_prompt, user_prompt)
    match = re.search(r"\{.*\}", raw, re.DOTALL)
    try:
        parsed = json.loads(match.group(0)) if match else {}
    except json.JSONDecodeError:
        parsed = {}

    fault_source = parsed.get("fault_source", "code")
    if fault_source not in ("code", "test"):
        fault_source = "code"
    fix_instruction = parsed.get("fix_instruction", raw)
    print(f"Chẩn đoán lỗi ở: {fault_source} | Hướng sửa: {fix_instruction[:200]}...")
    return {"fault_source": fault_source, "fix_instruction": fix_instruction}


# 4. Các hàm điều kiện rẽ nhánh
def route_after_coder(state: AgentState):
    # Chỉ gọi Tester ở vòng đầu; các vòng vá code sau chạy thẳng vào Sandbox để tiết kiệm API
    return "sandbox" if state.get("tests") else "tester"


def route_after_sandbox(state: AgentState):
    if state["passed"] or state["iteration"] >= state["max_retries"]:
        return "end"
    return "debugger"


def route_after_debugger(state: AgentState):
    return "tester" if state["fault_source"] == "test" else "coder"


# 5. Lắp ráp đồ thị LangGraph
workflow = StateGraph(AgentState)
workflow.add_node("planner", planner_node)
workflow.add_node("coder", coder_node)
workflow.add_node("tester", tester_node)
workflow.add_node("sandbox", sandbox_node)
workflow.add_node("debugger", debugger_node)

workflow.set_entry_point("planner")
workflow.add_edge("planner", "coder")
workflow.add_conditional_edges(
    "coder", route_after_coder, {"tester": "tester", "sandbox": "sandbox"}
)
workflow.add_edge("tester", "sandbox")
workflow.add_conditional_edges(
    "sandbox", route_after_sandbox, {"end": END, "debugger": "debugger"}
)
workflow.add_conditional_edges(
    "debugger", route_after_debugger, {"coder": "coder", "tester": "tester"}
)

app = workflow.compile()

# 6. Chạy thử nghiệm
if __name__ == "__main__":
    task = (
        "Viết hàm `parse_cron_field(expr: str, min_val: int, max_val: int) -> list[int]` "
        "phân tích một trường trong biểu thức cron hỗ trợ: `*`, số đơn, dải `a-b`, bước nhảy `*/n` hoặc `a-b/n`, "
        "và danh sách cách nhau bởi dấu phẩy. Trả về danh sách số nguyên đã sắp xếp không trùng lặp; "
        "ném `ValueError` nếu cú pháp sai hoặc vượt ngoài khoảng [min_val, max_val]."
    )

    initial_state: AgentState = {
        "requirement": task,
        "plan": "",
        "code": "",
        "tests": "",
        "test_output": "",
        "passed": False,
        "fault_source": "",
        "fix_instruction": "",
        "error_history": [],
        "iteration": 0,
        "max_retries": 3,
    }

    final_state = app.invoke(initial_state)

    print("\n================ KẾT QUẢ CUỐI CÙNG ================")
    print("Vượt qua kiểm thử:", final_state["passed"])
    print("Tổng số vòng chạy:", final_state["iteration"])
    print("\n--- MÃ NGUỒN CUỐI CÙNG (solution.py) ---\n")
    print(final_state["code"])