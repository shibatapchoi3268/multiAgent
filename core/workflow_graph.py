import asyncio
import concurrent.futures
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any, Literal, TypedDict

from langgraph.graph import END, StateGraph

from core.llm import invoke_llm, llm_role

os.makedirs(r"D:\temp", exist_ok=True)


class _MissionOptional(TypedDict, total=False):
    preferred_test_cmd: str
    read_full_project: bool
    auto_open_vscode: bool
    vscode_visual_mode: str
    enable_ruff_check: bool
    enable_coverage: bool
    min_coverage: float


class MissionState(_MissionOptional):
    goal: str
    project_dir: str
    project_brief: str
    user_goal: str
    # Ngữ cảnh tích lũy giữa các tác nhân
    observations: list[dict[str, str]]
    last_error_sig: str
    repeated_error_count: int
    last_test_passed: bool | None
    last_test_output: str
    # Độ phủ kiểm thử (pytest-cov) & Phân tích tĩnh (Ruff)
    coverage_percent: float | None
    coverage_report: str
    last_ruff_passed: bool | None
    last_ruff_output: str
    ruff_issue_count: int
    ruff_checked_after_last_edit: bool
    # Giao dịch & tệp đã sửa
    tx_ids: list[str]
    touched_files: list[dict[str, Any]]
    # Điều phối vòng lặp
    next_agent: Literal["web_research", "multi_file_edit", "run_tests", "quality_check", "finish"]
    current_instruction: str
    supervisor_reason: str
    step_count: int
    max_steps: int
    fix_attempts: int
    max_fix_attempts: int
    auto_rollback_on_fail: bool
    final_summary: str


SUPERVISOR_PROMPT = """Bạn là Tác nhân Giám sát (Multi-Agent Supervisor) điều phối các tác nhân chuyên biệt để hoàn thành mục tiêu lập trình end-to-end.

Các tác nhân khả dụng:
1. "web_research": Tra cứu tài liệu thư viện, mã lỗi (traceback), cách sửa lỗi trên internet.
2. "multi_file_edit": Đọc toàn bộ dự án và sửa/thêm/xóa mã nguồn đa tệp (kể cả sửa lỗi lint Ruff hoặc bổ sung test tăng coverage).
3. "run_tests": Chạy kiểm thử tự động (pytest + đo độ phủ pytest-cov) trong thư mục dự án.
4. "quality_check": Chạy phân tích tĩnh mã nguồn bằng Ruff (ruff check) để phát hiện lỗi tiềm ẩn, import thừa, sai chuẩn PEP8.
5. "finish": Kết thúc khi đã đạt mục tiêu (pytest PASS, Ruff sạch và đạt ngưỡng coverage nếu có yêu cầu) hoặc không thể tự khắc phục thêm.

Trả về DUY NHẤT một JSON hợp lệ:
{
  "next_agent": "web_research | multi_file_edit | run_tests | quality_check | finish",
  "instruction": "Chỉ dẫn cụ thể cho tác nhân tiếp theo (hoặc câu lệnh pytest nếu chọn run_tests; hoặc báo cáo tóm tắt nếu chọn finish)",
  "reason": "Giải thích 1 câu lý do chọn bước này"
}

Quy tắc điều phối:
- Nếu chưa rõ lỗi thư viện/API mới -> gọi "web_research" trước, sau đó truyền kết quả sang "multi_file_edit".
- Sau mỗi lần "multi_file_edit" thành công -> BẮT BUỘC gọi "run_tests" để kiểm chứng.
- Nếu "run_tests" thất bại -> phân tích traceback, gọi "web_research" (nếu lỗi lạ/lặp lại) hoặc "multi_file_edit" để sửa tiếp.
- Nếu "run_tests" đã PASS nhưng chưa kiểm tra Ruff sau lần sửa gần nhất -> gọi "quality_check".
- Nếu "quality_check" báo còn lỗi Ruff và vẫn còn lượt sửa -> gọi "multi_file_edit" để sửa sạch lỗi Ruff (sau đó chạy lại "run_tests").
- Nếu đặt ngưỡng min_coverage > 0 và độ phủ hiện tại thấp hơn ngưỡng (còn lượt sửa) -> gọi "multi_file_edit" bổ sung unit test cho các dòng chưa phủ.
- Khi pytest PASS, Ruff đạt (hoặc không bật) và coverage đạt -> chọn "finish" và tổng kết ngắn gọn."""


def _run_async_safe(coro: Any) -> Any:
    def _worker():
        if sys.platform == "win32":
            asyncio.set_event_loop_policy(asyncio.WindowsProactorEventLoopPolicy())
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
        try:
            return loop.run_until_complete(coro)
        finally:
            loop.close()

    with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
        return pool.submit(_worker).result()


def _extract_json(raw: str) -> dict[str, Any]:
    s, e = raw.find("{"), raw.rfind("}")
    if s == -1 or e <= s:
        return {"next_agent": "finish", "instruction": raw[:500], "reason": "Không đọc được JSON điều phối."}
    return json.loads(raw[s : e + 1])


def _extract_coverage_info(output: str) -> tuple[float | None, str]:
    """Trích xuất phần trăm độ phủ TOTAL và bảng chi tiết từ output của pytest-cov."""
    m_total = re.search(
        r"(?m)^TOTAL\s+\d+\s+\d+(?:\s+\d+\s+\d+)?\s+(\d+(?:\.\d+)?)%",
        output,
    )
    pct = float(m_total.group(1)) if m_total else None

    lines = output.splitlines()
    start_idx = -1
    end_idx = -1
    for i, line in enumerate(lines):
        if start_idx == -1 and re.match(r"^Name\s+Stmts\s+Miss\s+", line.strip()):
            start_idx = i
        if start_idx != -1 and line.strip().startswith("TOTAL"):
            end_idx = i
            break

    table = "\n".join(lines[start_idx : end_idx + 1]).strip() if (start_idx != -1 and end_idx >= start_idx) else ""
    return pct, table


def _run_safe_tests(
    project_dir: str,
    test_cmd: str = "",
    fallback_cmd: str = "",
    enable_coverage: bool = True,
) -> dict[str, Any]:
    """Chạy kiểm thử theo whitelist an toàn, tự động tích hợp pytest-cov nếu đã cài đặt."""
    allowed_prefixes = ("pytest", "python -m pytest", "python -m unittest")
    cmd_text = (test_cmd or "").strip()
    if not cmd_text or not cmd_text.lower().startswith(allowed_prefixes):
        fb = (fallback_cmd or "").strip()
        cmd_text = fb if (fb and fb.lower().startswith(allowed_prefixes)) else ""

    is_pytest = True
    if not cmd_text:
        cmd_args = [sys.executable, "-m", "pytest", "-q"]
    else:
        parts = cmd_text.split()
        if parts[0].lower() == "pytest":
            cmd_args = [sys.executable, "-m", "pytest", *parts[1:]]
        elif parts[0].lower() == "python":
            cmd_args = [sys.executable, *parts[1:]]
            is_pytest = "pytest" in [p.lower() for p in parts]
        else:
            cmd_args = [sys.executable, "-m", "pytest", "-q"]

    cov_installed = importlib.util.find_spec("pytest_cov") is not None
    cov_used = False
    if enable_coverage and is_pytest and cov_installed:
        if not any(arg.startswith("--cov") for arg in cmd_args):
            cmd_args.extend(["--cov=.", "--cov-report=term-missing"])
        cov_used = True

    run_env = os.environ.copy()
    if cov_used:
        run_env["COVERAGE_FILE"] = str(Path(r"D:\temp") / f".coverage_{os.getpid()}")

    try:
        proc = subprocess.run(
            cmd_args,
            cwd=str(Path(project_dir).resolve()),
            capture_output=True,
            text=True,
            timeout=90,
            encoding="utf-8",
            errors="replace",
            env=run_env,
        )
        combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        cov_pct, cov_table = _extract_coverage_info(combined) if cov_used else (None, "")
        if enable_coverage and is_pytest and not cov_installed:
            cov_table = "⚠️ Chưa cài đặt `pytest-cov` (chạy `pip install pytest-cov` để đo độ phủ kiểm thử)."

        return {
            "passed": proc.returncode == 0,
            "exit_code": proc.returncode,
            "cmd": " ".join(cmd_args),
            "output": combined[-3500:] if combined else "(Không có output)",
            "coverage_percent": cov_pct,
            "coverage_report": cov_table,
        }
    except subprocess.TimeoutExpired:
        return {
            "passed": False,
            "exit_code": -1,
            "cmd": " ".join(cmd_args),
            "output": "TIMEOUT: Quá 90 giây khi chạy kiểm thử.",
            "coverage_percent": None,
            "coverage_report": "",
        }
    except Exception as exc:
        return {
            "passed": False,
            "exit_code": -1,
            "cmd": " ".join(cmd_args),
            "output": f"Lỗi chạy kiểm thử: {exc}",
            "coverage_percent": None,
            "coverage_report": "",
        }


def _run_ruff_check(project_dir: str) -> dict[str, Any]:
    """Chạy phân tích tĩnh Ruff trên thư mục dự án (hỗ trợ cả python -m ruff lẫn ruff CLI)."""
    if importlib.util.find_spec("ruff") is not None:
        base_cmd = [sys.executable, "-m", "ruff"]
    else:
        ruff_bin = shutil.which("ruff")
        if not ruff_bin:
            return {
                "available": False,
                "passed": None,
                "issue_count": 0,
                "output": "⚠️ Chưa cài đặt `ruff` (chạy `pip install ruff` để bật phân tích tĩnh).",
            }
        base_cmd = [ruff_bin]

    cmd = [*base_cmd, "check", ".", "--output-format=concise"]
    try:
        proc = subprocess.run(
            cmd,
            cwd=str(Path(project_dir).resolve()),
            capture_output=True,
            text=True,
            timeout=60,
            encoding="utf-8",
            errors="replace",
        )
        # Fallback nếu phiên bản ruff cũ không hỗ trợ --output-format=concise
        if proc.returncode == 2 and "output-format" in (proc.stderr or "").lower():
            proc = subprocess.run(
                [*base_cmd, "check", "."],
                cwd=str(Path(project_dir).resolve()),
                capture_output=True,
                text=True,
                timeout=60,
                encoding="utf-8",
                errors="replace",
            )

        combined = ((proc.stdout or "") + "\n" + (proc.stderr or "")).strip()
        passed = proc.returncode == 0
        issue_count = 0
        if not passed:
            m_found = re.search(r"Found\s+(\d+)\s+error", combined, re.IGNORECASE)
            if m_found:
                issue_count = int(m_found.group(1))
            else:
                issue_count = sum(1 for ln in combined.splitlines() if re.match(r"^.+?:\d+:\d+:", ln))

        return {
            "available": True,
            "passed": passed,
            "issue_count": issue_count,
            "output": combined[-3000:] if combined else "All checks passed!",
        }
    except subprocess.TimeoutExpired:
        return {
            "available": True,
            "passed": False,
            "issue_count": 1,
            "output": "TIMEOUT: Quá 60 giây khi chạy ruff check.",
        }
    except Exception as exc:
        return {
            "available": False,
            "passed": None,
            "issue_count": 0,
            "output": f"Lỗi khi chạy Ruff: {exc}",
        }


def build_autonomous_workflow(
    multi_editor: Any,
    web_research_cls: Any = None,
    app_control_cls: Any = None,
):
    """Dựng LangGraph xâu chuỗi đa tác nhân tự chủ (Web -> Edit -> Test+Cov -> Ruff -> Loop)."""

    def supervisor_node(state: MissionState) -> dict[str, Any]:
        enable_ruff = bool(state.get("enable_ruff_check", True))
        min_cov = float(state.get("min_coverage", 0.0) or 0.0)
        cov_pct = state.get("coverage_percent")

        # Chốt chặn cứng 1: Giới hạn tổng số bước
        if state["step_count"] >= state["max_steps"]:
            return {
                "next_agent": "finish",
                "supervisor_reason": f"Đã đạt giới hạn tối đa {state['max_steps']} bước.",
                "final_summary": "Dừng tự động do đạt giới hạn số bước thực thi.",
            }

        # Chốt chặn cứng 2: Hết lượt sửa và bước kiểm tra mới nhất vẫn thất bại
        if state["fix_attempts"] >= state["max_fix_attempts"]:
            if state["last_test_passed"] is False:
                return {
                    "next_agent": "finish",
                    "supervisor_reason": f"Đã sửa và thử lại {state['fix_attempts']} lần nhưng kiểm thử vẫn thất bại.",
                    "final_summary": (
                        f"Đã thử sửa {state['fix_attempts']} vòng nhưng chưa vượt qua kiểm thử.\n\n"
                        f"Lỗi cuối:\n```\n{state['last_test_output'][-1500:]}\n```"
                    ),
                }
            if state["last_test_passed"] is True and enable_ruff and state.get("last_ruff_passed") is False:
                return {
                    "next_agent": "finish",
                    "supervisor_reason": (
                        f"Pytest đã PASS nhưng đã hết {state['fix_attempts']} vòng sửa "
                        f"(còn {state.get('ruff_issue_count', 0)} cảnh báo Ruff)."
                    ),
                    "final_summary": (
                        f"Toàn bộ kiểm thử Pytest đã PASS"
                        + (f" (Coverage: {cov_pct:.0f}%)" if cov_pct is not None else "")
                        + f", tuy nhiên vẫn còn {state.get('ruff_issue_count', 0)} cảnh báo tĩnh từ Ruff."
                    ),
                }

        # Cổng chất lượng tự động: Pytest vừa PASS -> bắt buộc chạy Ruff trước khi kết thúc
        if (
            state["last_test_passed"] is True
            and enable_ruff
            and not state.get("ruff_checked_after_last_edit", False)
        ):
            return {
                "next_agent": "quality_check",
                "current_instruction": "ruff check .",
                "supervisor_reason": "Pytest đã PASS — tiến hành kiểm tra phân tích tĩnh mã nguồn bằng Ruff.",
                "step_count": state["step_count"] + 1,
            }

        obs_text = "\n\n".join(
            f"[{i + 1}. {o['agent']}] {o['summary']}"
            for i, o in enumerate(state["observations"][-6:])
        ) or "(Chưa có bước nào được thực hiện)"

        cov_status = f"{cov_pct:.1f}%" if cov_pct is not None else "Chưa đo"
        ruff_status = (
            "PASS (0 lỗi)"
            if state.get("last_ruff_passed") is True
            else (
                f"FAIL ({state.get('ruff_issue_count', 0)} lỗi)"
                if state.get("last_ruff_passed") is False
                else "Chưa kiểm tra"
            )
        )

        prompt = (
            f"MỤC TIÊU NGƯỜI DÙNG:\n{state['goal']}\n\n"
            f"HỒ SƠ DỰ ÁN:\n{state['project_brief'][:1500]}\n\n"
            f"TRẠNG THÁI HIỆN TẠI:\n"
            f"- Bước đã chạy: {state['step_count']}/{state['max_steps']}\n"
            f"- Số lần đã sửa code: {state['fix_attempts']}/{state['max_fix_attempts']}\n"
            f"- Kết quả Pytest gần nhất: {state['last_test_passed']}\n"
            f"- Độ phủ kiểm thử (Coverage): {cov_status} (Ngưỡng yêu cầu: {min_cov:.0f}%)\n"
            f"- Phân tích tĩnh Ruff: {ruff_status} (Bật kiểm tra: {enable_ruff})\n"
            f"- Số lần lặp cùng một lỗi: {state['repeated_error_count']}\n\n"
            f"NHẬT KÝ QUAN SÁT TỪ CÁC TÁC NHÂN TRƯỚC:\n{obs_text}"
        )

        with llm_role("chat"):
            raw = invoke_llm(SUPERVISOR_PROMPT, prompt)
        decision = _extract_json(raw)

        next_ag = decision.get("next_agent", "finish")
        if next_ag not in {"web_research", "multi_file_edit", "run_tests", "quality_check", "finish"}:
            next_ag = "finish"

        if next_ag == "web_research" and web_research_cls is None:
            next_ag = "multi_file_edit"
        if next_ag == "quality_check" and not enable_ruff:
            next_ag = "finish"

        updates: dict[str, Any] = {
            "next_agent": next_ag,
            "current_instruction": str(decision.get("instruction") or state["goal"]).strip(),
            "supervisor_reason": str(decision.get("reason") or "").strip(),
            "step_count": state["step_count"] + 1,
        }
        if next_ag == "finish":
            updates["final_summary"] = updates["current_instruction"]
        return updates

    def web_research_node(state: MissionState) -> dict[str, Any]:
        query = state["current_instruction"]
        try:
            report, _shots = _run_async_safe(
                web_research_cls.research(
                    query=query,
                    search_type="web",
                    max_sources=3,
                    max_screenshots=0,
                )
            )
            obs = {"agent": "WebResearchAgent", "summary": f"Truy vấn: {query}\nKết quả:\n{report[:2000]}"}
        except Exception as exc:
            obs = {"agent": "WebResearchAgent", "summary": f"Lỗi tra cứu web: {exc}"}
        return {"observations": [*state["observations"], obs]}

    def multi_file_edit_node(state: MissionState) -> dict[str, Any]:
        sections = [state["current_instruction"]]

        if state.get("last_test_passed") is False and state.get("last_test_output"):
            sections.append(
                f"--- KẾT QUẢ PYTEST THẤT BẠI CẦN KHẮC PHỤC ---\n{state['last_test_output'][-2200:]}"
            )
        if state.get("last_ruff_passed") is False and state.get("last_ruff_output"):
            sections.append(
                f"--- LỖI PHÂN TÍCH TĨNH RUFF CẦN SỬA SẠCH ---\n{state['last_ruff_output'][-2000:]}"
            )
        min_cov = float(state.get("min_coverage", 0.0) or 0.0)
        cov_pct = state.get("coverage_percent")
        if min_cov > 0 and cov_pct is not None and cov_pct < min_cov and state.get("coverage_report"):
            sections.append(
                f"--- BÁO CÁO ĐỘ PHỦ CHƯA ĐẠT ({cov_pct:.1f}% < {min_cov:.0f}%) ---\n"
                f"{state['coverage_report']}"
            )

        recent_context = "\n\n".join(
            f"[{o['agent']}]\n{o['summary']}" for o in state["observations"][-3:]
        )
        if recent_context:
            sections.append(f"--- THÔNG TIN TỪ CÁC TÁC NHÂN TRƯỚC ---\n{recent_context}")

        full_instruction = "\n\n".join(sections)

        res = multi_editor.edit_multi_files(
            root_dir=state["project_dir"],
            instruction=full_instruction,
            dry_run=False,
            max_retries=2,
            read_full_project=bool(state.get("read_full_project", True)),
            user_goal=state["user_goal"],
        )

        new_tx_ids = list(state["tx_ids"])
        new_touched = list(state["touched_files"])
        updates: dict[str, Any] = {
            "tx_ids": new_tx_ids,
            "touched_files": new_touched,
            "fix_attempts": state["fix_attempts"] + 1,
        }

        if res.get("ok"):
            if res.get("tx_id"):
                new_tx_ids.append(res["tx_id"])
            new_touched.extend(res.get("file_details") or [])
            clean_summary = str(res.get("summary", "")).replace("\n", " | ")
            obs = {
                "agent": "MultiFileEditorAgent",
                "summary": f"Thành công (tx: {res.get('tx_id')}). {clean_summary}",
            }
            # Đặt lại trạng thái kiểm chứng để buộc chạy lại Pytest & Ruff sau bản vá mới
            updates["last_test_passed"] = None
            updates["last_ruff_passed"] = None
            updates["ruff_checked_after_last_edit"] = False
        else:
            clean_err = str(res.get("summary", "")).replace("\n", " | ")
            obs = {
                "agent": "MultiFileEditorAgent",
                "summary": f"Thất bại: {clean_err}",
            }

        updates["observations"] = [*state["observations"], obs]
        return updates

    def run_tests_node(state: MissionState) -> dict[str, Any]:
        test_res = _run_safe_tests(
            state["project_dir"],
            state["current_instruction"],
            fallback_cmd=str(state.get("preferred_test_cmd", "")),
            enable_coverage=bool(state.get("enable_coverage", True)),
        )
        passed = bool(test_res["passed"])
        out = test_res["output"]
        cov_pct = test_res.get("coverage_percent")
        cov_report = str(test_res.get("coverage_report") or "")

        err_sig = "\n".join(out.splitlines()[-3:]).strip() if not passed else ""
        repeated = (
            state["repeated_error_count"] + 1
            if (not passed and err_sig and err_sig == state["last_error_sig"])
            else 0
        )

        status_lbl = "PASS" if passed else f"FAIL (exit={test_res['exit_code']})"
        cov_badge = f" | Coverage: {cov_pct:.0f}%" if cov_pct is not None else ""
        obs = {
            "agent": "TestRunner(Pytest+Cov)",
            "summary": f"Lệnh: `{test_res['cmd']}` -> {status_lbl}{cov_badge}\n{out[-1800:]}",
        }
        return {
            "observations": [*state["observations"], obs],
            "last_test_passed": passed,
            "last_test_output": out,
            "last_error_sig": err_sig,
            "repeated_error_count": repeated,
            "coverage_percent": cov_pct,
            "coverage_report": cov_report,
        }

    def quality_check_node(state: MissionState) -> dict[str, Any]:
        ruff_res = _run_ruff_check(state["project_dir"])
        passed = ruff_res.get("passed")
        issue_count = int(ruff_res.get("issue_count", 0))
        out = str(ruff_res.get("output") or "")

        if not ruff_res.get("available"):
            headline = out
        elif passed:
            headline = "Ruff Clean — 0 lỗi phân tích tĩnh (PEP8/Lint đạt chuẩn)."
        else:
            headline = f"Ruff phát hiện {issue_count} cảnh báo/lỗi tĩnh cần khắc phục:\n{out}"

        obs = {
            "agent": "QualityAgent(Ruff)",
            "summary": headline,
        }
        return {
            "observations": [*state["observations"], obs],
            "last_ruff_passed": passed,
            "last_ruff_output": out,
            "ruff_issue_count": issue_count,
            "ruff_checked_after_last_edit": True,
        }

    def finalize_node(state: MissionState) -> dict[str, Any]:
        extra_notes: list[str] = []

        if state["auto_rollback_on_fail"] and state["last_test_passed"] is False and state["tx_ids"]:
            for tx_id in reversed(state["tx_ids"]):
                rb = multi_editor.rollback(tx_id)
                extra_notes.append(f"↩️ Tự động hoàn tác `{tx_id}`: {rb.get('summary', '')}")
        elif (
            app_control_cls is not None
            and state["touched_files"]
            and bool(state.get("auto_open_vscode", True))
        ):
            show_diff = str(state.get("vscode_visual_mode", "diff")) == "diff"
            shown = set()
            for item in reversed(state["touched_files"]):
                abs_p = item.get("abs_path")
                if abs_p and abs_p not in shown:
                    shown.add(abs_p)
                    try:
                        app_control_cls.reveal_edit_in_vscode(
                            file_path=abs_p,
                            line=item.get("first_line", 1),
                            backup_path=item.get("backup_path"),
                            show_diff=show_diff and (not item.get("is_new", False)),
                            focus=True,
                        )
                    except Exception:
                        pass
                if len(shown) >= 4:
                    break
            if shown:
                extra_notes.append(f"🎯 Đã mở VS Code hiển thị thay đổi cho {len(shown)} tệp.")

        # Tổng hợp ngắn chỉ số chất lượng ở cuối báo cáo
        cov_pct = state.get("coverage_percent")
        if cov_pct is not None:
            extra_notes.append(f"📊 Độ phủ kiểm thử (pytest-cov): **{cov_pct:.0f}%**")
        if state.get("last_ruff_passed") is True:
            extra_notes.append("✨ Phân tích tĩnh (Ruff): **Sạch (0 lỗi)**")
        elif state.get("last_ruff_passed") is False:
            extra_notes.append(
                f"⚠️ Phân tích tĩnh (Ruff): Còn **{state.get('ruff_issue_count', 0)}** cảnh báo."
            )

        summary = state.get("final_summary") or "Hoàn tất quy trình tự chủ."
        if extra_notes:
            summary = summary + "\n\n" + "\n".join(extra_notes)
        return {"final_summary": summary}

    graph = StateGraph(MissionState)
    graph.add_node("supervisor", supervisor_node)
    graph.add_node("web_research", web_research_node)
    graph.add_node("multi_file_edit", multi_file_edit_node)
    graph.add_node("run_tests", run_tests_node)
    graph.add_node("quality_check", quality_check_node)
    graph.add_node("finalize", finalize_node)

    graph.set_entry_point("supervisor")
    graph.add_conditional_edges(
        "supervisor",
        lambda s: s["next_agent"],
        {
            "web_research": "web_research",
            "multi_file_edit": "multi_file_edit",
            "run_tests": "run_tests",
            "quality_check": "quality_check",
            "finish": "finalize",
        },
    )
    graph.add_edge("web_research", "supervisor")
    graph.add_edge("multi_file_edit", "supervisor")
    graph.add_edge("run_tests", "supervisor")
    graph.add_edge("quality_check", "supervisor")
    graph.add_edge("finalize", END)

    return graph.compile()