import os

# Chuyển toàn bộ thư mục tạm và trình duyệt Playwright sang ổ D
os.makedirs(r"D:\temp", exist_ok=True)
os.environ["TEMP"] = r"D:\temp"
os.environ["TMP"] = r"D:\temp"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", r"D:\playwright-browsers")

import asyncio
import re
from pathlib import Path
from playwright.async_api import async_playwright, BrowserContext, Locator, Page


class ZaloWebAgent:
    TIMESTAMP_RE = re.compile(r"^\d{1,2}:\d{2}(\s*(AM|PM))?$", re.IGNORECASE)
    STATUS_TEXTS = {"đã gửi", "đã nhận", "đã xem", "đang gửi", "sent", "received", "seen"}
    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )

    def __init__(self, profile_dir: str = "./zalo_profile", headless: bool = False):
        self.profile_dir = str(Path(profile_dir).resolve())
        self.headless = headless
        self._pw = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._lock = asyncio.Lock()

    async def start(self):
        """Khởi động trình duyệt với profile cố định để giữ phiên đăng nhập."""
        if self._page and not self._page.is_closed():
            return
        self._pw = await async_playwright().start()
        try:
            self._context = await self._pw.chromium.launch_persistent_context(
                user_data_dir=self.profile_dir,
                headless=self.headless,
                viewport={"width": 1280, "height": 800},
                user_agent=self.USER_AGENT,
                args=[
                    "--disable-background-timer-throttling",
                    "--disable-backgrounding-occluded-windows",
                    "--disable-renderer-backgrounding",
                ],
            )
            await self._context.add_init_script(
                """
                Object.defineProperty(document, 'hidden', { get: () => false });
                Object.defineProperty(document, 'visibilityState', { get: () => 'visible' });
                """
            )
            self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
            await self._page.goto("https://chat.zalo.me/", wait_until="domcontentloaded")
            await asyncio.sleep(2.5)
            await self._dismiss_modals()
        except Exception:
            await self.close()
            raise

    async def _dismiss_modals(self):
        """Tự động đóng các hộp thoại popup của Zalo Web (Đồng bộ tin nhắn, PIN, quảng cáo...)."""
        if not self._page or self._page.is_closed():
            return

        for _ in range(3):
            modal = self._page.locator(".zl-modal").first
            if await modal.count() == 0 or not await modal.is_visible():
                break

            close_candidates = self._page.locator(
                ".zl-modal [data-translate-inner='STR_LATER'], "
                ".zl-modal [data-translate-inner='STR_SKIP'], "
                ".zl-modal [data-translate-inner='STR_CLOSE'], "
                ".zl-modal .zl-modal__header__right__close-icon, "
                ".zl-modal [icon='close'], "
                ".zl-modal button:has-text('Để sau'), "
                ".zl-modal button:has-text('Bỏ qua'), "
                ".zl-modal button:has-text('Đóng'), "
                ".zl-modal button:has-text('Later'), "
                ".zl-modal button:has-text('Skip')"
            )
            clicked = False
            total = await close_candidates.count()
            for i in range(total):
                btn = close_candidates.nth(i)
                if await btn.is_visible():
                    try:
                        await btn.click(force=True, timeout=2000)
                        clicked = True
                        break
                    except Exception:
                        continue

            if not clicked:
                await self._page.keyboard.press("Escape")

            await asyncio.sleep(0.5)

    async def is_logged_in(self) -> bool:
        """Kiểm tra xem Zalo Web đã đăng nhập hay đang chờ quét QR."""
        await self.start()
        search_box = self._page.locator("#contact-search-input")
        try:
            await search_box.wait_for(state="visible", timeout=5000)
            await self._dismiss_modals()
            return True
        except Exception:
            return False

    async def screenshot_bytes(self) -> bytes:
        await self.start()
        return await self._page.screenshot(type="png")

    async def _open_conversation(self, contact_name: str):
        """Tìm kiếm và mở đúng khung chat với người nhận."""
        clean_name = contact_name.splitlines()[0].strip()
        if not clean_name:
            raise ValueError("Tên người nhận không được để trống.")

        await self._dismiss_modals()

        search_box = self._page.locator("#contact-search-input")
        await search_box.wait_for(state="visible", timeout=10000)
        await search_box.click(force=True)
        await search_box.focus()
        await self._page.keyboard.press("Control+A")
        await self._page.keyboard.press("Backspace")
        await asyncio.sleep(0.2)
        await search_box.press_sequentially(clean_name, delay=35)
        await asyncio.sleep(1.5)

        await self._dismiss_modals()

        candidates = self._page.locator(
            "[id^='friend-item-'], "
            "[id^='group-item-'], "
            "[id^='search-item-'], "
            ".global-search-item, "
            ".search-result-item, "
            ".conv-item"
        )
        count = await candidates.count()
        name_lower = clean_name.lower()
        first_visible: Locator | None = None

        for i in range(count):
            item = candidates.nth(i)
            if not await item.is_visible():
                continue
            box = await item.bounding_box()
            if not box or box["y"] < 105:
                continue
            if first_visible is None:
                first_visible = item
            txt = (await item.inner_text()).strip().lower()
            if name_lower in txt:
                await item.click(force=True)
                await asyncio.sleep(1.2)
                return

        if first_visible is not None:
            await first_visible.click(force=True)
            await asyncio.sleep(1.2)
            return

        raise ValueError(f"Không tìm thấy liên hệ '{clean_name}' trên Zalo Web.")

    async def read_recent_messages(self, contact_name: str, limit: int = 5) -> tuple[list[str], bytes]:
        """Đọc các tin nhắn gần nhất và trả kèm ảnh chụp khung chat."""
        async with self._lock:
            await self.start()
            if not await self.is_logged_in():
                raise RuntimeError("Zalo Web chưa đăng nhập. Hãy quét mã QR trên máy tính hoặc dùng lệnh /qr.")

            await self._open_conversation(contact_name)

            primary_locator = self._page.locator(
                "#messageViewContainer [data-id='div_SentMsg_Text'], "
                "#messageViewContainer [data-id='div_ReceivedMsg_Text'], "
                "#messageViewContainer [data-component='message-text']"
            )
            msg_locator = (
                primary_locator
                if await primary_locator.count() > 0
                else self._page.locator("#messageViewContainer .card--text .text, #messageViewContainer .text")
            )

            count = await msg_locator.count()
            start_idx = max(0, count - (limit * 2))

            messages: list[str] = []
            for i in range(start_idx, count):
                txt = (await msg_locator.nth(i).inner_text()).strip()
                if not txt:
                    continue
                if self.TIMESTAMP_RE.match(txt) or txt.lower() in self.STATUS_TEXTS:
                    continue
                if not messages or messages[-1] != txt:
                    messages.append(txt)

            shot = await self._page.screenshot(type="png")
            return messages[-limit:], shot

    async def preview_recipient(self, contact_name: str) -> bytes:
        """Mở sẵn khung chat và chụp ảnh để người dùng xác nhận đúng người trước khi gửi."""
        async with self._lock:
            await self.start()
            if not await self.is_logged_in():
                raise RuntimeError("Zalo Web chưa đăng nhập. Hãy quét mã QR trước.")
            await self._open_conversation(contact_name)
            return await self._page.screenshot(type="png")

    async def send_to_opened_chat(self, message: str) -> bytes:
        """Gửi tin nhắn vào khung chat đang mở sau khi người dùng đã xác nhận."""
        async with self._lock:
            await self._dismiss_modals()
            input_box = self._page.locator("#richInput, div[contenteditable='true']").last
            await input_box.wait_for(state="visible", timeout=8000)
            await input_box.click(force=True)

            # Dùng insert_text + Shift+Enter để tin nhắn nhiều dòng không bị gửi tách lẻ
            lines = message.splitlines() or [message]
            for idx, line in enumerate(lines):
                if idx > 0:
                    await self._page.keyboard.press("Shift+Enter")
                if line:
                    await self._page.keyboard.insert_text(line)

            await asyncio.sleep(0.25)
            await self._page.keyboard.press("Enter")
            await asyncio.sleep(1.0)
            return await self._page.screenshot(type="png")

    async def close(self):
        if self._context:
            try:
                await self._context.close()
            except Exception:
                pass
            self._context = None
        if self._pw:
            try:
                await self._pw.stop()
            except Exception:
                pass
            self._pw = None
        self._page = None