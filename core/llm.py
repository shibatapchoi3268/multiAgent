import os
import re
import threading
import time
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Literal
from dotenv import load_dotenv
from langchain_core.messages import HumanMessage, SystemMessage
from langchain_openai import ChatOpenAI
from core.model_manager import DEFAULT_CODE_MODEL_ID, ModelManager

load_dotenv()

RETRYABLE_ERRORS = (
    "429",
    "500",
    "502",
    "503",
    "504",
    "timeout",
    "timed out",
    "gateway",
    "rate limit",
    "rate_limit",
    "resource_exhausted",
)
GOOGLE_FREE_FALLBACK = "gemini-3.5-flash-lite"

# Giãn nhịp toàn cục khi mọi Agent (chat, code, test, debug, review) dùng chung 1 API key Gemini
MIN_REQUEST_INTERVAL = 2.0
_rate_limit_lock = threading.Lock()
_last_request_ts = 0.0

_llm_role_ctx: ContextVar[str] = ContextVar("llm_role_ctx", default="chat")


@contextmanager
def llm_role(role: Literal["code", "chat", "review", "image"]):
    """Ngữ cảnh chọn loại model theo vai trò tác vụ đang chạy."""
    token = _llm_role_ctx.set(role)
    try:
        yield
    finally:
        _llm_role_ctx.reset(token)


def _throttle_request() -> None:
    """Đảm bảo khoảng nghỉ tối thiểu giữa các request liên tiếp để tránh lỗi 429."""
    global _last_request_ts
    with _rate_limit_lock:
        now = time.monotonic()
        elapsed = now - _last_request_ts
        if elapsed < MIN_REQUEST_INTERVAL:
            time.sleep(MIN_REQUEST_INTERVAL - elapsed)
        _last_request_ts = time.monotonic()


def _extract_retry_delay(err_str: str, default_wait: float) -> float:
    """Đọc thời gian gợi ý chờ từ thông báo lỗi 429 (nếu API trả về)."""
    match = re.search(r"retry\s*(?:in|after)?\s*(\d+(?:\.\d+)?)\s*s", err_str)
    if match:
        return min(max(float(match.group(1)) + 1.0, default_wait), 45.0)
    return default_wait


def _extract_text_content(content: Any) -> str:
    if isinstance(content, list):
        parts = [
            item.get("text", "") if isinstance(item, dict) else str(item)
            for item in content
        ]
        return "".join(parts).strip()
    return str(content or "").strip()


def _create_llm(model_name: str, base_url: str, api_key: str, role: str = "code") -> ChatOpenAI:
    headers = {}
    if "openrouter.ai" in base_url:
        headers = {
            "HTTP-Referer": "http://localhost:8501",
            "X-Title": "Multi-Agent Auto-Dev",
        }

    return ChatOpenAI(
        model=model_name,
        base_url=base_url,
        api_key=api_key,
        temperature=0.2 if role == "chat" else 0.1,
        timeout=30 if role == "chat" else 90,
        max_retries=0,
        default_headers=headers or None,
    )


def invoke_llm(system_prompt: str, user_prompt: str) -> str:
    current_role = _llm_role_ctx.get()
    selected_cfg = ModelManager.get_model_for_role(current_role)

    # Lớp bảo vệ bổ sung: không dùng Gemma cho vai trò code/review, chuyển về Gemini của vai trò chat
    if current_role in ("code", "review") and (
        selected_cfg.get("id") == DEFAULT_CODE_MODEL_ID
        or "gemma" in str(selected_cfg.get("model_name", "")).lower()
    ):
        selected_cfg = ModelManager.get_model_for_role("chat")

    is_default = bool(selected_cfg.get("is_default"))
    api_key = selected_cfg.get("api_key") or (
        os.getenv("OPENROUTER_API_KEY", "") if is_default else ""
    )

    if not api_key:
        raise RuntimeError(
            f"Thiếu API Key cho tác vụ '{current_role}' ({selected_cfg.get('model_name')}). "
            "Hãy mở mục '⚙️ Setting API Key & Model' ở thanh bên trái để cấu hình."
        )

    messages = [
        SystemMessage(content=system_prompt),
        HumanMessage(content=user_prompt),
    ]
    base_url = selected_cfg.get("base_url", "")
    model_name = selected_cfg["model_name"]
    is_google_direct = "generativelanguage.googleapis.com" in base_url
    last_error = None

    client = _create_llm(
        model_name=model_name,
        base_url=base_url,
        api_key=api_key,
        role=current_role,
    )
    for attempt in range(4):
        _throttle_request()
        try:
            response_text = _extract_text_content(client.invoke(messages).content)
            if response_text:
                return response_text
        except Exception as e:
            last_error = e
            err_str = str(e).lower()
            is_unavailable_or_zero_quota = any(
                flag in err_str for flag in ("limit: 0", "404", "not_found", "no longer available")
            )
            if is_google_direct and is_unavailable_or_zero_quota:
                break
            if any(code in err_str for code in RETRYABLE_ERRORS):
                wait_sec = _extract_retry_delay(err_str, 5.0 * (attempt + 1))
                print(f"[LLM] {model_name} tạm nghẽn (lần {attempt + 1}/4). Thử lại sau {wait_sec:.0f}s...")
                time.sleep(wait_sec)
            else:
                raise e

    # Dự phòng duy nhất trong họ Gemini khi gọi trực tiếp Google AI Studio
    if is_google_direct and model_name != GOOGLE_FREE_FALLBACK:
        fallback_client = _create_llm(
            model_name=GOOGLE_FREE_FALLBACK,
            base_url=base_url,
            api_key=api_key,
            role=current_role,
        )
        for attempt in range(2):
            _throttle_request()
            try:
                response_text = _extract_text_content(fallback_client.invoke(messages).content)
                if response_text:
                    return response_text
            except Exception as fb_err:
                last_error = fb_err
                err_str = str(fb_err).lower()
                if any(code in err_str for code in RETRYABLE_ERRORS) and attempt == 0:
                    wait_sec = _extract_retry_delay(err_str, 6.0)
                    print(f"[LLM] {GOOGLE_FREE_FALLBACK} tạm nghẽn. Thử lại sau {wait_sec:.0f}s...")
                    time.sleep(wait_sec)
                else:
                    break

    raise RuntimeError(
        f"Model '{model_name}' không phản hồi. Lỗi: {last_error}"
    )