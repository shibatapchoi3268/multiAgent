import os

# Chuyển toàn bộ thư mục tạm và cache sinh mã của comtypes/UIAutomation sang ổ D
os.makedirs(r"D:\temp", exist_ok=True)
os.makedirs(r"D:\comtypes_gen", exist_ok=True)
os.environ["TEMP"] = r"D:\temp"
os.environ["TMP"] = r"D:\temp"

import comtypes.client
import comtypes.gen

comtypes.client.gen_dir = r"D:\comtypes_gen"
comtypes.gen.__path__ = [r"D:\comtypes_gen", *list(comtypes.gen.__path__)]

import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import Any

import pyperclip
import uiautomation as auto


class AppControlAgent:
    """Tác nhân mở và điều khiển chuyên sâu mọi ứng dụng Windows (Word, Excel, VS Code, Visual Studio...)."""

    # Ánh xạ tên gọi thông dụng -> (lệnh khởi chạy, từ khóa tiêu đề cửa sổ, loại tài liệu Office)
    APP_REGISTRY: dict[str, tuple[str, str, bool]] = {
        "word": ("winword", "Word", True),
        "microsoft word": ("winword", "Word", True),
        "ms word": ("winword", "Word", True),
        "excel": ("excel", "Excel", True),
        "microsoft excel": ("excel", "Excel", True),
        "powerpoint": ("powerpnt", "PowerPoint", True),
        "microsoft powerpoint": ("powerpnt", "PowerPoint", True),
        "notepad": ("notepad", "Notepad", False),
        "paint": ("mspaint", "Paint", False),
        "calculator": ("calc", "Calculator", False),
        "máy tính": ("calc", "Calculator", False),
        "chrome": ("chrome", "Chrome", False),
        "google chrome": ("chrome", "Chrome", False),
        "edge": ("msedge", "Edge", False),
        "microsoft edge": ("msedge", "Edge", False),
        "vs code": ("code", "Visual Studio Code", False),
        "visual studio code": ("code", "Visual Studio Code", False),
        "visual studio": ("devenv", "Visual Studio", False),
        "explorer": ("explorer", "File Explorer", False),
        "cmd": ("cmd", "Command Prompt", False),
        "terminal": ("wt", "Terminal", False),
    }

    OFFICE_START_TITLES = {"word", "excel", "powerpoint"}
    BLANK_TEMPLATE_LABELS = (
        "blank document",
        "tài liệu trống",
        "blank workbook",
        "sổ làm việc trống",
        "blank presentation",
        "bản trình bày trống",
    )
    DEFAULT_PROJECT_DIR = r"D:\multiAgent"

    @staticmethod
    def _resolve_vscode_cli() -> str | None:
        """Tìm đường dẫn code.cmd của VS Code (qua PATH hoặc vị trí cài đặt mặc định trên Windows)."""
        found = shutil.which("code")
        if found:
            return found

        candidates = [
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Microsoft VS Code\bin\code.cmd")),
            Path(r"C:\Program Files\Microsoft VS Code\bin\code.cmd"),
            Path(r"C:\Program Files (x86)\Microsoft VS Code\bin\code.cmd"),
        ]
        for cand in candidates:
            if cand.exists():
                return str(cand)
        return None

    @classmethod
    def _invoke_vscode(cls, args: list[str]) -> None:
        """Gọi CLI của VS Code an toàn với đường dẫn có khoảng trắng hoặc ký tự đặc biệt."""
        code_bin = cls._resolve_vscode_cli()
        if code_bin:
            subprocess.Popen([code_bin, *args], shell=False)
        else:
            subprocess.Popen(subprocess.list2cmdline(["code", *args]), shell=True)

    @staticmethod
    def _activate_window_control(win: auto.WindowControl) -> None:
        """Khôi phục và đưa một cửa sổ cụ thể lên phía trước."""
        try:
            win.Restore()
        except Exception:
            pass
        try:
            win.SwitchToThisWindow()
        except Exception:
            pass
        try:
            win.SetActive()
            win.SetFocus()
        except Exception:
            pass

    @classmethod
    def _find_vscode_window_for_workspace(cls, workspace_dir: str) -> auto.WindowControl | None:
        """Tìm chính xác cửa sổ VS Code đang mở thư mục workspace_dir (tránh chọn nhầm cửa sổ chạy server)."""
        cleaned = str(workspace_dir or "").strip().strip('"').strip("'")
        if not cleaned:
            return None
        ws_name = Path(cleaned).resolve().name
        if not ws_name:
            return None

        # Khớp định dạng tiêu đề chuẩn của VS Code:
        # "demo_project - Visual Studio Code", "app.py - demo_project - Visual Studio Code",
        # "app.py - demo_project (Workspace) - Visual Studio Code", "... - Visual Studio Code [Administrator]"
        strict_pattern = re.compile(
            rf"(?:^| - ){re.escape(ws_name)}(?:\s*\([^)]*\)|\s*\[[^\]]*\])?\s*-\s*visual studio code",
            re.IGNORECASE,
        )
        root = auto.GetRootControl()
        for child in root.GetChildren():
            title = (child.Name or "").strip()
            if title and strict_pattern.search(title):
                return child
        return None

    @classmethod
    def _focus_vscode_window(
        cls,
        workspace_dir: str | None = None,
        wait_seconds: float = 4.0,
    ) -> auto.WindowControl:
        """Focus đúng cửa sổ VS Code của workspace_dir (hoặc cửa sổ VS Code bất kỳ nếu không chỉ định)."""
        if workspace_dir and str(workspace_dir).strip():
            deadline = time.time() + wait_seconds
            while time.time() <= deadline:
                win = cls._find_vscode_window_for_workspace(workspace_dir)
                if win is not None:
                    cls._activate_window_control(win)
                    time.sleep(0.3)
                    return win
                time.sleep(0.35)
        return cls._focus_window("Visual Studio Code", wait_seconds=wait_seconds)

    @classmethod
    def _ensure_vscode_workspace_window(
        cls,
        workspace_dir: str | None,
        wait_seconds: float = 12.0,
    ) -> bool:
        """
        Đảm bảo cửa sổ VS Code của đúng `workspace_dir` đang mở và là cửa sổ active trước khi mở file/Diff:
        - Đã mở sẵn -> gọi `code "<workspace_dir>"` (không -r/-n) + focus để chuyển active nội bộ sang đúng cửa sổ.
        - Chưa mở -> gọi `code -n "<workspace_dir>"` để tạo cửa sổ độc lập (không ghi đè cửa sổ đang chạy server).
        """
        if not workspace_dir or not str(workspace_dir).strip():
            return False
        ws_path = Path(str(workspace_dir).strip().strip('"').strip("'")).resolve()
        if not ws_path.is_dir():
            return False

        existing = None
        try:
            with auto.UIAutomationInitializerInThread():
                existing = cls._find_vscode_window_for_workspace(str(ws_path))
                if existing is not None:
                    cls._activate_window_control(existing)
        except Exception:
            existing = None

        if existing is not None:
            # Gọi trực tiếp thư mục (không -r, không -n) để Electron cập nhật lastActiveWindow sang đúng workspace
            cls._invoke_vscode([str(ws_path)])
            time.sleep(0.55)
            try:
                with auto.UIAutomationInitializerInThread():
                    win = cls._find_vscode_window_for_workspace(str(ws_path))
                    if win is not None:
                        cls._activate_window_control(win)
            except Exception:
                pass
            return True

        # Chưa có cửa sổ VS Code cho thư mục này -> mở cửa sổ mới độc lập (-n)
        cls._invoke_vscode(["-n", str(ws_path)])
        deadline = time.time() + wait_seconds
        appeared = False
        try:
            with auto.UIAutomationInitializerInThread():
                while time.time() <= deadline:
                    win = cls._find_vscode_window_for_workspace(str(ws_path))
                    if win is not None:
                        cls._activate_window_control(win)
                        appeared = True
                        break
                    time.sleep(0.45)
        except Exception:
            pass

        # Chờ workbench cửa sổ mới hoàn tất khởi tạo IPC trước khi nhận lệnh mở Diff/File
        time.sleep(1.3 if appeared else 2.5)
        return appeared

    @classmethod
    def focus_vscode(
        cls,
        wait_seconds: float = 4.0,
        workspace_dir: str | None = None,
    ) -> bool:
        """Đưa cửa sổ Visual Studio Code (ưu tiên đúng workspace_dir) lên phía trước màn hình."""
        try:
            with auto.UIAutomationInitializerInThread():
                cls._focus_vscode_window(workspace_dir=workspace_dir, wait_seconds=wait_seconds)
            return True
        except Exception:
            return False

    @staticmethod
    def _resolve_office_executable(launch_cmd: str) -> tuple[str | None, list[str]]:
        """Tìm đường dẫn trực tiếp của bộ Office và trả về kèm tham số mở thẳng trang trắng."""
        cmd_lower = launch_cmd.strip().lower()
        exe_map: dict[str, tuple[str, list[str]]] = {
            "winword": ("WINWORD.EXE", ["/w"]),
            "excel": ("EXCEL.EXE", []),
            "powerpnt": ("POWERPNT.EXE", ["/N"]),
        }
        if cmd_lower not in exe_map:
            return None, []

        exe_name, extra_args = exe_map[cmd_lower]
        candidate_roots = [
            Path(r"C:\Program Files\Microsoft Office\root\Office16"),
            Path(r"C:\Program Files (x86)\Microsoft Office\root\Office16"),
            Path(r"C:\Program Files\Microsoft Office\Office16"),
            Path(r"C:\Program Files (x86)\Microsoft Office\Office16"),
            Path(r"C:\Program Files\Microsoft Office\Office15"),
            Path(r"C:\Program Files (x86)\Microsoft Office\Office15"),
        ]
        for folder in candidate_roots:
            full_path = folder / exe_name
            if full_path.exists():
                return str(full_path), extra_args

        return None, extra_args

    @staticmethod
    def _find_window_by_keyword(window_keyword: str) -> auto.WindowControl | None:
        """Tìm cửa sổ cấp 1 đang mở khớp từ khóa tiêu đề (không phân biệt hoa thường)."""
        kw_lower = window_keyword.strip().lower()
        if not kw_lower:
            return None

        win = auto.WindowControl(searchDepth=1, SubName=window_keyword)
        if win.Exists(maxSearchSeconds=0.8):
            return win

        root = auto.GetRootControl()
        for child in root.GetChildren():
            title = (child.Name or "").strip()
            if title and kw_lower in title.lower():
                return child
        return None

    @classmethod
    def _focus_window(cls, window_keyword: str, wait_seconds: float = 2.5) -> auto.WindowControl:
        """Tìm cửa sổ ứng dụng và đưa lên phía trước."""
        deadline = time.time() + wait_seconds
        win = None
        while time.time() <= deadline:
            win = cls._find_window_by_keyword(window_keyword)
            if win is not None:
                break
            time.sleep(0.4)

        if win is None:
            raise RuntimeError(f"Không tìm thấy cửa sổ ứng dụng chứa từ khóa '{window_keyword}'.")

        cls._activate_window_control(win)
        time.sleep(0.3)
        return win

    @staticmethod
    def _find_start_menu_shortcut(app_name: str) -> str | None:
        """Quét Start Menu Windows để tìm tệp .lnk của ứng dụng bất kỳ đã cài trên máy."""
        kw = app_name.strip().lower()
        if not kw:
            return None

        search_dirs = [
            Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")),
            Path(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs")),
        ]
        for base in search_dirs:
            if not base.exists():
                continue
            for lnk in base.rglob("*.lnk"):
                if kw in lnk.stem.lower():
                    return str(lnk)
        return None

    @classmethod
    def _is_on_office_start_screen(cls, win: auto.WindowControl) -> bool:
        """Kiểm tra xem Word/Excel/PowerPoint có đang đứng ở màn hình Start/New chọn mẫu hay không."""
        title_lower = (win.Name or "").strip().lower()
        if title_lower in cls.OFFICE_START_TITLES:
            return True

        for ctrl, _ in auto.WalkControl(win, maxDepth=12):
            name_lower = (ctrl.Name or "").strip().lower()
            if name_lower in cls.BLANK_TEMPLATE_LABELS:
                return True
        return False

    @classmethod
    def _ensure_office_document_ready(
        cls, win: auto.WindowControl, window_keyword: str
    ) -> auto.WindowControl:
        """Đảm bảo Word/Excel/PowerPoint đã thoát màn hình Start Screen và đặt con trỏ vào vùng soạn thảo."""
        win.SetActive()
        win.SetFocus()
        time.sleep(0.3)

        if cls._is_on_office_start_screen(win):
            clicked_blank = False
            for ctrl, _ in auto.WalkControl(win, maxDepth=12):
                name_lower = (ctrl.Name or "").strip().lower()
                if name_lower in cls.BLANK_TEMPLATE_LABELS:
                    try:
                        ctrl.Click()
                        clicked_blank = True
                        time.sleep(1.2)
                        break
                    except Exception:
                        continue

            if not clicked_blank or cls._is_on_office_start_screen(win):
                auto.SendKeys("{Esc}", waitTime=0.15)
                time.sleep(0.2)
                auto.SendKeys("{Ctrl}n", waitTime=0.2)
                time.sleep(1.2)

            # Cập nhật lại tham chiếu cửa sổ sau khi tiêu đề đổi thành 'Document1 - Word'
            win = cls._focus_window(window_keyword, wait_seconds=3.0)

        # Bấm chuột vào vùng trung tâm trang giấy/bảng tính để chắc chắn con trỏ soạn thảo đang hoạt động
        rect = win.BoundingRectangle
        if rect.width() > 200 and rect.height() > 200:
            center_x = int(rect.left + rect.width() * 0.5)
            center_y = int(rect.top + rect.height() * 0.55)
            auto.Click(center_x, center_y)
            time.sleep(0.2)

        return win

    @classmethod
    def launch_and_focus(
        cls,
        app_name: str,
        window_keyword: str = "",
        wait_seconds: float = 15.0,
    ) -> tuple[auto.WindowControl, bool, bool]:
        """
        Đảm bảo ứng dụng đang mở, thoát khỏi màn hình Start Screen (nếu là Office) và được focus.
        Trả về: (đối_tượng_cửa_sổ, đã_mở_sẵn_từ_trước, là_ứng_dụng_office)
        """
        with auto.UIAutomationInitializerInThread():
            key = app_name.strip().lower()
            launch_cmd, default_win_kw, is_office_doc = cls.APP_REGISTRY.get(
                key, (app_name.strip(), window_keyword.strip() or app_name.strip(), False)
            )
            effective_kw = window_keyword.strip() or default_win_kw

            # 1. Nếu ứng dụng đã mở sẵn -> đưa lên trước và kiểm tra trạng thái trang trắng
            existing = cls._find_window_by_keyword(effective_kw)
            if existing is not None:
                win = cls._focus_window(effective_kw, wait_seconds=2.0)
                if is_office_doc:
                    win = cls._ensure_office_document_ready(win, effective_kw)
                return win, True, is_office_doc

            # 2. Chưa mở -> Khởi chạy ứng dụng (ưu tiên mở thẳng trang trắng với Word/PowerPoint)
            launched = False
            direct_exe, extra_args = cls._resolve_office_executable(launch_cmd)
            if direct_exe:
                try:
                    subprocess.Popen([direct_exe, *extra_args])
                    launched = True
                except Exception:
                    pass

            if not launched:
                try:
                    subprocess.Popen(["cmd", "/c", "start", "", launch_cmd, *extra_args])
                    launched = True
                except Exception:
                    pass

            if not launched:
                shortcut = cls._find_start_menu_shortcut(app_name)
                if shortcut:
                    os.startfile(shortcut)
                    launched = True

            if not launched:
                raise RuntimeError(f"Không thể khởi chạy ứng dụng '{app_name}'.")

            # 3. Chờ cửa sổ xuất hiện, đảm bảo đã vào trang soạn thảo và focus
            win = cls._focus_window(effective_kw, wait_seconds=wait_seconds)
            time.sleep(0.8)
            if is_office_doc:
                win = cls._ensure_office_document_ready(win, effective_kw)
            return win, False, is_office_doc

    @classmethod
    def run_app_workflow(
        cls,
        app_name: str,
        window_keyword: str = "",
        steps: list[dict[str, Any]] | None = None,
    ) -> str:
        """
        Mở ứng dụng (nếu chưa mở) và thực thi tuần tự danh sách hành động bên trong ứng dụng đó.
        Mỗi phần tử trong `steps` có dạng:
        - {"type": "type", "text": "...", "press_enter": false}
        - {"type": "hotkey", "keys": "{Ctrl}s"}
        - {"type": "click", "button": "Save"}
        - {"type": "wait", "seconds": 1.0}
        """
        steps = steps or []
        with auto.UIAutomationInitializerInThread():
            win, _, is_office_doc = cls.launch_and_focus(
                app_name=app_name,
                window_keyword=window_keyword,
                wait_seconds=15.0,
            )

            executed_notes: list[str] = []
            for step in steps:
                s_type = str(step.get("type") or "").strip().lower()
                win.SetActive()
                win.SetFocus()
                time.sleep(0.15)

                if s_type == "type":
                    if is_office_doc and cls._is_on_office_start_screen(win):
                        eff_kw = window_keyword.strip() or app_name.strip()
                        win = cls._ensure_office_document_ready(win, eff_kw)

                    text = str(step.get("text") or "")
                    if text:
                        pyperclip.copy(text)
                        time.sleep(0.1)
                        auto.SendKeys("{Ctrl}v", waitTime=0.15)
                        if step.get("press_enter"):
                            time.sleep(0.1)
                            auto.SendKeys("{Enter}", waitTime=0.15)
                        preview = text[:45].replace("\n", " ") + ("..." if len(text) > 45 else "")
                        executed_notes.append(f'đã nhập "{preview}"')

                elif s_type == "hotkey":
                    keys = str(step.get("keys") or "").strip()
                    if keys:
                        auto.SendKeys(keys, waitTime=0.2)
                        executed_notes.append(f"phím tắt {keys}")

                elif s_type == "click":
                    btn_name = str(step.get("button") or "").strip()
                    if btn_name:
                        cls._click_button_in_win(win, btn_name)
                        executed_notes.append(f"bấm '{btn_name}'")

                elif s_type == "wait":
                    sec = min(max(float(step.get("seconds", 1.0)), 0.2), 10.0)
                    time.sleep(sec)

            summary = f"Đã mở '{win.Name}'"
            if executed_notes:
                summary += " và thực hiện: " + ", ".join(executed_notes)
            return summary + "."

    @staticmethod
    def _click_button_in_win(win: auto.WindowControl, button_name: str):
        target_lower = button_name.strip().lower()
        interactive_types = {
            "ButtonControl",
            "MenuItemControl",
            "TabItemControl",
            "SplitButtonControl",
            "CheckBoxControl",
            "RadioButtonControl",
            "HyperlinkControl",
        }
        for ctrl, _ in auto.WalkControl(win, maxDepth=14):
            if ctrl.ControlTypeName in interactive_types:
                name = (ctrl.Name or "").strip()
                if name and target_lower in name.lower():
                    ctrl.Click()
                    return
        raise LookupError(f"Không tìm thấy nút '{button_name}' trong cửa sổ '{win.Name}'.")

    @classmethod
    def open_in_vscode(
        cls,
        target_path: str,
        line: int | None = None,
        create_if_missing: bool = False,
        base_dir: str | None = None,
        focus: bool = True,
        workspace_dir: str | None = None,
    ) -> str:
        """Mở thư mục dự án hoặc mở thẳng file tại dòng chỉ định trong đúng cửa sổ VS Code của workspace_dir."""
        raw = Path(target_path.strip().strip('"').strip("'"))
        if not raw.is_absolute() and base_dir and base_dir.strip():
            abs_path = (Path(base_dir.strip().strip('"').strip("'")).resolve() / raw).resolve()
        else:
            abs_path = raw.resolve()

        created = False
        if not abs_path.exists():
            if create_if_missing:
                abs_path.parent.mkdir(parents=True, exist_ok=True)
                abs_path.touch()
                created = True
            else:
                raise FileNotFoundError(f"Không tìm thấy đường dẫn: {abs_path}")

        if abs_path.is_dir():
            cls._ensure_vscode_workspace_window(str(abs_path))
            if focus:
                cls.focus_vscode(wait_seconds=3.0, workspace_dir=str(abs_path))
            return f"Đã mở thư mục trong VS Code: {abs_path}"

        target_ws = (workspace_dir or base_dir or "").strip() or None
        if target_ws:
            cls._ensure_vscode_workspace_window(target_ws)

        if line and line > 0:
            cls._invoke_vscode(["-r", "-g", f"{abs_path}:{line}"])
        else:
            cls._invoke_vscode(["-r", str(abs_path)])

        time.sleep(0.9)
        if focus:
            cls.focus_vscode(wait_seconds=3.0, workspace_dir=target_ws)

        prefix = "Đã tạo mới và mở trong VS Code" if created else "Đã mở trong VS Code"
        return f"{prefix}: {abs_path}" + (f" (dòng {line})" if line else "")

    @classmethod
    def open_diff_in_vscode(
        cls,
        left_path: str,
        right_path: str,
        focus: bool = True,
        jump_to_first_diff: bool = True,
        workspace_dir: str | None = None,
    ) -> str:
        """Mở giao diện so sánh Diff xanh/đỏ trong ĐÚNG cửa sổ VS Code của workspace_dir."""
        left = Path(left_path).resolve()
        right = Path(right_path).resolve()
        if not left.is_file() or not right.is_file():
            raise FileNotFoundError(f"Không tìm thấy tệp để so sánh Diff: {left} <-> {right}")

        target_ws = (workspace_dir or "").strip() or None
        if target_ws:
            cls._ensure_vscode_workspace_window(target_ws)

        cls._invoke_vscode(["-r", "--diff", str(left), str(right)])
        time.sleep(1.1)

        if focus:
            try:
                with auto.UIAutomationInitializerInThread():
                    cls._focus_vscode_window(workspace_dir=target_ws, wait_seconds=4.0)
                    if jump_to_first_diff:
                        time.sleep(0.35)
                        # Alt+F5 trong VS Code Diff Editor: tự cuộn thẳng tới khối sửa đổi đầu tiên
                        auto.SendKeys("{Alt}{F5}", waitTime=0.15)
            except Exception:
                pass

        return f"Đã mở so sánh Diff trong VS Code: {right.name}"

    @classmethod
    def reveal_edit_in_vscode(
        cls,
        file_path: str,
        line: int = 1,
        backup_path: str | None = None,
        show_diff: bool = True,
        focus: bool = True,
        workspace_dir: str | None = None,
    ) -> str:
        """
        Hiển thị trực quan vị trí vừa sửa trên đúng cửa sổ VS Code của dự án đích:
        - show_diff=True (và có bản gốc/bản so sánh): mở Diff xanh/đỏ + tự nhảy tới đoạn sửa đầu tiên.
        - show_diff=False (hoặc tệp tạo mới): mở tệp và đặt con trỏ thẳng vào đúng dòng vừa sửa.
        """
        if show_diff and backup_path and Path(backup_path).is_file() and Path(file_path).is_file():
            return cls.open_diff_in_vscode(
                left_path=backup_path,
                right_path=file_path,
                focus=focus,
                jump_to_first_diff=True,
                workspace_dir=workspace_dir,
            )
        return cls.open_in_vscode(
            target_path=file_path,
            line=max(1, int(line or 1)),
            focus=focus,
            workspace_dir=workspace_dir,
        )

    @classmethod
    def create_file_in_vscode(
        cls,
        file_path: str,
        content: str = "",
        project_dir: str | None = None,
        overwrite: bool = False,
        line: int = 1,
        focus: bool = True,
    ) -> str:
        """
        Tạo tệp mới (hỗ trợ mọi đuôi tệp), ghi nội dung ban đầu (nếu có) và mở thẳng trong đúng cửa sổ VS Code của project_dir.
        - Nếu file_path là đường dẫn tương đối, tự ghép vào project_dir (mặc định: D:\\multiAgent).
        - Nếu tệp đã tồn tại và overwrite=False, giữ nguyên nội dung cũ và chỉ mở tệp lên VS Code.
        """
        cleaned = file_path.strip().strip('"').strip("'")
        if not cleaned:
            raise ValueError("Tên hoặc đường dẫn tệp cần tạo không được để trống.")

        base_root = (
            Path(project_dir.strip().strip('"').strip("'")).resolve()
            if project_dir and project_dir.strip()
            else Path(cls.DEFAULT_PROJECT_DIR).resolve()
        )
        raw = Path(cleaned)

        if raw.is_absolute():
            abs_path = raw.resolve()
        else:
            abs_path = (base_root / raw).resolve()
            if not abs_path.is_relative_to(base_root):
                raise ValueError(
                    f"Đường dẫn tương đối vượt ra ngoài thư mục dự án: {file_path}"
                )

        existed = abs_path.exists()
        if existed and abs_path.is_dir():
            raise IsADirectoryError(f"Đường dẫn là thư mục, không phải tệp tin: {abs_path}")

        target_ws = str(base_root) if abs_path.is_relative_to(base_root) else str(abs_path.parent)
        target_line = max(1, int(line or 1))

        if existed and not overwrite:
            cls._ensure_vscode_workspace_window(target_ws)
            cls._invoke_vscode(["-r", "-g", f"{abs_path}:{target_line}"])
            time.sleep(0.9)
            if focus:
                cls.focus_vscode(wait_seconds=3.0, workspace_dir=target_ws)
            return (
                f"Tệp đã tồn tại (giữ nguyên nội dung cũ để an toàn) và đã mở trong VS Code: {abs_path}"
            )

        abs_path.parent.mkdir(parents=True, exist_ok=True)
        if content:
            normalized = content.replace("\r\n", "\n")
            if not normalized.endswith("\n"):
                normalized += "\n"
            abs_path.write_text(normalized, encoding="utf-8")
        else:
            abs_path.write_text("", encoding="utf-8")

        cls._ensure_vscode_workspace_window(target_ws)
        cls._invoke_vscode(["-r", "-g", f"{abs_path}:{target_line}"])
        time.sleep(0.9)
        if focus:
            cls.focus_vscode(wait_seconds=3.0, workspace_dir=target_ws)

        label = "Đã ghi đè và mở trong VS Code" if existed else "Đã tạo tệp mới và mở trong VS Code"
        detail = f" ({len(content.splitlines())} dòng)" if content else " (tệp trống)"
        return f"{label}: {abs_path}{detail}"

    @classmethod
    def run_vscode_command(cls, command_name: str, workspace_dir: str | None = None) -> str:
        """Kích hoạt lệnh bất kỳ trong VS Code qua Command Palette (Ctrl+Shift+P)."""
        with auto.UIAutomationInitializerInThread():
            win = cls._focus_vscode_window(workspace_dir=workspace_dir)
            auto.SendKeys("{Ctrl}{Shift}p", waitTime=0.2)
            time.sleep(0.35)

            pyperclip.copy(command_name.strip())
            auto.SendKeys("{Ctrl}v", waitTime=0.15)
            time.sleep(0.6)
            auto.SendKeys("{Enter}", waitTime=0.15)
            return f"Đã chạy lệnh '{command_name}' trong '{win.Name}'."

    @classmethod
    def click_ui_button(cls, window_keyword: str, button_name: str) -> str:
        """Tìm cửa sổ ứng dụng và bấm nút/menu theo tên hiển thị."""
        with auto.UIAutomationInitializerInThread():
            win = cls._focus_window(window_keyword)
            cls._click_button_in_win(win, button_name)
            return f"Đã bấm '{button_name}' trong '{win.Name}'."

    @classmethod
    def send_hotkey_to_window(cls, window_keyword: str, hotkey: str) -> str:
        """Đưa cửa sổ ứng dụng lên trước và gửi tổ hợp phím."""
        with auto.UIAutomationInitializerInThread():
            win = cls._focus_window(window_keyword)
            auto.SendKeys(hotkey.strip(), waitTime=0.2)
            return f"Đã gửi phím tắt '{hotkey}' tới '{win.Name}'."

    @classmethod
    def type_text_in_window(cls, window_keyword: str, text: str, press_enter: bool = False) -> str:
        """Dán văn bản vào vị trí con trỏ hiện tại trong cửa sổ ứng dụng."""
        with auto.UIAutomationInitializerInThread():
            win = cls._focus_window(window_keyword)
            kw_lower = window_keyword.strip().lower()
            is_office = (
                cls.APP_REGISTRY.get(kw_lower, ("", "", False))[2]
                or kw_lower in cls.OFFICE_START_TITLES
                or (win.Name or "").strip().lower() in cls.OFFICE_START_TITLES
            )
            if is_office:
                win = cls._ensure_office_document_ready(win, window_keyword)

            pyperclip.copy(text)
            time.sleep(0.1)
            auto.SendKeys("{Ctrl}v", waitTime=0.15)
            if press_enter:
                time.sleep(0.15)
                auto.SendKeys("{Enter}", waitTime=0.15)
            return f"Đã nhập nội dung vào '{win.Name}'."