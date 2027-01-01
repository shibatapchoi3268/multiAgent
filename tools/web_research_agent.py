import os

# Chuyển toàn bộ thư mục tạm và trình duyệt Playwright sang ổ D
os.makedirs(r"D:\temp", exist_ok=True)
os.environ["TEMP"] = r"D:\temp"
os.environ["TMP"] = r"D:\temp"
os.environ.setdefault("PLAYWRIGHT_BROWSERS_PATH", r"D:\playwright-browsers")

import asyncio
import json
import re
import urllib.request
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, quote_plus, unquote, urlparse

from playwright.async_api import BrowserContext, async_playwright
from core.llm import invoke_llm, llm_role


class WebResearchAgent:
    """Tác nhân tìm kiếm hình ảnh và nghiên cứu thông tin trên web kèm link & ảnh minh họa."""

    USER_AGENT = (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36"
    )

    RESEARCH_PROMPT = """Bạn là Chuyên viên Nghiên cứu Thông tin (Web Research Agent) giao tiếp bằng Tiếng Việt.
Dựa trên dữ liệu thực tế vừa thu thập được từ các trang web bên dưới, hãy tổng hợp câu trả lời chính xác, súc tích và dễ đọc trên điện thoại.

Quy tắc định dạng bắt buộc (để hiển thị đẹp trên Zalo):
1. Không dùng cú pháp Markdown phức tạp như [tên](link) hoặc bảng biểu; hãy viết URL trần (ví dụ: https://...) trên dòng riêng để Zalo tự động tạo liên kết bấm được.
2. Trình bày theo bố cục 2 phần rõ ràng:
  - Phần 1: TÓM TẮT KẾT QUẢ (các ý chính, số liệu, thông tin mới nhất rút ra từ nguồn).
  - Phần 2: NGUỒN THAM KHẢO (liệt kê tiêu đề từng trang và đường link https://... tương ứng).
3. Chỉ tổng hợp dựa trên thông tin có trong dữ liệu cung cấp, không tự suy diễn thêm."""

    @staticmethod
    def _decode_ddg_url(raw_href: str) -> str:
        """Giải mã link chuyển hướng //duckduckgo.com/l/?uddg=... thành URL thật."""
        href = raw_href.strip()
        if href.startswith("//"):
            href = "https:" + href
        if "duckduckgo.com/l/" in href:
            parsed = urlparse(href)
            uddg = parse_qs(parsed.query).get("uddg", [])
            if uddg:
                return unquote(uddg[0])
        return href

    @staticmethod
    def _detect_image_ext(data: bytes, content_type: str = "") -> str | None:
        """Kiểm tra dữ liệu tải về có đúng là file ảnh hợp lệ hay không."""
        if len(data) < 4096:  # Bỏ qua ảnh lỗi hoặc icon quá nhỏ (< 4KB)
            return None
        if data.startswith(b"\xff\xd8\xff"):
            return ".jpg"
        if data.startswith(b"\x89PNG\r\n\x1a\n"):
            return ".png"
        if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
            return ".webp"
        ct = content_type.lower()
        if "jpeg" in ct or "jpg" in ct:
            return ".jpg"
        if "png" in ct:
            return ".png"
        if "webp" in ct:
            return ".webp"
        return None

    @classmethod
    def _download_image(cls, img_url: str, save_stem: str) -> str | None:
        """Tải trực tiếp file ảnh từ URL về ổ D."""
        try:
            req = urllib.request.Request(
                img_url,
                headers={"User-Agent": cls.USER_AGENT, "Accept": "image/*,*/*;q=0.8"},
            )
            with urllib.request.urlopen(req, timeout=10) as resp:
                data = resp.read(8 * 1024 * 1024)  # Giới hạn tối đa 8MB/ảnh
                ext = cls._detect_image_ext(data, resp.headers.get("Content-Type", ""))
                if not ext:
                    return None
                out_path = Path(f"{save_stem}{ext}")
                out_path.parent.mkdir(parents=True, exist_ok=True)
                out_path.write_bytes(data)
                return str(out_path.resolve())
        except Exception:
            return None

    @staticmethod
    def _search_ddgs_text(query: str, max_results: int = 5) -> list[dict[str, str]]:
        """Tìm kiếm bài viết qua thư viện ddgs."""
        from ddgs import DDGS

        results: list[dict[str, str]] = []
        with DDGS() as ddgs:
            for item in ddgs.text(query, region="wt-wt", safesearch="moderate", max_results=max_results):
                href = str(item.get("href") or "").strip()
                title = str(item.get("title") or "").strip()
                body = str(item.get("body") or "").strip()
                if href.startswith("http"):
                    results.append({"title": title, "href": href, "body": body})
        return results

    @staticmethod
    def _search_ddgs_images(query: str, max_results: int = 8) -> list[dict[str, str]]:
        """Tìm kiếm hình ảnh trực tiếp qua thư viện ddgs."""
        from ddgs import DDGS

        results: list[dict[str, str]] = []
        with DDGS() as ddgs:
            for item in ddgs.images(query, region="wt-wt", safesearch="moderate", max_results=max_results):
                img_url = str(item.get("image") or "").strip()
                page_url = str(item.get("url") or img_url).strip()
                title = str(item.get("title") or query).strip()
                if img_url.startswith("http"):
                    results.append({"title": title, "image": img_url, "url": page_url})
        return results

    @classmethod
    async def _fallback_text_search(cls, context: BrowserContext, query: str, max_results: int = 4) -> list[dict[str, str]]:
        """Dự phòng tìm kiếm văn bản qua DuckDuckGo HTML (đã giải mã uddg) và Bing."""
        page = await context.new_page()
        results: list[dict[str, str]] = []
        try:
            # 1. Thử DuckDuckGo HTML
            ddg_url = f"https://html.duckduckgo.com/html/?q={quote_plus(query)}"
            await page.goto(ddg_url, wait_until="domcontentloaded", timeout=15_000)
            await asyncio.sleep(1.0)
            links = page.locator(".result__title a.result__a")
            snippets = page.locator(".result__snippet")
            count = min(await links.count(), max_results)
            for i in range(count):
                title = (await links.nth(i).inner_text()).strip()
                raw_href = await links.nth(i).get_attribute("href") or ""
                href = cls._decode_ddg_url(raw_href)
                body = (await snippets.nth(i).inner_text()).strip() if i < await snippets.count() else ""
                if href.startswith("http") and "duckduckgo.com" not in href:
                    results.append({"title": title, "href": href, "body": body})

            # 2. Nếu DuckDuckGo không trả kết quả, chuyển sang Bing
            if not results:
                bing_url = f"https://www.bing.com/search?q={quote_plus(query)}"
                await page.goto(bing_url, wait_until="domcontentloaded", timeout=15_000)
                await asyncio.sleep(1.2)
                b_items = page.locator("li.b_algo")
                b_count = min(await b_items.count(), max_results)
                for i in range(b_count):
                    item = b_items.nth(i)
                    a_tag = item.locator("h2 a").first
                    if await a_tag.count() == 0:
                        continue
                    title = (await a_tag.inner_text()).strip()
                    href = (await a_tag.get_attribute("href") or "").strip()
                    p_tag = item.locator(".b_caption p").first
                    body = (await p_tag.inner_text()).strip() if await p_tag.count() > 0 else ""
                    if href.startswith("http"):
                        results.append({"title": title, "href": href, "body": body})
        finally:
            await page.close()
        return results

    @classmethod
    async def _fallback_bing_images(
        cls, context: BrowserContext, query: str, output_dir: str, max_images: int = 3
    ) -> tuple[list[dict[str, str]], str | None]:
        """Dự phòng tìm kiếm ảnh qua Bing Images và chụp ảnh trang kết quả."""
        page = await context.new_page()
        await page.set_viewport_size({"width": 1280, "height": 800})
        hits: list[dict[str, str]] = []
        gallery_shot: str | None = None
        try:
            url = f"https://www.bing.com/images/search?q={quote_plus(query)}&form=HDRSC2"
            await page.goto(url, wait_until="domcontentloaded", timeout=15_000)
            await asyncio.sleep(2.0)

            shot_path = Path(output_dir) / "bing_images_gallery.png"
            shot_path.parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=str(shot_path), type="png")
            if shot_path.exists():
                gallery_shot = str(shot_path.resolve())

            cards = page.locator("a.iusc")
            total = min(await cards.count(), max_images * 3)
            for i in range(total):
                raw_m = await cards.nth(i).get_attribute("m") or ""
                if not raw_m:
                    continue
                try:
                    meta = json.loads(raw_m)
                    murl = str(meta.get("murl") or "").strip()
                    purl = str(meta.get("purl") or murl).strip()
                    title = str(meta.get("t") or query).strip()
                    if murl.startswith("http"):
                        hits.append({"title": title, "image": murl, "url": purl})
                except json.JSONDecodeError:
                    continue
        finally:
            await page.close()
        return hits, gallery_shot

    @staticmethod
    async def _visit_and_capture(
        context: BrowserContext,
        url: str,
        shot_path: str,
        max_chars: int = 2200,
    ) -> tuple[str, str | None]:
        """Mở trang web trong tab chạy ngầm, trích xuất văn bản và chụp ảnh màn hình."""
        page = await context.new_page()
        await page.set_viewport_size({"width": 1280, "height": 800})
        try:
            await page.goto(url, wait_until="domcontentloaded", timeout=15_000)
            await asyncio.sleep(1.8)

            raw_text = await page.evaluate("() => document.body ? document.body.innerText : ''")
            cleaned_text = re.sub(r"\n{3,}", "\n\n", str(raw_text or "")).strip()[:max_chars]

            Path(shot_path).parent.mkdir(parents=True, exist_ok=True)
            await page.screenshot(path=shot_path, type="png")
            saved_shot = str(Path(shot_path).resolve()) if os.path.exists(shot_path) else None
            return cleaned_text, saved_shot
        except Exception:
            return "", None
        finally:
            await page.close()

    @classmethod
    async def research(
        cls,
        query: str,
        search_type: str = "text",
        max_sources: int = 3,
        max_screenshots: int = 2,
        output_dir: str = "D:/zalo_profile/research",
    ) -> tuple[str, list[dict[str, str]]]:
        """
        Thực hiện tìm kiếm hình ảnh ('images') hoặc nghiên cứu bài viết ('text') chạy ngầm.
        Trả về: (nội_dung_báo_cáo, danh_sách_ảnh[{"url": ..., "title": ..., "path": ...}])
        """
        own_pw = None
        own_browser = None
        own_context = None

        async def _get_headless_context() -> BrowserContext:
            nonlocal own_pw, own_browser, own_context
            if own_context is None:
                own_pw = await async_playwright().start()
                own_browser = await own_pw.chromium.launch(headless=True)
                own_context = await own_browser.new_context(
                    viewport={"width": 1280, "height": 800},
                    user_agent=cls.USER_AGENT,
                )
            return own_context

        try:
            # ==========================================================
            # NHÁNH 1: TÌM KIẾM HÌNH ẢNH (search_type == "images")
            # ==========================================================
            if search_type == "images":
                try:
                    img_hits = await asyncio.to_thread(cls._search_ddgs_images, query, 8)
                except Exception:
                    img_hits = []

                gallery_shot: str | None = None
                if not img_hits:
                    ctx = await _get_headless_context()
                    img_hits, gallery_shot = await cls._fallback_bing_images(ctx, query, output_dir, max_images=3)

                downloaded: list[dict[str, str]] = []
                for idx, item in enumerate(img_hits, start=1):
                    if len(downloaded) >= 3:
                        break
                    stem = str(Path(output_dir) / f"img_{idx}")
                    saved_path = await asyncio.to_thread(cls._download_image, item["image"], stem)
                    if saved_path:
                        downloaded.append(
                            {
                                "url": item["url"],
                                "title": item["title"],
                                "path": saved_path,
                            }
                        )

                # Nếu tải trực tiếp bị chặn hết, gửi ảnh chụp trang kết quả Bing Images
                if not downloaded:
                    if not gallery_shot:
                        ctx = await _get_headless_context()
                        _, gallery_shot = await cls._fallback_bing_images(ctx, query, output_dir, max_images=3)
                    if gallery_shot:
                        bing_link = f"https://www.bing.com/images/search?q={quote_plus(query)}"
                        downloaded.append(
                            {
                                "url": bing_link,
                                "title": f"Kết quả tìm kiếm hình ảnh: {query}",
                                "path": gallery_shot,
                            }
                        )

                if not downloaded:
                    return f"Không tìm thấy hình ảnh phù hợp cho từ khóa: '{query}'.", []

                links_text = "\n".join(
                    f"• {d['title']}\n  {d['url']}" for d in downloaded
                )
                summary = f"🖼️ Đã tìm thấy {len(downloaded)} hình ảnh cho từ khóa \"{query}\":\n\n{links_text}"
                return summary, downloaded

            # ==========================================================
            # NHÁNH 2: NGHIÊN CỨU BÀI VIẾT / TIN TỨC (search_type == "text")
            # ==========================================================
            try:
                search_hits = await asyncio.to_thread(cls._search_ddgs_text, query, max_sources + 2)
            except Exception:
                search_hits = []

            ctx = await _get_headless_context()
            if not search_hits:
                search_hits = await cls._fallback_text_search(ctx, query, max_sources + 1)

            if not search_hits:
                return f"Không tìm thấy kết quả web phù hợp cho từ khóa: '{query}'.", []

            selected_hits = search_hits[:max_sources]
            gathered_blocks: list[str] = []
            screenshots: list[dict[str, str]] = []

            for idx, item in enumerate(selected_hits, start=1):
                url = item["href"]
                title = item["title"] or f"Nguồn {idx}"
                snippet = item["body"]

                shot_file = str(Path(output_dir) / f"source_{idx}.png")
                page_text, saved_shot = await cls._visit_and_capture(ctx, url, shot_file)

                if saved_shot and len(screenshots) < max_screenshots:
                    screenshots.append({"url": url, "title": title, "path": saved_shot})

                content_for_llm = page_text if len(page_text) > 150 else snippet
                gathered_blocks.append(
                    f"--- NGUỒN {idx} ---\n"
                    f"Tiêu đề: {title}\n"
                    f"Link: {url}\n"
                    f"Nội dung trích xuất:\n{content_for_llm}"
                )

            synthesis_input = (
                f"Yêu cầu research của người dùng: {query}\n\n"
                + "\n\n".join(gathered_blocks)
            )

            def _summarize() -> str:
                with llm_role("chat"):
                    return invoke_llm(cls.RESEARCH_PROMPT, synthesis_input).strip()

            report = await asyncio.to_thread(_summarize)
            return report, screenshots

        finally:
            if own_context:
                await own_context.close()
            if own_browser:
                await own_browser.close()
            if own_pw:
                await own_pw.stop()