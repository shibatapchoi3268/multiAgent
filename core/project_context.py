import ast
import hashlib
import json
import os
import re
from datetime import datetime
from pathlib import Path
from typing import Any

from core.llm import invoke_llm, llm_role


class ProjectContextManager:
    """Quét toàn bộ dự án, lập sơ đồ phụ thuộc import, ẩn bí mật và cache Hồ sơ hiểu dự án."""

    IGNORE_DIRS = {
        ".git", "__pycache__", ".venv", "venv", "env", "node_modules",
        "zalo_profile", "social_profile", "dist", "build", ".idea", ".vscode",
        ".pytest_cache", ".mypy_cache", ".ruff_cache", "multiAgent_backups",
        "comtypes_gen", "temp",
    }

    TEXT_EXTENSIONS = {
        ".py", ".js", ".ts", ".jsx", ".tsx", ".json", ".yaml", ".yml",
        ".toml", ".ini", ".cfg", ".md", ".txt", ".html", ".css", ".sql",
        ".sh", ".bat", ".ps1",
    }

    # Tự động bỏ qua nội dung các tệp dễ chứa API key / thông tin nhạy cảm
    SENSITIVE_NAMES = {
        ".env", ".env.local", ".env.production", ".env.development",
        "models_config.json", "credentials.json", "secrets.json",
        "client_secret.json", "service_account.json",
    }
    SENSITIVE_EXTENSIONS = {".pem", ".key", ".pfx", ".p12", ".crt"}

    PRIORITY_DOCS = {
        "project_goal.md", "readme.md", "architecture.md", "requirements.txt",
        "pyproject.toml", "package.json", "docker-compose.yml", "dockerfile",
    }
    PRIORITY_ENTRYPOINTS = {
        "app.py", "app_ui.py", "main.py", "run.py", "server.py",
        "manage.py", "index.js", "index.ts", "graph.py",
    }

    _SECRET_PATTERNS = [
        (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "***REDACTED_KEY***"),
        (re.compile(r"\bsk-(?:or-v1-|proj-)?[0-9A-Za-z\-_]{16,}\b"), "***REDACTED_KEY***"),
        (re.compile(r"\bghp_[0-9A-Za-z]{20,}\b"), "***REDACTED_KEY***"),
        (
            re.compile(
                r"""((?:api_?key|secret_?key|access_?token|auth_?token|password)\s*[:=]\s*["'])([^"'\n]{8,})(["'])""",
                re.IGNORECASE,
            ),
            r"\1***REDACTED***\3",
        ),
    ]

    BRIEF_SYSTEM_PROMPT = """Bạn là Kiến trúc sư phần mềm trưởng (Principal Architect).
Hãy đọc kỹ cây thư mục, sơ đồ import, mục tiêu người dùng (nếu có) và mã nguồn dự án để lập một bản "HỒ SƠ HIỂU DỰ ÁN" súc tích, chính xác bằng tiếng Việt (Markdown).

Trình bày đúng 5 mục ngắn gọn:
1. **Ứng dụng là gì & mục tiêu chính** (bài toán giải quyết, đối tượng dùng).
2. **Công nghệ & thư viện cốt lõi**.
3. **Kiến trúc & luồng chạy chính** (entry point → điều phối → các module/agent/công cụ).
4. **Vai trò từng tệp chính** (1 dòng/tệp, chỉ nêu tệp thực sự có trong dữ liệu).
5. **Quy ước code & lưu ý quan trọng khi thêm/bớt/sửa** (cách cấu hình, hàm/giao diện dùng chung không được làm gãy, đường dẫn hoặc cơ chế lưu trữ đặc biệt).

Quy tắc:
- Chỉ dựa vào mã nguồn và tài liệu được cung cấp, KHÔNG tự bịa tính năng chưa có.
- Ngắn gọn, súc tích (khoảng 350-700 từ) để dùng làm ngữ cảnh nền cho các lượt hỏi đáp và sửa code sau."""

    def __init__(self, cache_root: str = r"D:\multiAgent_backups\project_contexts"):
        self.cache_root = Path(cache_root)
        self.cache_root.mkdir(parents=True, exist_ok=True)

    # ------------------------------------------------------------------
    # Tiện ích bảo mật & cache
    # ------------------------------------------------------------------
    @classmethod
    def _is_sensitive_file(cls, path: Path) -> bool:
        name = path.name.lower()
        if name in cls.SENSITIVE_NAMES or name.startswith(".env."):
            return True
        if path.suffix.lower() in cls.SENSITIVE_EXTENSIONS:
            return True
        return False

    @classmethod
    def _redact_secrets(cls, text: str) -> str:
        sanitized = text
        for pattern, repl in cls._SECRET_PATTERNS:
            sanitized = pattern.sub(repl, sanitized)
        return sanitized

    @classmethod
    def _file_priority(cls, rel: str) -> tuple[int, str]:
        name = Path(rel).name.lower()
        ext = Path(rel).suffix.lower()
        if name in cls.PRIORITY_DOCS:
            return (0, rel)
        if name in cls.PRIORITY_ENTRYPOINTS:
            return (1, rel)
        if ext in {".py", ".js", ".ts", ".jsx", ".tsx", ".html", ".css", ".sql"}:
            return (2, rel)
        return (3, rel)

    def _cache_path(self, root: Path) -> Path:
        digest = hashlib.sha256(str(root).lower().encode("utf-8")).hexdigest()[:12]
        safe_name = re.sub(r"[^A-Za-z0-9_-]", "_", root.name or "project")[:30]
        return self.cache_root / f"{safe_name}_{digest}.json"

    @staticmethod
    def _read_goal_file(root: Path) -> str:
        for fname in ("PROJECT_GOAL.md", "AI_CONTEXT.md"):
            cand = root / fname
            if cand.is_file():
                try:
                    return cand.read_text(encoding="utf-8", errors="ignore").strip()[:4000]
                except OSError:
                    continue
        return ""

    @staticmethod
    def _tokenize_query(query: str) -> set[str]:
        tokens = re.findall(r"[A-Za-z0-9_]{3,}", query.lower())
        stop = {"the", "and", "for", "with", "file", "code", "them", "sua", "xoa", "trong"}
        return {t for t in tokens if t not in stop}

    # ------------------------------------------------------------------
    # Phân tích AST Python (docstring, symbols, imports)
    # ------------------------------------------------------------------
    @staticmethod
    def _analyze_python_source(source: str) -> dict[str, Any]:
        info: dict[str, Any] = {
            "docstring": "",
            "symbols": [],
            "imports_raw": [],
        }
        try:
            tree = ast.parse(source)
        except Exception:
            return info

        doc = ast.get_docstring(tree) or ""
        if doc:
            info["docstring"] = doc.strip().splitlines()[0][:140]

        symbols: list[str] = []
        imports_raw: list[tuple[int, str, list[str]]] = []

        for node in tree.body:
            if isinstance(node, ast.ClassDef):
                methods = [
                    n.name for n in node.body
                    if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef))
                    and not n.name.startswith("__")
                ][:8]
                suffix = f"({', '.join(methods)})" if methods else ""
                symbols.append(f"class {node.name}{suffix}")
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                symbols.append(f"def {node.name}")

        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    imports_raw.append((0, alias.name, []))
            elif isinstance(node, ast.ImportFrom):
                mod = node.module or ""
                names = [alias.name for alias in node.names]
                imports_raw.append((node.level, mod, names))

        info["symbols"] = symbols[:12]
        info["imports_raw"] = imports_raw
        return info

    @staticmethod
    def _resolve_local_imports(
        file_rel: str,
        imports_raw: list[tuple[int, str, list[str]]],
        known_files: set[str],
    ) -> list[str]:
        """Chuyển câu lệnh import thành danh sách đường dẫn tệp nội bộ trong dự án."""
        resolved: list[str] = []
        file_dir = Path(file_rel).parent

        def _try_match(base: Path) -> str | None:
            cand_py = (base.as_posix().strip("/") + ".py").lstrip("/")
            cand_init = (base.as_posix().strip("/") + "/__init__.py").lstrip("/")
            if cand_py in known_files:
                return cand_py
            if cand_init in known_files:
                return cand_init
            return None

        for level, mod, names in imports_raw:
            if level > 0:
                base = file_dir
                for _ in range(level - 1):
                    base = base.parent
                if mod:
                    matched = _try_match(base / mod.replace(".", "/"))
                    if matched and matched != file_rel:
                        resolved.append(matched)
                else:
                    for name in names:
                        matched = _try_match(base / name)
                        if matched and matched != file_rel:
                            resolved.append(matched)
            elif mod:
                matched = _try_match(Path(mod.replace(".", "/")))
                if matched and matched != file_rel:
                    resolved.append(matched)
                else:
                    for name in names:
                        sub = _try_match(Path(mod.replace(".", "/")) / name)
                        if sub and sub != file_rel:
                            resolved.append(sub)

        return list(dict.fromkeys(resolved))

    # ------------------------------------------------------------------
    # Quét toàn bộ thư mục dự án
    # ------------------------------------------------------------------
    def scan_project(
        self,
        root_dir: str,
        max_files: int = 200,
        max_file_bytes: int = 200_000,
    ) -> dict[str, Any]:
        root = Path(root_dir).resolve()
        if not root.is_dir():
            return {
                "root_dir": str(root),
                "fingerprint": "",
                "files": [],
                "skipped_sensitive": [],
                "skipped_large": [],
                "import_graph": {},
                "user_goal_file": "",
            }

        files: list[dict[str, Any]] = []
        skipped_sensitive: list[str] = []
        skipped_large: list[str] = []
        fp_parts: list[str] = []

        for dirpath, dirnames, filenames in os.walk(root):
            dirnames[:] = sorted(d for d in dirnames if d not in self.IGNORE_DIRS)
            for fname in sorted(filenames):
                full = Path(dirpath) / fname
                rel = full.relative_to(root).as_posix()

                if self._is_sensitive_file(full):
                    skipped_sensitive.append(rel)
                    continue

                if full.suffix.lower() not in self.TEXT_EXTENSIONS:
                    continue

                try:
                    stat = full.stat()
                except OSError:
                    continue

                if stat.st_size > max_file_bytes:
                    skipped_large.append(f"{rel} ({stat.st_size // 1024}KB)")
                    continue

                if len(files) >= max_files:
                    break

                try:
                    raw_text = full.read_text(encoding="utf-8", errors="ignore")
                except OSError:
                    continue

                clean_text = self._redact_secrets(raw_text)
                py_info = (
                    self._analyze_python_source(clean_text)
                    if full.suffix.lower() == ".py"
                    else {"docstring": "", "symbols": [], "imports_raw": []}
                )

                fp_parts.append(f"{rel}|{stat.st_size}|{stat.st_mtime_ns}")
                files.append(
                    {
                        "rel": rel,
                        "size_bytes": stat.st_size,
                        "lines": len(clean_text.splitlines()),
                        "chars": len(clean_text),
                        "content": clean_text,
                        "docstring": py_info["docstring"],
                        "symbols": py_info["symbols"],
                        "imports_raw": py_info["imports_raw"],
                    }
                )
            if len(files) >= max_files:
                break

        files.sort(key=lambda item: self._file_priority(item["rel"]))
        known_rels = {item["rel"] for item in files}
        import_graph: dict[str, list[str]] = {}
        for item in files:
            if item["imports_raw"]:
                deps = self._resolve_local_imports(item["rel"], item["imports_raw"], known_rels)
                if deps:
                    import_graph[item["rel"]] = deps

        fingerprint = hashlib.sha256("\n".join(sorted(fp_parts)).encode("utf-8")).hexdigest()[:16]
        return {
            "root_dir": str(root),
            "fingerprint": fingerprint,
            "files": files,
            "skipped_sensitive": sorted(skipped_sensitive),
            "skipped_large": sorted(skipped_large),
            "import_graph": import_graph,
            "user_goal_file": self._read_goal_file(root),
        }

    # ------------------------------------------------------------------
    # Trình bày Tree, Repo Map, Import Graph & Full Context Bundle
    # ------------------------------------------------------------------
    @staticmethod
    def build_repo_map_from_scan(scan: dict[str, Any]) -> str:
        lines: list[str] = []
        import_graph = scan.get("import_graph", {})
        for f in scan.get("files", []):
            parts: list[str] = [f"- {f['rel']} ({f['lines']} dòng)"]
            if f.get("docstring"):
                parts.append(f"— {f['docstring']}")
            if f.get("symbols"):
                parts.append(f"[{'; '.join(f['symbols'][:8])}]")
            deps = import_graph.get(f["rel"])
            if deps:
                parts.append(f"→ imports: {', '.join(deps[:6])}")
            lines.append(" ".join(parts))

        if scan.get("skipped_sensitive"):
            lines.append(
                f"\n[Đã ẩn nội dung tệp nhạy cảm: {', '.join(scan['skipped_sensitive'][:10])}]"
            )
        if scan.get("skipped_large"):
            lines.append(
                f"[Bỏ qua tệp quá lớn: {', '.join(scan['skipped_large'][:8])}]"
            )
        return "\n".join(lines)

    @staticmethod
    def build_import_graph_text(scan: dict[str, Any]) -> str:
        graph = scan.get("import_graph", {})
        if not graph:
            return "(Không phát hiện import nội bộ Python giữa các tệp.)"
        return "\n".join(f"- {src} → {', '.join(deps)}" for src, deps in sorted(graph.items()))

    def build_full_context_bundle(
        self,
        scan: dict[str, Any],
        query: str = "",
        max_total_chars: int = 180_000,
    ) -> tuple[str, dict[str, Any]]:
        """
        Gom nội dung TOÀN BỘ tệp trong thư mục vào một chuỗi ngữ cảnh:
        - Nếu tổng dung lượng <= max_total_chars: đọc đầy đủ 100% mọi tệp.
        - Nếu vượt ngưỡng: ưu tiên tệp doc/entry point và tệp khớp từ khóa yêu cầu,
          các tệp còn lại giữ bản tóm tắt (đường dẫn + docstring + hàm/lớp + import).
        """
        files = list(scan.get("files", []))
        q_tokens = self._tokenize_query(query)

        def _score(item: dict[str, Any]) -> tuple[int, int, str]:
            prio = self._file_priority(item["rel"])[0]
            if not q_tokens:
                return (prio, 0, item["rel"])
            haystack = (item["rel"] + " " + item.get("docstring", "") + " " + " ".join(item.get("symbols", []))).lower()
            hits = sum(1 for tok in q_tokens if tok in haystack)
            return (0 if hits > 0 and prio <= 2 else prio, -hits, item["rel"])

        ordered = sorted(files, key=_score)
        full_blocks: list[str] = []
        summary_blocks: list[str] = []
        used_chars = 0
        files_full: list[str] = []
        files_summary_only: list[str] = []

        for item in ordered:
            block = f"=== FILE: {item['rel']} ({item['lines']} dòng) ===\n{item['content'].rstrip()}\n"
            if used_chars + len(block) <= max_total_chars:
                full_blocks.append(block)
                used_chars += len(block)
                files_full.append(item["rel"])
            else:
                meta_parts = [f"- {item['rel']} ({item['lines']} dòng)"]
                if item.get("docstring"):
                    meta_parts.append(f"— {item['docstring']}")
                if item.get("symbols"):
                    meta_parts.append(f"[{'; '.join(item['symbols'])}]")
                deps = scan.get("import_graph", {}).get(item["rel"])
                if deps:
                    meta_parts.append(f"→ imports: {', '.join(deps)}")
                summary_blocks.append(" ".join(meta_parts))
                files_summary_only.append(item["rel"])

        sections: list[str] = []
        if full_blocks:
            sections.append("\n".join(full_blocks))
        if summary_blocks:
            sections.append(
                "=== CÁC TỆP KHÁC (TÓM TẮT DO VƯỢT NGƯỠNG DUNG LƯỢNG) ===\n"
                + "\n".join(summary_blocks)
            )

        bundle_text = "\n\n".join(sections)
        stats = {
            "files_total": len(files),
            "files_full": len(files_full),
            "files_summary_only": len(files_summary_only),
            "skipped_sensitive": scan.get("skipped_sensitive", []),
            "skipped_large": scan.get("skipped_large", []),
            "total_chars": used_chars,
            "est_tokens": max(1, used_chars // 3) if used_chars else 0,
            "fingerprint": scan.get("fingerprint", ""),
        }
        return bundle_text, stats

    # ------------------------------------------------------------------
    # Sinh & cache Hồ sơ hiểu dự án (Project Brief)
    # ------------------------------------------------------------------
    def load_cached_brief(self, root_dir: str) -> dict[str, Any] | None:
        cpath = self._cache_path(Path(root_dir).resolve())
        if not cpath.is_file():
            return None
        try:
            data = json.loads(cpath.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (json.JSONDecodeError, OSError):
            return None

    def get_or_build_project_brief(
        self,
        root_dir: str,
        user_goal: str = "",
        llm_role_name: str = "code",
        force_refresh: bool = False,
        max_brief_chars: int = 200_000,
        scan: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Trả về Hồ sơ hiểu dự án từ cache nếu thư mục chưa đổi; ngược lại gọi Gemini đọc toàn bộ."""
        root = Path(root_dir).resolve()
        if scan is None:
            scan = self.scan_project(str(root))

        combined_goal = "\n".join(
            part for part in (user_goal.strip(), scan.get("user_goal_file", "").strip()) if part
        ).strip()
        goal_hash = hashlib.sha256(combined_goal.encode("utf-8")).hexdigest()[:10]
        cached = self.load_cached_brief(str(root))

        if (
            not force_refresh
            and cached
            and cached.get("fingerprint") == scan.get("fingerprint")
            and cached.get("goal_hash") == goal_hash
            and cached.get("brief")
        ):
            cached["from_cache"] = True
            return cached

        bundle_text, stats = self.build_full_context_bundle(
            scan,
            query=combined_goal,
            max_total_chars=max_brief_chars,
        )
        repo_map = self.build_repo_map_from_scan(scan)
        import_text = self.build_import_graph_text(scan)

        user_prompt_parts = [f"Thư mục dự án: {root.name}"]
        if combined_goal:
            user_prompt_parts.append(f"MỤC TIÊU DO NGƯỜI DÙNG KHAI BÁO:\n{combined_goal}")
        user_prompt_parts.append(f"BẢN ĐỒ TỆP & KÝ HIỆU:\n{repo_map}")
        user_prompt_parts.append(f"SƠ ĐỒ PHỤ THUỘC IMPORT:\n{import_text}")
        user_prompt_parts.append(f"NỘI DUNG MÃ NGUỒN DỰ ÁN:\n{bundle_text}")

        with llm_role(llm_role_name):
            brief_text = invoke_llm(self.BRIEF_SYSTEM_PROMPT, "\n\n".join(user_prompt_parts)).strip()

        payload = {
            "root_dir": str(root),
            "fingerprint": scan.get("fingerprint", ""),
            "goal_hash": goal_hash,
            "user_goal": combined_goal,
            "brief": brief_text,
            "stats": stats,
            "updated_at": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
            "from_cache": False,
        }
        self._cache_path(root).write_text(
            json.dumps(payload, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return payload