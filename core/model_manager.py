import json
import os
import uuid
from pathlib import Path
from typing import Any, Dict, List, Optional
from dotenv import load_dotenv

load_dotenv()

CONFIG_FILE = Path(__file__).resolve().parent.parent / "models_config.json"

DEFAULT_CODE_MODEL_ID = "default_free_code"
DEFAULT_CHAT_MODEL_ID = "default_google_chat"
DEFAULT_IMAGE_MODEL_ID = "default_google_image"

# Tự động nâng cấp các mã model cũ của Google sang mã hiện hành
DEPRECATED_MODEL_ALIASES: Dict[str, str] = {
    "gemini-2.5-flash": "gemini-3.5-flash-lite",
    "gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
    "gemini-3-pro-preview": "gemini-3.5-flash-lite",
}

TASK_ROLES: Dict[str, Dict[str, str]] = {
    "chat": {
        "label": "🧠 Mô hình chính: Giao tiếp & Điều phối phân việc (Google Gemini)",
        "desc": "Trò chuyện trực tiếp với người dùng và tự động phân việc code/sửa lỗi sang cụm Agent kỹ thuật.",
    },
    "code": {
        "label": "💻 Mô hình quản lý Code Agent (Planner, Coder, Tester, Debugger)",
        "desc": "Mặc định dùng chung API Gemini với vai trò Giao tiếp để lập kế hoạch, viết code, sinh unit test và tự động vá lỗi.",
    },
    "review": {
        "label": "🔎 Mô hình kiểm duyệt chất lượng (Reviewer Agent)",
        "desc": "Mặc định dùng chung API Gemini với vai trò Giao tiếp để rà soát chuẩn PEP8/Ruff và tối ưu hóa mã nguồn.",
    },
    "image": {
        "label": "🎨 Mô hình tạo ảnh & sơ đồ (Image / Diagram)",
        "desc": "Sinh ảnh minh họa, mockup giao diện hoặc sơ đồ kiến trúc.",
    },
}

PROVIDER_CATALOG: Dict[str, Dict[str, Any]] = {
    "Google AI Studio (Gemini, Gemma & Imagen)": {
        "base_url": "https://generativelanguage.googleapis.com/v1beta/openai/",
        "models": [
            "gemini-3.5-flash-lite",
            "gemini-3.5-flash",
            "gemini-3.1-pro-preview",
            "gemini-2.5-pro",
            "gemini-2.5-flash-image",
            "gemma-4-31b-it",
            "gemma-3-27b-it",
        ],
    },
    "OpenRouter (Đa nền tảng & Free)": {
        "base_url": "https://openrouter.ai/api/v1",
        "models": [
            "google/gemma-4-31b-it:free",
            "google/gemma-4-26b-a4b-it:free",
            "google/gemini-2.5-flash",
            "google/gemini-2.5-pro",
            "anthropic/claude-sonnet-4.5",
            "openai/gpt-5",
            "openai/gpt-4.1",
            "deepseek/deepseek-r1",
            "qwen/qwen3-coder:free",
            "openrouter/free",
        ],
    },
    "OpenAI": {
        "base_url": "https://api.openai.com/v1",
        "models": [
            "gpt-5",
            "gpt-5-mini",
            "gpt-4.1",
            "gpt-4o",
            "o4-mini",
        ],
    },
    "Anthropic (Claude)": {
        "base_url": "https://api.anthropic.com/v1/",
        "models": [
            "claude-sonnet-4-20250514",
            "claude-3-7-sonnet-20250219",
            "claude-3-5-haiku-20241022",
        ],
    },
    "DeepSeek": {
        "base_url": "https://api.deepseek.com/v1",
        "models": [
            "deepseek-chat",
            "deepseek-reasoner",
        ],
    },
    "Groq (Tốc độ cao)": {
        "base_url": "https://api.groq.com/openai/v1",
        "models": [
            "meta-llama/llama-4-maverick-17b-128e-instruct",
            "llama-3.3-70b-versatile",
            "deepseek-r1-distill-llama-70b",
        ],
    },
}

PROVIDER_BASE_URLS: Dict[str, str] = {
    k: v["base_url"] for k, v in PROVIDER_CATALOG.items()
}


class ModelManager:
    """Quản lý kho API Key và phân bổ Model AI cho từng tầng xử lý."""

    @staticmethod
    def _is_gemma_model(model_entry: Optional[Dict[str, Any]]) -> bool:
        """Nhận diện model Gemma hoặc mặc định Gemma cũ để tự động chuyển sang Gemini."""
        if not model_entry:
            return False
        if model_entry.get("id") == DEFAULT_CODE_MODEL_ID:
            return True
        return "gemma" in str(model_entry.get("model_name", "")).lower()

    @staticmethod
    def get_builtin_models() -> List[Dict[str, Any]]:
        default_key = os.getenv("OPENROUTER_API_KEY", "")
        return [
            {
                "id": DEFAULT_CODE_MODEL_ID,
                "provider": "OpenRouter (Đa nền tảng & Free)",
                "model_name": "google/gemma-4-31b-it:free",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key": default_key,
                "is_default": True,
                "default_tag": "⭐ [Dự phòng cũ]",
            },
            {
                "id": DEFAULT_CHAT_MODEL_ID,
                "provider": "OpenRouter (Đa nền tảng & Free)",
                "model_name": "google/gemini-2.5-flash",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key": default_key,
                "is_default": True,
                "default_tag": "💬 [Mặc định Gemini]",
            },
            {
                "id": DEFAULT_IMAGE_MODEL_ID,
                "provider": "OpenRouter (Đa nền tảng & Free)",
                "model_name": "google/gemini-2.5-flash-image",
                "base_url": "https://openrouter.ai/api/v1",
                "api_key": default_key,
                "is_default": True,
                "default_tag": "🎨 [Mặc định Tạo ảnh]",
            },
        ]

    @classmethod
    def _default_assignments(cls) -> Dict[str, str]:
        return {
            "chat": DEFAULT_CHAT_MODEL_ID,
            "code": DEFAULT_CHAT_MODEL_ID,
            "review": DEFAULT_CHAT_MODEL_ID,
            "image": DEFAULT_IMAGE_MODEL_ID,
        }

    @classmethod
    def _load_raw(cls) -> Dict[str, Any]:
        default_payload = {
            "role_assignments": cls._default_assignments(),
            "models": [],
        }
        if not CONFIG_FILE.exists():
            return default_payload
        try:
            with open(CONFIG_FILE, "r", encoding="utf-8") as f:
                data = json.load(f)
                if isinstance(data, dict):
                    data.setdefault("models", [])
                    assignments = cls._default_assignments()
                    if isinstance(data.get("role_assignments"), dict):
                        assignments.update(data["role_assignments"])
                    data["role_assignments"] = assignments

                    migrated = False
                    for item in data["models"]:
                        old_name = item.get("model_name", "")
                        if old_name in DEPRECATED_MODEL_ALIASES:
                            item["model_name"] = DEPRECATED_MODEL_ALIASES[old_name]
                            migrated = True

                    # Tự chuyển các vai trò code/review đang dùng Gemma sang chung Gemini của vai trò chat
                    all_models = {
                        m["id"]: m
                        for m in cls.get_builtin_models() + data["models"]
                        if isinstance(m, dict) and m.get("id")
                    }
                    chat_id = assignments.get("chat", DEFAULT_CHAT_MODEL_ID)
                    if chat_id not in all_models:
                        chat_id = DEFAULT_CHAT_MODEL_ID
                        assignments["chat"] = chat_id
                        migrated = True

                    chat_entry = all_models.get(chat_id)
                    if not cls._is_gemma_model(chat_entry):
                        for role in ("code", "review"):
                            assigned_id = assignments.get(role, "")
                            if (
                                assigned_id not in all_models
                                or cls._is_gemma_model(all_models.get(assigned_id))
                            ):
                                if assignments.get(role) != chat_id:
                                    assignments[role] = chat_id
                                    migrated = True

                    if migrated:
                        cls._save_raw(data)

                    return data
        except (json.JSONDecodeError, OSError):
            pass
        return default_payload

    @classmethod
    def _save_raw(cls, data: Dict[str, Any]) -> None:
        with open(CONFIG_FILE, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)

    @staticmethod
    def format_label(model_entry: Dict[str, Any]) -> str:
        if model_entry.get("is_default"):
            tag = model_entry.get("default_tag", "⭐ [Mặc định]")
            return f"{tag} {model_entry.get('model_name', '')}"
        return f"{model_entry.get('provider', '')} | {model_entry.get('model_name', '')}"

    @staticmethod
    def mask_api_key(api_key: str) -> str:
        if not api_key:
            return "(Chưa có key)"
        if len(api_key) <= 10:
            return "*" * len(api_key)
        return f"{api_key[:6]}...{api_key[-4:]}"

    @classmethod
    def list_models(cls) -> List[Dict[str, Any]]:
        custom_models = cls._load_raw().get("models", [])
        return cls.get_builtin_models() + custom_models

    @classmethod
    def list_custom_models(cls) -> List[Dict[str, Any]]:
        return cls._load_raw().get("models", [])

    @classmethod
    def get_role_assignments(cls) -> Dict[str, str]:
        return cls._load_raw().get("role_assignments", cls._default_assignments())

    @classmethod
    def set_role_assignments(cls, new_assignments: Dict[str, str]) -> None:
        data = cls._load_raw()
        valid_ids = {m["id"] for m in cls.list_models()}
        assignments = data.get("role_assignments", cls._default_assignments())
        for role, model_id in new_assignments.items():
            if role in TASK_ROLES and model_id in valid_ids:
                assignments[role] = model_id
        data["role_assignments"] = assignments
        cls._save_raw(data)

    @classmethod
    def get_model_for_role(cls, role: str) -> Dict[str, Any]:
        assignments = cls.get_role_assignments()
        all_models = cls.list_models()
        model_map = {m.get("id"): m for m in all_models if m.get("id")}

        target_id = assignments.get(role) or cls._default_assignments().get(
            role, DEFAULT_CHAT_MODEL_ID
        )
        selected = model_map.get(target_id)

        # Đảm bảo code/review luôn dùng chung Gemini của vai trò chat thay vì Gemma
        if role in ("code", "review") and (
            selected is None or cls._is_gemma_model(selected)
        ):
            chat_id = assignments.get("chat", DEFAULT_CHAT_MODEL_ID)
            chat_model = model_map.get(chat_id)
            if chat_model is not None and not cls._is_gemma_model(chat_model):
                return chat_model

        if selected is not None:
            return selected

        chat_fallback = model_map.get(assignments.get("chat", DEFAULT_CHAT_MODEL_ID))
        if chat_fallback is not None:
            return chat_fallback

        return model_map.get(DEFAULT_CHAT_MODEL_ID, cls.get_builtin_models()[1])

    @classmethod
    def save_model(
        cls,
        provider: str,
        model_name: str,
        api_key: str,
        assign_role: str = "",
    ) -> str:
        """Lưu mới hoặc cập nhật API key, tùy chọn gán luôn cho vai trò chỉ định."""
        clean_model = model_name.strip()
        clean_key = api_key.strip()
        base_url = PROVIDER_BASE_URLS.get(provider, "")

        data = cls._load_raw()
        models = data.get("models", [])
        assignments = data.get("role_assignments", cls._default_assignments())

        for item in models:
            if item.get("provider") == provider and item.get("model_name") == clean_model:
                item["api_key"] = clean_key
                item["base_url"] = base_url
                if assign_role in TASK_ROLES:
                    assignments[assign_role] = item["id"]
                data["role_assignments"] = assignments
                cls._save_raw(data)
                return cls.format_label(item)

        entry_id = f"mdl_{uuid.uuid4().hex[:8]}"
        new_entry = {
            "id": entry_id,
            "provider": provider,
            "model_name": clean_model,
            "base_url": base_url,
            "api_key": clean_key,
            "is_default": False,
        }

        models.append(new_entry)
        data["models"] = models
        if assign_role in TASK_ROLES:
            assignments[assign_role] = entry_id
        data["role_assignments"] = assignments
        cls._save_raw(data)
        return cls.format_label(new_entry)

    @classmethod
    def update_model_name(cls, model_id: str, new_model_name: str) -> None:
        """Đổi sang model khác trên cùng API key đã lưu."""
        data = cls._load_raw()
        for item in data.get("models", []):
            if item.get("id") == model_id:
                item["model_name"] = new_model_name.strip()
                break
        cls._save_raw(data)

    @classmethod
    def delete_model(cls, model_id: str) -> None:
        builtin_ids = {m["id"] for m in cls.get_builtin_models()}
        if model_id in builtin_ids:
            return
        data = cls._load_raw()
        models = [m for m in data.get("models", []) if m.get("id") != model_id]
        data["models"] = models

        defaults = cls._default_assignments()
        assignments = data.get("role_assignments", defaults)
        for role, assigned_id in list(assignments.items()):
            if assigned_id == model_id:
                assignments[role] = defaults.get(role, DEFAULT_CHAT_MODEL_ID)
        data["role_assignments"] = assignments
        cls._save_raw(data)