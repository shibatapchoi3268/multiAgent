import os

# Chuyển toàn bộ thư mục tạm và trình duyệt Playwright sang ổ D
os.makedirs(r"D:\temp", exist_ok=True)
os.environ["TEMP"] = r"D:\temp"
os.environ["TMP"] = r"D:\temp"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", r"D:\playwright-browsers")

import asyncio
import base64
import mimetypes
import re
from pathlib import Path

from playwright.async_api import async_playwright, BrowserContext, Locator, Page


class ZaloCloudAgent:
    BOT_PREFIX = "[BOT]"
    CLOUD_ALIASES = {
        "my documents",
        "cloud của tôi",
        "document của tôi",
        "my cloud",
        "truyền file",
    }
    TIMESTAMP_RE = re.compile(r"^\d{1,2}:\d{2}(\s*(AM|PM))?$", re.IGNORECASE)
    STATUS_TEXTS = {"đã gửi", "đã nhận", "đã xem", "đang gửi", "sent", "received", "seen"}
    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )

    def __init__(
        self,
        profile_dir: str = "D:/zalo_profile",
        headless: bool = False,
        cloud_name: str = "My Documents",
    ):
        self.profile_dir = str(Path(profile_dir).resolve())
        self.headless = headless
        self.cloud_name = cloud_name.strip() or "My Documents"
        self._pw = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._lock = asyncio.Lock()
        self._warned_empty = False

    def _is_cloud_label(self, text: str) -> bool:
        cleaned = text.strip().lower()
        if not cleaned:
            return False
        aliases = self.CLOUD_ALIASES | {self.cloud_name.lower()}
        return cleaned in aliases or any(alias in cleaned for alias in aliases)

    async def start(self):
        """Khởi động Chromium hiển thị trực tiếp với profile cố định trên ổ D."""
        if self._page and not self._page.is_closed():
            return
        self._pw = await async_playwright().start()
        try:
            bg_args = [
                "--disable-background-timer-throttling",
                "--disable-backgrounding-occluded-windows",
                "--disable-renderer-backgrounding",
            ]
            launch_kwargs: dict = {
                "user_data_dir": self.profile_dir,
                "headless": self.headless,
                "user_agent": self.USER_AGENT,
            }
            if self.headless:
                launch_kwargs["viewport"] = {"width": 1366, "height": 900}
                launch_kwargs["args"] = bg_args
            else:
                launch_kwargs["args"] = ["--start-maximized", *bg_args]
                launch_kwargs["no_viewport"] = True

            self._context = await self._pw.chromium.launch_persistent_context(**launch_kwargs)

            # Giữ trạng thái trang luôn hoạt động kể cả khi thu nhỏ cửa sổ xuống Taskbar
            await self._context.add_init_script(
                """
                Object.defineProperty(document, 'hidden', { get: () => false });
                Object.defineProperty(document, 'visibilityState', { get: () => 'visible' });
                """
            )

            self._page = self._context.pages[0] if self._context.pages else await self._context.new_page()
            await self._page.goto("https://chat.zalo.me/", wait_until="domcontentloaded")
            await asyncio.sleep(2.5)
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

            await asyncio.sleep(0.6)

    async def wait_until_logged_in(self):
        """Mở cửa sổ trình duyệt hiển thị trực tiếp; tự vào ngay nếu còn phiên hoặc chờ quét QR."""
        await self.start()
        search_box = self._page.locator("#contact-search-input")

        try:
            await search_box.wait_for(state="visible", timeout=6_000)
            await self._dismiss_modals()
            print("✅ Đã đăng nhập Zalo Web thành công!")
            return
        except Exception:
            pass

        print("📷 Vui lòng quét mã QR trên cửa sổ trình duyệt để đăng nhập Zalo Web...")
        await search_box.wait_for(state="visible", timeout=180_000)
        await self._dismiss_modals()
        print("✅ Đã đăng nhập Zalo Web thành công!")

    async def _read_current_header_name(self) -> str:
        """Lấy tên hiển thị của khung chat đang mở ở cột bên phải."""
        header_title = self._page.locator(
            "#header .header-title, header .header-title, #ava_chat_box_view .header-title, .thread-chat__title"
        ).first
        if await header_title.count() > 0:
            raw = (await header_title.inner_text()).strip()
            lines = [line.strip() for line in raw.splitlines() if line.strip()]
            if lines:
                return lines[0]
        return ""

    async def _click_center(self, locator: Locator) -> bool:
        """Bấm vào tâm tọa độ của phần tử."""
        box = await locator.bounding_box()
        if not box or box["width"] <= 0 or box["height"] <= 0:
            return False
        await self._page.mouse.click(box["x"] + box["width"] / 2, box["y"] + box["height"] / 2)
        return True

    async def _js_find_and_click_left_item(self, keywords: list[str], min_y: float = 65.0) -> str | None:
        """Quét trực tiếp DOM ở cột trái (60 <= x <= 410) để tìm phần tử chứa từ khóa và bấm vào."""
        hit = await self._page.evaluate(
            """({ keywords, minY }) => {
                const maxY = window.innerHeight - 35;
                const lowerKws = keywords.map(k => k.toLowerCase().trim()).filter(Boolean);
                const walker = document.createTreeWalker(document.body, NodeFilter.SHOW_TEXT);
                let node;
                while ((node = walker.nextNode())) {
                    const txt = (node.nodeValue || '').trim();
                    if (!txt) continue;
                    const lowerTxt = txt.toLowerCase();
                    if (!lowerKws.some(kw => lowerTxt.includes(kw))) continue;

                    const el = node.parentElement;
                    if (!el) continue;
                    const rect = el.getBoundingClientRect();
                    if (rect.width <= 0 || rect.height <= 0) continue;
                    if (rect.left >= 60 && rect.left <= 410 && rect.top >= minY && rect.top <= maxY) {
                        return {
                            text: txt,
                            x: rect.left + rect.width / 2,
                            y: rect.top + rect.height / 2,
                        };
                    }
                }
                return null;
            }""",
            {"keywords": keywords, "minY": min_y},
        )
        if hit:
            await self._page.mouse.click(hit["x"], hit["y"])
            await asyncio.sleep(1.0)
            return hit["text"]
        return None

    async def _probe_left_rail_cloud_icon(self) -> str | None:
        """Thử bấm các nút chức năng phía dưới thanh menu dọc ngoài cùng bên trái (x < 64) để mở Cloud / My Documents."""
        points = await self._page.evaluate(
            """() => {
                const maxBottom = window.innerHeight - 35;
                const nodes = Array.from(document.querySelectorAll('div, button, a, i'));
                const coords = [];
                for (const el of nodes) {
                    const rect = el.getBoundingClientRect();
                    if (
                        rect.left >= 6 && rect.right <= 62 &&
                        rect.top >= 260 && rect.bottom <= maxBottom &&
                        rect.width >= 20 && rect.width <= 54 &&
                        rect.height >= 20 && rect.height <= 54
                    ) {
                        const cx = Math.round(rect.left + rect.width / 2);
                        const cy = Math.round(rect.top + rect.height / 2);
                        if (!coords.some(p => Math.abs(p.y - cy) < 18)) {
                            coords.push({ x: cx, y: cy });
                        }
                    }
                }
                return coords.sort((a, b) => b.y - a.y);
            }"""
        )

        for pt in points:
            await self._page.mouse.click(pt["x"], pt["y"])
            await asyncio.sleep(0.9)
            header = await self._read_current_header_name()
            if header and self._is_cloud_label(header):
                return header
            await self._page.keyboard.press("Escape")
            await self._dismiss_modals()

        return None

    async def _get_top_conversation_snapshot(self) -> dict | None:
        """Lấy thông tin hội thoại đang nằm trên cùng danh sách chat bên trái (dưới thanh lọc)."""
        return await self._page.evaluate(
            """() => {
                const items = Array.from(
                    document.querySelectorAll("[id^='friend-item-'], [id^='group-item-'], .conv-item")
                );
                let best = null;
                for (const el of items) {
                    const rect = el.getBoundingClientRect();
                    if (rect.width <= 0 || rect.height <= 0) continue;
                    if (rect.left >= 55 && rect.left <= 380 && rect.top >= 90 && rect.top <= 240) {
                        if (!best || rect.top < best.top) {
                            best = {
                                top: rect.top,
                                x: rect.left + rect.width / 2,
                                y: rect.top + rect.height / 2,
                                text: (el.innerText || '').trim(),
                            };
                        }
                    }
                }
                return best;
            }"""
        )

    async def _wait_for_incoming_cloud_thread(self) -> str:
        """Nếu Zalo Web chưa hiển thị My Documents, chờ bạn bấm chọn trên trình duyệt hoặc gửi 1 tin từ điện thoại."""
        print(
            "⏳ Zalo Web chưa hiển thị sẵn 'My Documents'.\n"
            "👉 Bạn có thể bấm chọn trực tiếp 'My Documents' trên cửa sổ trình duyệt đang mở, hoặc gửi 1 tin bất kỳ từ điện thoại — bot sẽ tự nhận diện ngay!"
        )
        baseline = await self._get_top_conversation_snapshot()
        base_text = (baseline or {}).get("text", "")

        while True:
            await asyncio.sleep(2.0)
            # Nếu bạn tự bấm chọn hội thoại trực tiếp trên cửa sổ trình duyệt
            header = await self._read_current_header_name()
            if header and self._is_cloud_label(header):
                self.cloud_name = header
                return header

            try:
                await self._page.evaluate("() => window.dispatchEvent(new Event('focus'))")
            except Exception:
                pass

            current = await self._get_top_conversation_snapshot()
            if not current:
                continue

            if current["text"] != base_text:
                await self._page.mouse.click(current["x"], current["y"])
                await asyncio.sleep(1.0)
                header = await self._read_current_header_name()
                if header:
                    self.cloud_name = header
                    return header

    async def _search_and_select(self, search_term: str, match_keywords: list[str], strict: bool = False) -> bool:
        """Gõ từ khóa vào #contact-search-input và bấm chọn kết quả khớp."""
        clean_term = search_term.splitlines()[0].strip()
        if not clean_term:
            return False

        await self._dismiss_modals()

        search_box = self._page.locator("#contact-search-input")
        if await search_box.count() == 0 or not await search_box.is_visible():
            msg_tab = self._page.locator("[data-id='div_Main_TabMsg']").first
            if await msg_tab.count() > 0 and await msg_tab.is_visible():
                await self._click_center(msg_tab)
                await asyncio.sleep(0.4)

        await search_box.wait_for(state="visible", timeout=10_000)
        await self._click_center(search_box)
        await asyncio.sleep(0.15)
        await self._page.keyboard.press("Control+A")
        await self._page.keyboard.press("Backspace")
        await asyncio.sleep(0.2)
        await self._page.keyboard.type(clean_term, delay=45)
        await asyncio.sleep(1.8)

        await self._dismiss_modals()

        if await self._js_find_and_click_left_item(match_keywords, min_y=110.0):
            return True

        if strict:
            await self._click_center(search_box)
            await self._page.keyboard.press("Control+A")
            await self._page.keyboard.press("Backspace")
            await self._page.keyboard.press("Escape")
            await asyncio.sleep(0.4)
            return False

        result_selectors = (
            "[id^='friend-item-'], "
            "[id^='group-item-'], "
            "[id^='search-item-'], "
            ".global-search-item, "
            ".search-result-item, "
            ".conv-item"
        )
        candidates = self._page.locator(result_selectors)
        count = await candidates.count()
        for i in range(count):
            item = candidates.nth(i)
            if not await item.is_visible():
                continue
            box = await item.bounding_box()
            if box and box["y"] >= 115.0:
                if await self._click_center(item):
                    await asyncio.sleep(1.0)
                    return True

        await self._page.keyboard.press("Escape")
        return False

    async def _open_chat(self, contact_name: str, fallback_name: str | None = None) -> str:
        """Tìm và mở hội thoại, trả về tên hiển thị thực tế của cuộc trò chuyện."""
        clean_target = contact_name.splitlines()[0].strip()
        is_cloud_target = self._is_cloud_label(clean_target)

        if is_cloud_target:
            cloud_keywords = list(dict.fromkeys([
                self.cloud_name,
                "My Documents",
                "Cloud của tôi",
                "Document của tôi",
                "My Cloud",
            ]))

            # Bước 1: Quét trực tiếp danh sách hội thoại đang hiện ở cột trái
            if await self._js_find_and_click_left_item(cloud_keywords, min_y=95.0):
                header_name = await self._read_current_header_name()
                if not header_name or self._is_cloud_label(header_name):
                    return header_name or self.cloud_name

            # Bước 2: Thử bấm biểu tượng Cloud / My Documents trên thanh công cụ dọc bên trái
            probed_header = await self._probe_left_rail_cloud_icon()
            if probed_header:
                return probed_header

            # Bước 3: Cuộn danh sách hội thoại bên trái xuống để tìm My Documents
            for _ in range(4):
                await self._page.mouse.move(220, 350)
                await self._page.mouse.wheel(0, 420)
                await asyncio.sleep(0.5)
                if await self._js_find_and_click_left_item(cloud_keywords, min_y=95.0):
                    header_name = await self._read_current_header_name()
                    if not header_name or self._is_cloud_label(header_name):
                        return header_name or self.cloud_name

            for _ in range(4):
                await self._page.mouse.wheel(0, -500)
            await asyncio.sleep(0.3)

            # Bước 4: Tìm trong ô tìm kiếm Zalo Web
            for search_kw in ("My Documents", "Documents", "Cloud của tôi", "Cloud"):
                if await self._search_and_select(search_kw, cloud_keywords, strict=True):
                    header_name = await self._read_current_header_name()
                    if not header_name or self._is_cloud_label(header_name):
                        return header_name or self.cloud_name

            # Bước 5: Chờ bạn bấm chọn trên cửa sổ trình duyệt hoặc gửi 1 tin từ điện thoại
            return await self._wait_for_incoming_cloud_thread()

        opened = await self._search_and_select(clean_target, [clean_target], strict=False)
        if not opened and fallback_name and fallback_name.strip() != clean_target:
            fb = fallback_name.strip()
            opened = await self._search_and_select(fb, [fb], strict=False)

        if not opened:
            raise ValueError(f"Không tìm thấy liên hệ '{clean_target}' trên Zalo.")

        header_name = await self._read_current_header_name()
        if self._is_cloud_label(header_name):
            raise ValueError(f"Không mở được hội thoại của '{clean_target}' (vẫn đang ở {header_name}).")

        return header_name or clean_target

    async def go_to_my_cloud(self):
        """Quay về hội thoại 'My Documents' / 'Cloud của tôi' để tiếp tục lắng nghe lệnh."""
        await self._dismiss_modals()
        current = await self._read_current_header_name()
        if self._is_cloud_label(current):
            return
        matched = await self._open_chat(self.cloud_name)
        print(f"📌 Đã khóa vào hội thoại: [{matched}]")

    async def _get_bottom_messages(self, limit: int = 5) -> list[str]:
        """Trích xuất các tin nhắn văn bản ở cuối khung chat hiện tại."""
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
        results: list[str] = []
        for i in range(start_idx, count):
            txt = (await msg_locator.nth(i).inner_text()).strip()
            if not txt:
                continue
            if self.TIMESTAMP_RE.match(txt) or txt.lower() in self.STATUS_TEXTS:
                continue
            if not results or results[-1] != txt:
                results.append(txt)
        return results[-limit:]

    async def get_latest_cloud_command(self) -> str | None:
        """Lấy tin nhắn cuối cùng trong 'My Documents' / 'Cloud của tôi' (bỏ qua tin của bot)."""
        async with self._lock:
            try:
                await self._page.evaluate("() => window.dispatchEvent(new Event('focus'))")
            except Exception:
                pass

            current_header = await self._read_current_header_name()
            if current_header and not self._is_cloud_label(current_header):
                await self.go_to_my_cloud()

            msgs = await self._get_bottom_messages(limit=3)
            if not msgs:
                if not self._warned_empty:
                    print("⚠️ Chưa đọc được dòng tin nhắn nào trong khung chat. Hãy thử gửi 1 tin mới từ điện thoại.")
                    self._warned_empty = True
                return None

            self._warned_empty = False
            latest = msgs[-1]
            if latest.startswith(self.BOT_PREFIX):
                return None
            return latest

    async def _send_cloud_text_unlocked(self, text: str):
        """Gửi văn bản vào khung chat đang mở (dùng nội bộ khi đã giữ khóa)."""
        await self._dismiss_modals()
        formatted = f"{self.BOT_PREFIX} {text}"
        input_box = self._page.locator("#richInput, div[contenteditable='true']").last
        await input_box.wait_for(state="visible", timeout=8_000)
        await input_box.click(force=True)
        await self._page.keyboard.insert_text(formatted)
        await asyncio.sleep(0.3)
        await self._page.keyboard.press("Enter")
        await asyncio.sleep(0.8)

    async def reply_in_cloud(self, text: str):
        """Gửi phản hồi vào 'My Documents' / 'Cloud của tôi' kèm tiền tố chống lặp."""
        async with self._lock:
            await self.go_to_my_cloud()
            await self._send_cloud_text_unlocked(text)

    async def _attach_via_toolbar_chooser(self, abs_path: str) -> bool:
        """Tìm nút đính kèm/hình ảnh trên thanh công cụ chat và nạp tệp qua FileChooser."""
        attach_candidates = self._page.locator(
            "[data-id='btn_Chat_Photo'], "
            "[data-id='btn_Chat_File'], "
            "[data-translate-title='STR_SEND_PHOTO'], "
            "[data-translate-title='STR_SEND_FILE'], "
            "[data-translate-title*='File' i], "
            "[data-translate-title*='đính kèm' i], "
            "[data-translate-title*='hình ảnh' i], "
            ".fa-paperclip"
        )
        total = await attach_candidates.count()
        for idx in range(total):
            btn = attach_candidates.nth(idx)
            if not await btn.is_visible():
                continue
            try:
                async with self._page.expect_file_chooser(timeout=2500) as fc_info:
                    await btn.click(force=True)
                file_chooser = await fc_info.value
                await file_chooser.set_files(abs_path)
                return True
            except Exception:
                continue
        return False

    async def _attach_via_clipboard_paste(self, abs_path: str):
        """Giải mã Base64 trực tiếp thành File và dán vào khung chat (không bị chặn CSP)."""
        mime_type, _ = mimetypes.guess_type(abs_path)
        mime_type = mime_type or "application/octet-stream"
        file_name = Path(abs_path).name
        b64_data = base64.b64encode(Path(abs_path).read_bytes()).decode("ascii")

        await self._page.evaluate(
            """({ b64, fileName, mimeType }) => {
                const binStr = atob(b64);
                const bytes = new Uint8Array(binStr.length);
                for (let i = 0; i < binStr.length; i++) {
                    bytes[i] = binStr.charCodeAt(i);
                }
                const file = new File([bytes], fileName, { type: mimeType });
                const dt = new DataTransfer();
                dt.items.add(file);

                const inputEl = document.querySelector("#richInput, div[contenteditable='true']");
                if (inputEl) {
                    inputEl.focus();
                    inputEl.dispatchEvent(new ClipboardEvent("paste", {
                        bubbles: true,
                        cancelable: true,
                        clipboardData: dt,
                    }));
                    return;
                }

                const dropTarget = document.querySelector("#messageViewContainer") || document.body;
                dropTarget.dispatchEvent(new DragEvent("drop", {
                    bubbles: true,
                    cancelable: true,
                    dataTransfer: dt,
                }));
            }""",
            {"b64": b64_data, "fileName": file_name, "mimeType": mime_type},
        )

    async def send_file_in_cloud(self, file_path: str, caption: str = ""):
        """Gửi ảnh chụp màn hình hoặc tệp tin từ laptop vào 'My Documents' / 'Cloud của tôi'."""
        abs_path = str(Path(file_path).resolve())
        if not os.path.exists(abs_path):
            raise FileNotFoundError(f"Không tìm thấy tệp: {abs_path}")

        async with self._lock:
            await self.go_to_my_cloud()

            attached = False
            file_inputs = self._page.locator("input[type='file']")
            if await file_inputs.count() > 0:
                await file_inputs.last.set_input_files(abs_path)
                attached = True

            if not attached:
                attached = await self._attach_via_toolbar_chooser(abs_path)

            if not attached:
                await self._attach_via_clipboard_paste(abs_path)

            await asyncio.sleep(1.5)

            preview_send = self._page.locator(
                "[data-id='btn_Chat_Send'], "
                ".send-msg-btn, "
                "[data-translate-inner='STR_SEND'], "
                ".chat-input-preview__btn-send"
            ).last
            if await preview_send.count() > 0 and await preview_send.is_visible():
                await preview_send.click(force=True)
            else:
                input_box = self._page.locator("#richInput, div[contenteditable='true']").last
                if await input_box.count() > 0:
                    await input_box.click(force=True)
                    await self._page.keyboard.press("Enter")

            await asyncio.sleep(1.2)

            if caption:
                await self._send_cloud_text_unlocked(caption)

    async def check_recipient_name(self, contact_name: str) -> str:
        """Kiểm tra tên hiển thị đầy đủ của người nhận rồi quay lại My Documents / Cloud của tôi."""
        async with self._lock:
            matched_name = await self._open_chat(contact_name)
            await self.go_to_my_cloud()
            return matched_name

    async def read_contact_messages(self, contact_name: str, limit: int = 5) -> tuple[str, list[str]]:
        """Mở chat của contact_name, đọc tin nhắn gần nhất rồi quay về My Documents / Cloud của tôi."""
        async with self._lock:
            matched_name = await self._open_chat(contact_name)
            msgs = await self._get_bottom_messages(limit=limit)
            await self.go_to_my_cloud()
            return matched_name, msgs

    async def send_contact_message(
        self, contact_name: str, content: str, fallback_name: str | None = None
    ) -> str:
        """Mở chat của contact_name, gửi tin nhắn rồi quay về My Documents / Cloud của tôi."""
        async with self._lock:
            matched_name = await self._open_chat(contact_name, fallback_name=fallback_name)
            await self._dismiss_modals()
            input_box = self._page.locator("#richInput, div[contenteditable='true']").last
            await input_box.wait_for(state="visible", timeout=8_000)
            await input_box.click(force=True)
            await self._page.keyboard.insert_text(content)
            await asyncio.sleep(0.3)
            await self._page.keyboard.press("Enter")
            await asyncio.sleep(1.0)
            await self.go_to_my_cloud()
            return matched_name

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