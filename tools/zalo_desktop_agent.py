import asyncio
import os
import re
import subprocess
import time
from pathlib import Path

import pyperclip
import uiautomation as auto


class ZaloDesktopAgent:
    """Tác nhân điều khiển Zalo Desktop (Zalo PC) trên Windows: giữ đăng nhập vĩnh viễn và đọc ngầm không chiếm tiêu điểm."""

    BOT_PREFIX = "[BOT]"
    CLOUD_ALIASES = {"cloud của tôi", "my documents"}
    TIMESTAMP_RE = re.compile(r"^\d{1,2}:\d{2}(\s*(AM|PM))?$", re.IGNORECASE)
    STATUS_TEXTS = {"đã gửi", "đã nhận", "đã xem", "đang gửi", "sent", "received", "seen"}

    def __init__(self, exe_path: str | None = None):
        self.exe_path = exe_path or self._detect_zalo_exe()
        self._lock = asyncio.Lock()
        self._current_chat = ""

    @staticmethod
    def _detect_zalo_exe() -> str:
        """Tự tìm đường dẫn cài đặt Zalo Desktop trên Windows."""
        candidates = [
            Path(os.path.expandvars(r"%LOCALAPPDATA%\Programs\Zalo\Zalo.exe")),
            Path(os.path.expandvars(r"%ProgramFiles%\Zalo\Zalo.exe")),
            Path(os.path.expandvars(r"%ProgramFiles(x86)%\Zalo\Zalo.exe")),
        ]
        for path in candidates:
            if path.exists():
                return str(path)

        # Quét dự phòng trong Start Menu
        start_dirs = [
            Path(os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Start Menu\Programs")),
            Path(os.path.expandvars(r"%ProgramData%\Microsoft\Windows\Start Menu\Programs")),
        ]
        for base in start_dirs:
            if not base.exists():
                continue
            for lnk in base.rglob("Zalo*.lnk"):
                return str(lnk)

        return ""

    @staticmethod
    def _find_zalo_window() -> auto.WindowControl | None:
        """Tìm cửa sổ chính của Zalo Desktop."""
        win = auto.WindowControl(searchDepth=1, Name="Zalo")
        if win.Exists(maxSearchSeconds=0.8):
            return win

        root = auto.GetRootControl()
        for child in root.GetChildren():
            title = (child.Name or "").strip()
            if title == "Zalo" or title.startswith("Zalo -"):
                return child
        return None

    def _ensure_zalo_running_sync(self) -> auto.WindowControl:
        """Đảm bảo Zalo Desktop đang chạy và cửa sổ không bị ẩn dưới khay hệ thống."""
        with auto.UIAutomationInitializerInThread():
            win = self._find_zalo_window()
            if win is not None:
                rect = win.BoundingRectangle
                if rect.width() == 0 or rect.height() == 0:
                    win.Restore()
                    time.sleep(0.5)
                return win

            if not self.exe_path:
                raise FileNotFoundError(
                    "Không tìm thấy Zalo.exe trên máy. Hãy truyền đường dẫn vào ZaloDesktopAgent(exe_path=...)."
                )

            if self.exe_path.lower().endswith(".exe"):
                subprocess.Popen([self.exe_path, "--force-renderer-accessibility"])
            else:
                os.startfile(self.exe_path)

            deadline = time.time() + 20.0
            while time.time() <= deadline:
                win = self._find_zalo_window()
                if win is not None and win.BoundingRectangle.width() > 200:
                    time.sleep(1.5)
                    return win
                time.sleep(0.5)

            raise RuntimeError("Đã khởi chạy Zalo Desktop nhưng chưa thấy cửa sổ chính xuất hiện.")

    @staticmethod
    def _focus_composer(win: auto.WindowControl):
        """Đưa tiêu điểm vào ô nhập tin nhắn ở góc dưới bên phải cửa sổ Zalo."""
        rect = win.BoundingRectangle
        composer_x = int(rect.left + (rect.width() * 0.62))
        composer_y = int(rect.bottom - 42)
        auto.Click(composer_x, composer_y)
        time.sleep(0.15)

    def _open_chat_sync(self, contact_name: str, restore_focus: bool = True) -> str:
        """Tìm và mở hội thoại trong Zalo Desktop bằng Ctrl+F."""
        clean_target = contact_name.splitlines()[0].strip()
        with auto.UIAutomationInitializerInThread():
            prev_hwnd = auto.GetForegroundWindow()
            win = self._ensure_zalo_running_sync()
            try:
                win.Restore()
            except Exception:
                pass
            win.SetActive()
            win.SetFocus()
            time.sleep(0.25)

            # Mở thanh tìm kiếm của Zalo PC
            auto.SendKeys("{Ctrl}f", waitTime=0.15)
            time.sleep(0.3)
            auto.SendKeys("{Ctrl}a", waitTime=0.1)
            auto.SendKeys("{Back}", waitTime=0.1)

            pyperclip.copy(clean_target)
            auto.SendKeys("{Ctrl}v", waitTime=0.15)
            time.sleep(1.0)

            # Chọn kết quả đầu tiên và đưa con trỏ vào khung soạn tin
            auto.SendKeys("{Enter}", waitTime=0.2)
            time.sleep(0.7)
            self._focus_composer(win)
            self._current_chat = clean_target.lower()

            if restore_focus and prev_hwnd:
                try:
                    auto.SetForegroundWindow(prev_hwnd)
                except Exception:
                    pass

            return clean_target

    def _read_messages_silent_sync(self, limit: int = 5) -> list[str]:
        """Đọc các dòng tin nhắn ở khung chat bên phải mà KHÔNG chiếm tiêu điểm cửa sổ."""
        with auto.UIAutomationInitializerInThread():
            win = self._find_zalo_window()
            if win is None:
                return []

            w_rect = win.BoundingRectangle
            if w_rect.width() < 400 or w_rect.height() < 300:
                return []

            # Vùng hiển thị tin nhắn nằm ở cột bên phải, dưới thanh tiêu đề và trên ô nhập liệu
            min_x = w_rect.left + 260
            min_y = w_rect.top + 68
            max_y = w_rect.bottom - 78

            extracted: list[str] = []
            for ctrl, _ in auto.WalkControl(win, maxDepth=18):
                if ctrl.ControlTypeName != "TextControl":
                    continue
                txt = (ctrl.Name or "").strip()
                if not txt:
                    continue
                if self.TIMESTAMP_RE.match(txt) or txt.lower() in self.STATUS_TEXTS:
                    continue

                c_rect = ctrl.BoundingRectangle
                if c_rect.width() <= 0 or c_rect.height() <= 0:
                    continue
                if c_rect.left >= min_x and min_y <= c_rect.top <= max_y:
                    if not extracted or extracted[-1] != txt:
                        extracted.append(txt)

            return extracted[-limit:]

    def _send_text_sync(self, text: str, with_bot_prefix: bool = True, restore_focus: bool = True):
        """Dán văn bản vào ô chat Zalo Desktop, nhấn Enter và trả lại cửa sổ trước đó."""
        payload = f"{self.BOT_PREFIX} {text}" if with_bot_prefix else text
        with auto.UIAutomationInitializerInThread():
            prev_hwnd = auto.GetForegroundWindow()
            win = self._ensure_zalo_running_sync()
            try:
                win.Restore()
            except Exception:
                pass
            win.SetActive()
            win.SetFocus()
            time.sleep(0.2)

            self._focus_composer(win)
            pyperclip.copy(payload)
            time.sleep(0.1)
            auto.SendKeys("{Ctrl}v", waitTime=0.15)
            time.sleep(0.2)
            auto.SendKeys("{Enter}", waitTime=0.15)
            time.sleep(0.4)

            if restore_focus and prev_hwnd:
                try:
                    auto.SetForegroundWindow(prev_hwnd)
                except Exception:
                    pass

    def _send_file_sync(self, file_path: str, caption: str = ""):
        """Nạp tệp/ảnh vào Windows Clipboard (CF_HDROP) và dán trực tiếp vào Zalo Desktop."""
        abs_path = str(Path(file_path).resolve())
        if not os.path.exists(abs_path):
            raise FileNotFoundError(f"Không tìm thấy tệp: {abs_path}")

        escaped = abs_path.replace("'", "''")
        subprocess.run(
            ["powershell", "-NoProfile", "-Command", f"Set-Clipboard -LiteralPath '{escaped}'"],
            check=True,
            creationflags=subprocess.CREATE_NO_WINDOW,
        )

        with auto.UIAutomationInitializerInThread():
            prev_hwnd = auto.GetForegroundWindow()
            win = self._ensure_zalo_running_sync()
            try:
                win.Restore()
            except Exception:
                pass
            win.SetActive()
            win.SetFocus()
            time.sleep(0.25)

            self._focus_composer(win)
            auto.SendKeys("{Ctrl}v", waitTime=0.2)
            time.sleep(1.2)
            auto.SendKeys("{Enter}", waitTime=0.2)
            time.sleep(0.8)

            if caption:
                self._focus_composer(win)
                pyperclip.copy(f"{self.BOT_PREFIX} {caption}")
                time.sleep(0.1)
                auto.SendKeys("{Ctrl}v", waitTime=0.15)
                time.sleep(0.2)
                auto.SendKeys("{Enter}", waitTime=0.15)
                time.sleep(0.4)

            if prev_hwnd:
                try:
                    auto.SetForegroundWindow(prev_hwnd)
                except Exception:
                    pass

    async def wait_until_logged_in(self):
        """Khởi động/kiểm tra Zalo Desktop đã mở sẵn trên màn hình."""
        await asyncio.to_thread(self._ensure_zalo_running_sync)
        print("✅ Đã kết nối Zalo Desktop thành công!")

    async def go_to_my_cloud(self):
        """Mở hội thoại 'Cloud của tôi' trên Zalo Desktop."""
        if self._current_chat in self.CLOUD_ALIASES:
            return
        await asyncio.to_thread(self._open_chat_sync, "Cloud của tôi", True)

    async def get_latest_cloud_command(self) -> str | None:
        """Đọc ngầm tin nhắn cuối cùng trong 'Cloud của tôi' mà không làm gián đoạn cửa sổ đang dùng."""
        async with self._lock:
            msgs = await asyncio.to_thread(self._read_messages_silent_sync, 3)
            if not msgs:
                return None
            latest = msgs[-1]
            if latest.startswith(self.BOT_PREFIX):
                return None
            return latest

    async def reply_in_cloud(self, text: str):
        """Gửi phản hồi vào 'Cloud của tôi'."""
        async with self._lock:
            if self._current_chat not in self.CLOUD_ALIASES:
                await asyncio.to_thread(self._open_chat_sync, "Cloud của tôi", False)
            await asyncio.to_thread(self._send_text_sync, text, True, True)

    async def send_file_in_cloud(self, file_path: str, caption: str = ""):
        """Gửi ảnh chụp màn hình hoặc tệp tin vào 'Cloud của tôi'."""
        async with self._lock:
            if self._current_chat not in self.CLOUD_ALIASES:
                await asyncio.to_thread(self._open_chat_sync, "Cloud của tôi", False)
            await asyncio.to_thread(self._send_file_sync, file_path, caption)

    async def check_recipient_name(self, contact_name: str) -> str:
        """Xác nhận người nhận trên Zalo Desktop rồi quay lại Cloud của tôi."""
        async with self._lock:
            matched = await asyncio.to_thread(self._open_chat_sync, contact_name, False)
            await asyncio.to_thread(self._open_chat_sync, "Cloud của tôi", True)
            return matched

    async def read_contact_messages(self, contact_name: str, limit: int = 5) -> tuple[str, list[str]]:
        """Mở hội thoại contact_name, đọc tin nhắn gần nhất rồi quay về Cloud của tôi."""
        async with self._lock:
            matched = await asyncio.to_thread(self._open_chat_sync, contact_name, False)
            msgs = await asyncio.to_thread(self._read_messages_silent_sync, limit)
            await asyncio.to_thread(self._open_chat_sync, "Cloud của tôi", True)
            return matched, msgs

    async def send_contact_message(
        self, contact_name: str, content: str, fallback_name: str | None = None
    ) -> str:
        """Mở chat của contact_name, gửi tin nhắn rồi quay về Cloud của tôi."""
        async with self._lock:
            matched = await asyncio.to_thread(self._open_chat_sync, contact_name, False)
            await asyncio.to_thread(self._send_text_sync, content, False, False)
            await asyncio.to_thread(self._open_chat_sync, "Cloud của tôi", True)
            return matched

    async def close(self):
        """Giữ nguyên ứng dụng Zalo Desktop đang đăng nhập khi tắt bot."""
        return