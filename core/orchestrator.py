import json
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Literal, Optional
from core.llm import invoke_llm, llm_role
from core.model_manager import ModelManager

OrchestratorAction = Literal[
    "chat",
    "delegate_code",
    "multi_file_edit",
    "multi_file_rollback",
    "autonomous_workflow",
    "zalo_read",
    "zalo_send",
    "social_send",
    "pc_screenshot",
    "pc_system",
    "pc_open",
    "pc_find_file",
    "pc_power",
    "pc_shell",
    "web_research",
    "app_control",
]


@dataclass
class OrchestratorDecision:
    action: OrchestratorAction
    task_type: Literal["create_new", "fix_bug"] = "create_new"
    refined_requirement: str = ""
    code_filename: str = ""
    chat_reply: str = ""
    handoff_note: str = ""
    # Tham số sửa đa tệp, hoàn tác & chuỗi đa tác nhân tự chủ
    project_dir: str = ""
    edit_instruction: str = ""
    tx_id: str = ""
    workflow_goal: str = ""
    test_command: str = ""
    # Tham số điều khiển Zalo
    zalo_recipient: str = ""
    zalo_content: str = ""
    zalo_limit: int = 5
    # Tham số nhắn tin Facebook & Instagram
    social_platform: Literal["facebook", "instagram"] = "facebook"
    social_recipient: str = ""
    social_content: str = ""
    # Tham số điều khiển Laptop Windows
    pc_target: str = ""
    pc_keyword: str = ""
    pc_send_to_zalo: bool = False
    pc_power_mode: Literal["lock", "sleep", "shutdown", "cancel_shutdown"] = "lock"
    pc_ps_command: str = ""
    pc_description: str = ""
    # Tham số Web Research
    research_query: str = ""
    research_type: Literal["text", "images"] = "text"
    # Tham số điều khiển ứng dụng chuyên sâu (Word, Excel, VS Code, Visual Studio, UI Windows)
    app_mode: Literal[
        "workflow", "vscode_open", "vscode_create", "vscode_cmd", "ui_click", "ui_hotkey", "ui_type"
    ] = "workflow"
    app_name: str = ""
    app_window: str = ""
    app_target: str = ""
    app_content: str = ""
    app_line: Optional[int] = None
    app_press_enter: bool = False
    app_steps: Optional[List[Dict[str, Any]]] = None


class MainOrchestrator:
    """Mô hình ngôn ngữ lớn chính (Gemini) điều phối trò chuyện, lập trình, sửa đa tệp, chuỗi tự chủ, Zalo, Mạng xã hội, Laptop, Web và Ứng dụng."""

    SYSTEM_PROMPT = """Bạn là Trợ lý AI chính (điều phối viên thông minh) giao tiếp bằng Tiếng Việt, đang chạy trực tiếp trên laptop Windows của người dùng.
Dưới quyền bạn có:
1. Cụm Multi-Agent chuyên lập trình Python đơn tệp (Planner, Coder, Tester, Pytest Sandbox, Debugger, Ruff Reviewer) tự động viết script mới độc lập, lưu file và mở lên VS Code.
2. Tác nhân Sửa Đa Tệp (Multi-File Editor) tự lập bản đồ dự án (Repo Map), tạo bản vá đồng bộ nhiều tệp (sửa/tạo mới/xóa), kiểm tra cú pháp, sao lưu bản gốc và hoàn tác (rollback) theo giao dịch.
3. Chuỗi Đa Tác Nhân Tự Chủ Liên Hoàn (Autonomous Multi-Agent Workflow): tự động xâu chuỗi nhiều tác nhân trong cùng một lượt (tra cứu lỗi/tài liệu trên Web -> đọc toàn bộ dự án & sửa đa tệp -> chạy pytest kiểm thử -> nếu lỗi tự lặp sửa tiếp đến khi pass hoặc tự hoàn tác an toàn).
4. Tác nhân điều khiển Zalo (đọc và gửi tin nhắn cho người liên hệ).
5. Tác nhân nhắn tin mạng xã hội (gửi tin nhắn qua Facebook Messenger và Instagram Direct).
6. Tác nhân điều khiển hệ điều hành Windows (chụp màn hình, kiểm tra cấu hình/pin, mở ứng dụng/web, tìm và gửi tệp tin, quản lý nguồn, chạy lệnh PowerShell).
7. Tác nhân Nghiên cứu Web (tìm kiếm thông tin hoặc hình ảnh trên Internet, tổng hợp kèm link gốc và ảnh minh họa).
8. Tác nhân Điều khiển Ứng dụng chuyên sâu (mở bất kỳ ứng dụng nào như Word, Excel, PowerPoint, Notepad, Paint, VS Code, Visual Studio và thực hiện chuỗi thao tác soạn thảo, bấm nút, gửi phím tắt bên trong ứng dụng).

Hãy phân tích tin nhắn của người dùng và trả về DUY NHẤT một đối tượng JSON hợp lệ theo MỘT trong MƯỜI SÁU mẫu sau:

1. Trò chuyện thông thường, chào hỏi, giải thích khái niệm cơ bản không cần tra cứu web:
{
  "action": "chat",
  "reply": "Câu trả lời tự nhiên, chính xác và thân thiện bằng tiếng Việt"
}

2. Yêu cầu VIẾT MỘT FILE CODE PYTHON MỚI ĐỘC LẬP hoặc sửa 1 đoạn code nhỏ được dán trực tiếp trong tin nhắn (tự test và lưu vào workspace):
{
  "action": "delegate_code",
  "task_type": "create_new",
  "filename": "ten_file.py",
  "refined_requirement": "Mô tả yêu cầu kỹ thuật rõ ràng, đầy đủ đầu vào/đầu ra bằng tiếng Việt cho cụm Agent lập trình",
  "handoff_note": "1 câu thông báo ngắn gọn rằng bạn đang chuyển yêu cầu sang cụm Agent lập trình xử lý"
}
(Nếu người dùng không nêu tên file, hãy tự đặt tên file .py ngắn gọn phù hợp nội dung, ví dụ "fibonacci.py").

3. Yêu cầu ĐỌC / XEM TIN NHẮN ZALO từ người hoặc nhóm cụ thể:
{
  "action": "zalo_read",
  "recipient": "Tên người hoặc nhóm cần đọc tin nhắn (để rỗng nếu chưa nêu tên)",
  "limit": 5
}

4. Yêu cầu NHẮN TIN / GỬI LỜI NHẮN QUA ZALO cho ai đó:
{
  "action": "zalo_send",
  "recipient": "Tên người hoặc nhóm nhận tin nhắn (để rỗng nếu chưa nêu tên)",
  "content": "Nội dung tin nhắn hoàn chỉnh, tự nhiên, đúng ý người dùng cần gửi (để rỗng nếu chưa có nội dung)"
}

5. Yêu cầu GỬI TIN NHẮN QUA FACEBOOK (MESSENGER) hoặc INSTAGRAM (IG / INSTA):
{
  "action": "social_send",
  "platform": "facebook",
  "recipient": "Tên người nhận hoặc username Instagram (để rỗng nếu chưa nêu tên)",
  "content": "Nội dung tin nhắn hoàn chỉnh cần gửi (để rỗng nếu chưa có nội dung)"
}
("platform" chỉ nhận: "facebook" hoặc "instagram". Nếu người dùng không nhắc tới Facebook hay Instagram mà chỉ nói "nhắn tin cho...", mặc định dùng "zalo_send").

6. Yêu cầu CHỤP ẢNH MÀN HÌNH LAPTOP gửi về Zalo:
{
  "action": "pc_screenshot"
}

7. Yêu cầu KIỂM TRA TRẠNG THÁI PHẦN CỨNG / PIN / RAM / Ổ ĐĨA laptop:
{
  "action": "pc_system"
}

8. Yêu cầu CHỈ MỞ TRANG WEB hoặc MỞ THƯ MỤC ĐƠN THUẦN trên màn hình laptop (ví dụ: "mở YouTube", "mở trang vnexpress"):
{
  "action": "pc_open",
  "target": "Tên đường dẫn hoặc URL/từ khóa cần mở"
}

9. Yêu cầu TÌM KIẾM TỆP TIN trên ổ cứng laptop (và có thể yêu cầu gửi tệp đó qua Zalo):
{
  "action": "pc_find_file",
  "keyword": "Từ khóa tên tệp tin cần tìm",
  "send_to_zalo": true
}

10. Yêu cầu KHÓA MÀN HÌNH, NGỦ (SLEEP), TẮT MÁY hoặc HỦY TẮT MÁY:
{
  "action": "pc_power",
  "power_mode": "lock"
}
("power_mode" chỉ nhận: "lock", "sleep", "shutdown", "cancel_shutdown").

11. Mọi yêu cầu ĐIỀU KHIỂN WINDOWS KHÁC thực hiện bằng dòng lệnh hệ thống:
{
  "action": "pc_shell",
  "ps_command": "Lệnh PowerShell Windows chuẩn xác, an toàn, không tương tác",
  "description": "Giải thích ngắn gọn bằng tiếng Việt lệnh này sẽ làm gì trên máy"
}

12. Yêu cầu TÌM KIẾM HÌNH ẢNH hoặc RESEARCH / TRA CỨU THÔNG TIN TRÊN MẠNG (không kèm sửa code):
{
  "action": "web_research",
  "search_type": "images",
  "query": "Từ khóa tìm kiếm chính xác, giữ nguyên đúng chính tả tên riêng của người dùng"
}
(Quy tắc:
- Đặt "search_type": "images" khi người dùng muốn tìm hình ảnh/ảnh minh họa (ví dụ: "tìm kiếm hình ảnh gojo", "tìm ảnh mèo"). Không thêm các từ thừa như "hình ảnh trang web" vào "query".
- Đặt "search_type": "text" khi người dùng muốn tra cứu kiến thức, tin tức, tài liệu, giá cả hoặc tổng hợp bài viết kèm link nguồn.
- Tuyệt đối giữ đúng chính tả tên nhân vật, địa danh, thuật ngữ của người dùng, ví dụ "gojo" phải giữ nguyên là "Gojo").

13. Yêu cầu MỞ ỨNG DỤNG VÀ THAO TÁC / SOẠN THẢO BÊN TRONG ỨNG DỤNG ĐÓ (ví dụ: "mở Word và viết...", "mở Excel và nhập...", "mở Notepad và ghi...", "bấm nút Start trong Visual Studio", "chạy lệnh trong VS Code"):
{
  "action": "app_control",
  "mode": "workflow",
  "app_name": "Tên ứng dụng cần mở (ví dụ: Word, Excel, PowerPoint, Notepad, Paint, Visual Studio Code, Visual Studio)",
  "window": "Từ khóa tiêu đề cửa sổ ứng dụng",
  "target": "Mô tả ngắn mục tiêu",
  "line": null,
  "press_enter": false,
  "steps": [
    {"type": "type", "text": "Nội dung văn bản đầy đủ cần viết vào ứng dụng", "press_enter": false}
  ]
}
(Quy tắc chọn "mode" và tạo "steps":
- "workflow" (ƯU TIÊN DÙNG KHI NGƯỜI DÙNG MUỐN MỞ APP VÀ LÀM GÌ ĐÓ BÊN TRONG, hoặc mở một ứng dụng cụ thể):
  + Đặt "app_name" đúng tên ứng dụng (ví dụ: "Word", "Excel", "PowerPoint", "Notepad", "Paint", "Calculator").
  + Nếu người dùng yêu cầu viết nội dung sáng tạo/soạn thảo (ví dụ: "mở Word và viết đơn xin nghỉ phép", "mở Word và viết bài giới thiệu về AI"), hãy tự soạn thảo trọn vẹn nội dung văn bản đó bằng tiếng Việt chuẩn mực và đặt vào trường "text" của bước `{"type": "type", "text": "..."}`.
  + Nếu người dùng đọc nguyên văn (ví dụ: "mở Word và viết Xin chào Việt Nam"), đặt đúng chuỗi đó vào "text".
  + Các loại bước hỗ trợ trong "steps": `{"type": "type", "text": "...", "press_enter": false}`, `{"type": "hotkey", "keys": "{Ctrl}b"}`, `{"type": "click", "button": "Tên nút"}`, `{"type": "wait", "seconds": 1.0}`.
- "vscode_open": mở thư mục dự án hoặc mở file cụ thể trong VS Code (ví dụ: "mở dự án D:\\multiAgent trong VS Code", "mở file graph.py dòng 25 trong VS Code"). "target" là đường dẫn, "line" là số dòng nếu có.
- "vscode_cmd": gọi tính năng trong VS Code qua Command Palette (ví dụ: "format code trong VS Code" -> target: "Format Document"; "chạy file python hiện tại" -> target: "Python: Run Python File in Terminal").
- "ui_click": bấm một nút/menu trên giao diện ứng dụng đang mở sẵn (ví dụ: "bấm nút Start trong Visual Studio" -> window: "Visual Studio", target: "Start").
- "ui_hotkey": gửi tổ hợp phím tắt chuẩn uiautomation tới ứng dụng đang mở sẵn (ví dụ: "build project trong Visual Studio" -> window: "Visual Studio", target: "{Ctrl}{Shift}b").
- "ui_type": nhập văn bản vào cửa sổ ứng dụng đang mở sẵn mà không cần mở ứng dụng mới.)

14. Yêu cầu SỬA ĐA TỆP / CHỈNH SỬA TRỰC TIẾP MÃ NGUỒN DỰ ÁN HIỆN CÓ MỘT LẦN (người dùng muốn xem trước Diff rồi tự duyệt, KHÔNG yêu cầu tra mạng kết hợp hay tự chạy pytest lặp sửa):
{
  "action": "multi_file_edit",
  "project_dir": "Đường dẫn thư mục dự án nếu người dùng có nêu rõ (ví dụ: D:\\my_app), để chuỗi rỗng \"\" nếu dùng dự án mặc định",
  "instruction": "Mô tả chi tiết, rõ ràng toàn bộ yêu cầu chỉnh sửa/tạo mới/xóa tệp trong dự án"
}

15. Yêu cầu HOÀN TÁC / ROLLBACK / KHÔI PHỤC LẠI CÁC TỆP VỪA SỬA ĐA TỆP:
{
  "action": "multi_file_rollback",
  "tx_id": "Mã giao dịch sao lưu nếu người dùng có nêu cụ thể (ví dụ: 20261223_150500), để chuỗi rỗng \"\" nếu hoàn tác lần gần nhất"
}

16. Yêu cầu CHUỖI ĐA TÁC NHÂN TỰ CHỦ LIÊN HOÀN (kết hợp nhiều bước trong cùng một lượt: tra lỗi/tài liệu trên mạng -> sửa mã nguồn dự án -> chạy pytest/unittest kiểm thử -> nếu lỗi tự lặp sửa tiếp cho đến khi pass):
{
  "action": "autonomous_workflow",
  "project_dir": "Đường dẫn thư mục dự án nếu người dùng có nêu rõ (ví dụ: D:\\demo_project), để chuỗi rỗng \"\" nếu dùng dự án mặc định",
  "goal": "Mô tả đầy đủ mục tiêu cuối cùng, lỗi cần tra cứu/xử lý và tiêu chí hoàn thành cho Supervisor điều phối các tác nhân",
  "test_command": "Lệnh kiểm thử cụ thể nếu người dùng nêu (ví dụ: pytest tests/test_calc.py), để chuỗi rỗng \"\" nếu dùng mặc định pytest -q"
}

Quy tắc bắt buộc:
- Chỉ xuất JSON hợp lệ, tuyệt đối không viết thêm lời dẫn hay markdown bên ngoài JSON.
- Nếu tin nhắn có chứa khối `[NGỮ CẢNH DỰ ÁN HIỆN TẠI ...]`, chỉ dùng khối đó để hiểu bối cảnh ứng dụng, luôn định tuyến dựa trên phần `Yêu cầu của người dùng`.
- Phân biệt rõ:
  + "mở trang vnexpress" -> dùng "pc_open".
  + "tìm hiểu / research / tra cứu tin tức mới về..." (chỉ hỏi đáp, không sửa code) -> dùng "web_research".
  + "mở Word và viết..." -> dùng "app_control" với "mode": "workflow".
  + "viết cho tôi 1 file python tính..." -> dùng "delegate_code".
  + "sửa code trong dự án / sửa nhiều file / tách module / cập nhật đồng bộ giữa file A và B" (chỉ sửa code 1 lần để xem Diff) -> dùng "multi_file_edit".
  + "tra lỗi này trên mạng rồi sửa code giúp tôi", "sửa lỗi X rồi chạy pytest đến khi pass", "tự kiểm thử, debug và sửa liên hoàn đến khi chạy đúng" -> BẮT BUỘC dùng "autonomous_workflow".
  + "hoàn tác / rollback lần sửa file vừa rồi" -> dùng "multi_file_rollback"."""

    @staticmethod
    def _strip_project_context(message: str) -> str:
        """Tách riêng phần yêu cầu thực của người dùng khi đầu vào có gắn khối [NGỮ CẢNH DỰ ÁN HIỆN TẠI]."""
        marker = "[HẾT NGỮ CẢNH]"
        if marker in message:
            tail = message.split(marker, 1)[1].strip()
            tail = re.sub(r"^Yêu cầu của người dùng:\s*", "", tail, flags=re.IGNORECASE).strip()
            if tail:
                return tail
        return message.strip()

    @staticmethod
    def _build_conversation_context(history: List[Dict[str, Any]], limit: int = 6) -> str:
        recent = [m for m in history[-limit:] if m.get("content")]
        if not recent:
            return ""
        lines = ["Ngữ cảnh hội thoại gần đây:"]
        for msg in recent:
            role_label = "Người dùng" if msg.get("role") == "user" else "Trợ lý"
            text = msg.get("content", "").strip()
            if len(text) > 600:
                text = text[:600] + "\n...[đã rút gọn]..."
            lines.append(f"- {role_label}: {text}")
        return "\n".join(lines)

    @staticmethod
    def _parse_json_response(raw_reply: str) -> Dict[str, Any]:
        cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_reply.strip(), flags=re.IGNORECASE)
        match = re.search(r"\{.*\}", cleaned, re.DOTALL)
        if not match:
            return {}
        try:
            data = json.loads(match.group(0))
            return data if isinstance(data, dict) else {}
        except json.JSONDecodeError:
            return {}

    @staticmethod
    def _safe_limit(raw_limit: Any, default: int = 5) -> int:
        try:
            val = int(raw_limit)
            return max(1, min(val, 20))
        except (TypeError, ValueError):
            return default

    @staticmethod
    def _safe_filename(raw_name: Any, default: str = "generated_script.py") -> str:
        name = re.sub(r"[^\w\-.]", "_", str(raw_name or "").strip())
        if not name:
            return default
        if not name.endswith(".py"):
            name += ".py"
        return name

    @classmethod
    def process_message(
        cls,
        user_message: str,
        attached_code: str = "",
        chat_history: Optional[List[Dict[str, Any]]] = None,
        forced_mode: str = "auto",
    ) -> OrchestratorDecision:
        chat_history = chat_history or []
        code_mgr_name = ModelManager.get_model_for_role("code")["model_name"]
        clean_user_message = cls._strip_project_context(user_message)

        if forced_mode in ("create_new", "fix_bug"):
            task_type: Literal["create_new", "fix_bug"] = forced_mode  # type: ignore
            return OrchestratorDecision(
                action="delegate_code",
                task_type=task_type,
                refined_requirement=clean_user_message,
                code_filename="generated_script.py",
                handoff_note=f"Đang bàn giao nhiệm vụ sang cụm Agent lập trình do **{code_mgr_name}** điều phối...",
            )

        context_block = cls._build_conversation_context(chat_history)
        prompt_parts = []
        if context_block:
            prompt_parts.append(context_block)

        prompt_parts.append(f"Tin nhắn mới của người dùng:\n{user_message}")
        if attached_code.strip():
            prompt_parts.append(
                f"Người dùng có đính kèm sẵn đoạn mã nguồn sau:\n```python\n{attached_code.strip()}\n```"
            )

        if forced_mode == "only_chat":
            prompt_parts.append(
                'Người dùng đang ở chế độ chỉ trò chuyện, hãy trả về JSON với "action": "chat".'
            )

        full_prompt = "\n\n".join(prompt_parts)

        with llm_role("chat"):
            raw_reply = invoke_llm(cls.SYSTEM_PROMPT, full_prompt).strip()

        parsed = cls._parse_json_response(raw_reply)
        action = str(parsed.get("action") or "").strip()
        has_inline_code = bool(re.search(r"```", clean_user_message))

        if forced_mode != "only_chat":
            if action == "autonomous_workflow":
                project_dir = str(parsed.get("project_dir") or "").strip()
                goal = str(
                    parsed.get("goal")
                    or parsed.get("instruction")
                    or parsed.get("refined_requirement")
                    or clean_user_message
                ).strip()
                test_cmd = str(parsed.get("test_command") or "").strip()
                if not goal:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn chuỗi đa tác nhân tự chủ xử lý lỗi hay mục tiêu nào trong dự án?",
                    )
                return OrchestratorDecision(
                    action="autonomous_workflow",
                    refined_requirement=goal,
                    project_dir=project_dir,
                    workflow_goal=goal,
                    test_command=test_cmd,
                )

            if action == "multi_file_edit":
                project_dir = str(parsed.get("project_dir") or "").strip()
                instruction = str(
                    parsed.get("instruction") or parsed.get("refined_requirement") or ""
                ).strip()
                if not instruction:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn mình sửa những tệp nào hoặc thay đổi tính năng gì trong dự án?",
                    )
                return OrchestratorDecision(
                    action="multi_file_edit",
                    refined_requirement=instruction,
                    project_dir=project_dir,
                    edit_instruction=instruction,
                )

            if action == "multi_file_rollback":
                tx_id = str(parsed.get("tx_id") or "").strip()
                return OrchestratorDecision(
                    action="multi_file_rollback",
                    refined_requirement=clean_user_message,
                    tx_id=tx_id,
                )

            if action == "app_control":
                raw_mode = str(parsed.get("mode") or "workflow").strip()
                valid_modes = {
                    "workflow", "vscode_open", "vscode_create", "vscode_cmd", "ui_click", "ui_hotkey", "ui_type"
                }
                mode = raw_mode if raw_mode in valid_modes else "workflow"
                app_name = str(parsed.get("app_name") or parsed.get("window") or "").strip()
                window = str(parsed.get("window") or app_name or "Visual Studio Code").strip()
                target = str(parsed.get("target") or "").strip()
                project_dir = str(parsed.get("project_dir") or "").strip()
                app_content = str(parsed.get("content") or "")
                raw_steps = parsed.get("steps")
                steps = raw_steps if isinstance(raw_steps, list) else []
                raw_line = parsed.get("line")
                line_num = (
                    int(raw_line)
                    if isinstance(raw_line, int) or (isinstance(raw_line, str) and raw_line.isdigit())
                    else None
                )

                if mode == "workflow" and not app_name:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn mở ứng dụng nào để thực hiện thao tác này?",
                    )
                if mode != "workflow" and not target:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn thực hiện lệnh, nút bấm hoặc mở tệp nào trong ứng dụng?",
                    )
                return OrchestratorDecision(
                    action="app_control",
                    refined_requirement=clean_user_message,
                    project_dir=project_dir,
                    app_mode=mode,  # type: ignore
                    app_name=app_name,
                    app_window=window,
                    app_target=target,
                    app_content=app_content,
                    app_line=line_num,
                    app_press_enter=bool(parsed.get("press_enter", False)),
                    app_steps=steps,
                )

            if action == "web_research":
                query = str(parsed.get("query") or clean_user_message).strip()
                raw_stype = str(parsed.get("search_type") or "text").strip().lower()
                stype: Literal["text", "images"] = "images" if raw_stype == "images" else "text"
                return OrchestratorDecision(
                    action="web_research",
                    refined_requirement=clean_user_message,
                    research_query=query,
                    research_type=stype,
                )

            if action == "zalo_read":
                recipient = str(parsed.get("recipient") or "").strip()
                limit = cls._safe_limit(parsed.get("limit"), default=5)
                if not recipient:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn mình đọc tin nhắn Zalo của ai hoặc nhóm nào?",
                    )
                return OrchestratorDecision(
                    action="zalo_read",
                    refined_requirement=clean_user_message,
                    zalo_recipient=recipient,
                    zalo_limit=limit,
                )

            if action == "zalo_send":
                recipient = str(parsed.get("recipient") or "").strip()
                content = str(parsed.get("content") or "").strip()
                if not recipient:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn gửi tin nhắn Zalo cho ai?",
                    )
                if not content:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply=f"Bạn muốn nhắn nội dung gì cho {recipient}?",
                    )
                return OrchestratorDecision(
                    action="zalo_send",
                    refined_requirement=clean_user_message,
                    zalo_recipient=recipient,
                    zalo_content=content,
                )

            if action == "social_send":
                raw_plat = str(parsed.get("platform") or "facebook").strip().lower()
                platform: Literal["facebook", "instagram"] = (
                    "instagram" if raw_plat in {"instagram", "ig", "insta"} else "facebook"
                )
                plat_label = "Instagram" if platform == "instagram" else "Facebook Messenger"
                recipient = str(parsed.get("recipient") or "").strip()
                content = str(parsed.get("content") or "").strip()
                if not recipient:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply=f"Bạn muốn gửi tin nhắn {plat_label} cho ai?",
                    )
                if not content:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply=f"Bạn muốn nhắn nội dung gì qua {plat_label} cho {recipient}?",
                    )
                return OrchestratorDecision(
                    action="social_send",
                    refined_requirement=clean_user_message,
                    social_platform=platform,
                    social_recipient=recipient,
                    social_content=content,
                )

            if action == "pc_screenshot":
                return OrchestratorDecision(action="pc_screenshot", refined_requirement=clean_user_message)

            if action == "pc_system":
                return OrchestratorDecision(action="pc_system", refined_requirement=clean_user_message)

            if action == "pc_open":
                target = str(parsed.get("target") or "").strip()
                if not target:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn mở ứng dụng, thư mục hay trang web nào trên laptop?",
                    )
                return OrchestratorDecision(
                    action="pc_open",
                    refined_requirement=clean_user_message,
                    pc_target=target,
                )

            if action == "pc_find_file":
                keyword = str(parsed.get("keyword") or "").strip()
                if not keyword:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn muốn tìm tệp tin có tên hoặc từ khóa gì?",
                    )
                return OrchestratorDecision(
                    action="pc_find_file",
                    refined_requirement=clean_user_message,
                    pc_keyword=keyword,
                    pc_send_to_zalo=bool(parsed.get("send_to_zalo", False)),
                )

            if action == "pc_power":
                raw_mode = str(parsed.get("power_mode") or "").strip().lower()
                if raw_mode in ("lock", "sleep", "shutdown", "cancel_shutdown"):
                    return OrchestratorDecision(
                        action="pc_power",
                        refined_requirement=clean_user_message,
                        pc_power_mode=raw_mode,  # type: ignore
                    )
                return OrchestratorDecision(
                    action="chat",
                    refined_requirement=clean_user_message,
                    chat_reply="Bạn muốn khóa màn hình, đưa máy vào Sleep hay hẹn giờ tắt máy?",
                )

            if action == "pc_shell":
                ps_cmd = str(parsed.get("ps_command") or "").strip()
                desc = str(parsed.get("description") or "Thực thi lệnh hệ thống Windows").strip()
                if not ps_cmd:
                    return OrchestratorDecision(
                        action="chat",
                        refined_requirement=clean_user_message,
                        chat_reply="Bạn có thể mô tả rõ hơn thao tác cần thực hiện trên laptop không?",
                    )
                return OrchestratorDecision(
                    action="pc_shell",
                    refined_requirement=clean_user_message,
                    pc_ps_command=ps_cmd,
                    pc_description=desc,
                )

            if action == "delegate_code":
                raw_task = parsed.get("task_type", "create_new")
                detected_task: Literal["create_new", "fix_bug"] = (
                    "fix_bug" if raw_task == "fix_bug" else "create_new"
                )
                if detected_task == "fix_bug" and not attached_code.strip() and not has_inline_code:
                    detected_task = "create_new"

                refined_req = str(parsed.get("refined_requirement") or clean_user_message).strip()
                filename = cls._safe_filename(parsed.get("filename"), default="generated_script.py")
                handoff_msg = str(parsed.get("handoff_note") or "").strip() or (
                    f"Tôi đang chuyển yêu cầu này sang cụm Agent lập trình (**{code_mgr_name}**) "
                    "để tiến hành thiết kế, viết test và kiểm duyệt mã nguồn."
                )

                return OrchestratorDecision(
                    action="delegate_code",
                    task_type=detected_task,
                    refined_requirement=refined_req,
                    code_filename=filename,
                    handoff_note=handoff_msg,
                )

        if action == "chat" and parsed.get("reply"):
            return OrchestratorDecision(
                action="chat",
                refined_requirement=clean_user_message,
                chat_reply=str(parsed["reply"]).strip(),
            )

        legacy_tag = re.search(r"\[DELEGATE:(create_new|fix_bug)\]", raw_reply, re.IGNORECASE)
        if legacy_tag and forced_mode != "only_chat":
            detected_task = legacy_tag.group(1).lower()  # type: ignore
            if detected_task == "fix_bug" and not attached_code.strip() and not has_inline_code:
                detected_task = "create_new"
            cleaned_text = re.sub(r"\[DELEGATE:[^\]]+\]\s*", "", raw_reply).strip()
            return OrchestratorDecision(
                action="delegate_code",
                task_type=detected_task,
                refined_requirement=cleaned_text or clean_user_message,
                code_filename="generated_script.py",
                handoff_note=f"Đang chuyển yêu cầu sang cụm Agent lập trình (**{code_mgr_name}**) xử lý...",
            )

        return OrchestratorDecision(
            action="chat",
            refined_requirement=clean_user_message,
            chat_reply=raw_reply,
        )