import os
import subprocess
import webbrowser
from pathlib import Path
from PIL import ImageGrab
import psutil


class PCControlAgent:
    """Tác nhân thực thi các thao tác hệ thống, tệp tin và ứng dụng trên Windows."""

    APP_ALIASES = {
        "chrome": "chrome",
        "edge": "msedge",
        "word": "winword",
        "excel": "excel",
        "powerpoint": "powerpnt",
        "notepad": "notepad",
        "calculator": "calc",
        "máy tính": "calc",
        "paint": "mspaint",
        "explorer": "explorer",
        "cmd": "cmd",
        "powershell": "powershell",
        "vscode": "code",
        "vs code": "code",
        "zalo": os.path.expandvars(r"%LOCALAPPDATA%\Programs\Zalo\Zalo.exe"),
    }

    SKIP_DIRS = {".git", "node_modules", "__pycache__", "venv", ".venv", "$RECYCLE.BIN", "System Volume Information"}

    @staticmethod
    def take_screenshot(save_path: str = "D:/zalo_profile/latest_screen.png") -> str:
        """Chụp toàn màn hình Windows và lưu thành file PNG."""
        Path(save_path).parent.mkdir(parents=True, exist_ok=True)
        img = ImageGrab.grab(all_screens=True)
        img.save(save_path, "PNG")
        return str(Path(save_path).resolve())

    @staticmethod
    def get_system_status() -> str:
        """Lấy thông tin CPU, RAM, pin và dung lượng ổ đĩa."""
        cpu = psutil.cpu_percent(interval=0.5)
        ram = psutil.virtual_memory()
        disk_c = psutil.disk_usage("C:\\")
        lines = [
            f"• CPU: {cpu}%",
            f"• RAM: {ram.percent}% ({ram.used / (1024**3):.1f}/{ram.total / (1024**3):.1f} GB)",
            f"• Ổ C trống: {disk_c.free / (1024**3):.1f} GB / {disk_c.total / (1024**3):.1f} GB",
        ]
        if os.path.exists("D:\\"):
            disk_d = psutil.disk_usage("D:\\")
            lines.append(f"• Ổ D trống: {disk_d.free / (1024**3):.1f} GB / {disk_d.total / (1024**3):.1f} GB")

        battery = psutil.sensors_battery()
        if battery:
            plug_status = "đang cắm sạc" if battery.power_plugged else "đang dùng pin"
            lines.append(f"• Pin: {battery.percent}% ({plug_status})")
        return "\n".join(lines)

    @classmethod
    def open_target(cls, target: str) -> str:
        """Mở ứng dụng Windows, đường dẫn thư mục/file hoặc trang web."""
        clean = target.strip()
        lower = clean.lower()

        # 1. Nếu là đường dẫn URL
        if lower.startswith(("http://", "https://", "www.")):
            url = clean if lower.startswith("http") else f"https://{clean}"
            webbrowser.open(url)
            return f"Đã mở trang web: {url}"

        # 2. Nếu là đường dẫn file/thư mục có thật trên máy
        if os.path.exists(clean):
            os.startfile(clean)
            return f"Đã mở: {clean}"

        # 3. Nếu khớp tên ứng dụng quen thuộc
        for alias, cmd in cls.APP_ALIASES.items():
            if alias in lower:
                subprocess.Popen(cmd, shell=True)
                return f"Đã khởi chạy ứng dụng: {alias.upper()}"

        # 4. Mặc định mở tìm kiếm Google trên trình duyệt
        search_url = f"https://www.google.com/search?q={clean.replace(' ', '+')}"
        webbrowser.open(search_url)
        return f"Đã mở trình duyệt tìm kiếm: '{clean}'"

    @classmethod
    def search_files(cls, keyword: str, max_results: int = 8) -> list[str]:
        """Tìm tệp tin theo từ khóa trên ổ D và các thư mục cá nhân chính."""
        kw = keyword.strip().lower()
        user_home = Path.home()
        roots = [
            Path("D:/"),
            user_home / "Desktop",
            user_home / "Documents",
            user_home / "Downloads",
        ]
        matches: list[str] = []
        for root in roots:
            if not root.exists():
                continue
            for dirpath, dirnames, filenames in os.walk(root):
                dirnames[:] = [d for d in dirnames if d not in cls.SKIP_DIRS]
                for fname in filenames:
                    if kw in fname.lower():
                        matches.append(str(Path(dirpath) / fname))
                        if len(matches) >= max_results:
                            return matches
        return matches

    @staticmethod
    def power_action(mode: str) -> str:
        """Thực hiện khóa màn hình, sleep hoặc hẹn giờ tắt máy."""
        if mode == "lock":
            subprocess.run("rundll32.exe user32.dll,LockWorkStation", shell=True)
            return "Đã khóa màn hình Windows."
        if mode == "sleep":
            subprocess.run("rundll32.exe powrprof.dll,SetSuspendState 0,1,0", shell=True)
            return "Laptop đang chuyển sang chế độ Sleep."
        if mode == "shutdown":
            subprocess.run("shutdown /s /t 60", shell=True)
            return "Laptop sẽ tắt sau 60 giây (nhắn 'hủy tắt máy' để dừng)."
        if mode == "cancel_shutdown":
            subprocess.run("shutdown /a", shell=True)
            return "Đã hủy lệnh tắt máy."
        return "Lệnh nguồn không hợp lệ."

    @staticmethod
    def run_powershell(command: str) -> str:
        """Chạy lệnh PowerShell trên Windows và trả về kết quả đầu ra."""
        completed = subprocess.run(
            ["powershell", "-NoProfile", "-Command", command],
            capture_output=True,
            text=True,
            timeout=25,
            encoding="utf-8",
            errors="replace",
        )
        output = (completed.stdout or completed.stderr or "").strip()
        if not output:
            return "(Lệnh đã thực thi xong, không có nội dung xuất ra)"
        return output[:1500]