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

import asyncio
from pathlib import Path

from tools.zalo_cloud_agent import ZaloCloudAgent
from tools.pc_control_agent import PCControlAgent
from tools.web_research_agent import WebResearchAgent
from tools.app_control_agent import AppControlAgent
from core.orchestrator import MainOrchestrator

try:
    from tools.social_messaging_agent import SocialMessagingAgent
except ImportError:
    SocialMessagingAgent = None  # type: ignore

try:
    from tools.multi_file_editor import MultiFileEditorAgent
except ImportError:
    MultiFileEditorAgent = None  # type: ignore

POLL_INTERVAL = 3.0
CODE_OUTPUT_DIR = Path("D:/multiAgent/generated_workspace")
DEFAULT_PROJECT_DIR = r"D:\multiAgent"
BACKUP_ROOT_DIR = r"D:\multiAgent_backups"


def _parse_multi_edit_command(cmd: str) -> tuple[str, str] | None:
    """
    Nhận diện lệnh sửa đa tệp trực tiếp từ Zalo:
    - /edit <yêu cầu>
    - /edit D:\\du_an | <yêu cầu>
    - sửa đa tệp <yêu cầu>
    """
    text = cmd.strip()
    lower = text.lower()
    body = ""

    for prefix in ("/edit ", "/multi_edit ", "sửa đa tệp ", "sua da tep ", "sửa nhiều tệp ", "sua nhieu tep "):
        if lower.startswith(prefix):
            body = text[len(prefix) :].strip()
            break

    if not body:
        return None

    if "|" in body:
        left, right = body.split("|", 1)
        cand_dir = left.strip().strip('"').strip("'")
        if cand_dir and Path(cand_dir).is_dir() and right.strip():
            return cand_dir, right.strip()

    return DEFAULT_PROJECT_DIR, body


def _parse_new_file_command(cmd: str) -> tuple[str, str] | None:
    """
    Nhận diện lệnh tạo tệp mới trực tiếp trong VS Code từ Zalo:
    - /newfile <ten_file>
    - /newfile D:\\du_an | <ten_file>
    """
    text = cmd.strip()
    lower = text.lower()
    body = ""

    for prefix in ("/newfile ", "/new ", "/create "):
        if lower.startswith(prefix):
            body = text[len(prefix) :].strip()
            break

    if not body:
        return None

    if "|" in body:
        left, right = body.split("|", 1)
        cand_dir = left.strip().strip('"').strip("'")
        if cand_dir and Path(cand_dir).is_dir() and right.strip():
            return cand_dir, right.strip()

    return DEFAULT_PROJECT_DIR, body


def _parse_rollback_command(cmd: str) -> tuple[bool, str | None]:
    """Nhận diện lệnh hoàn tác giao dịch sửa đa tệp."""
    text = cmd.strip()
    lower = text.lower()

    if lower in {"/rollback", "rollback", "hoàn tác đa tệp", "hoan tac da tep", "hoàn tác sửa đa tệp"}:
        return True, None

    if lower.startswith("/rollback "):
        tx_id = text[len("/rollback ") :].strip()
        return True, (tx_id or None)

    return False, None


async def _run_multi_file_preview(
    zalo: ZaloCloudAgent,
    multi_editor: "MultiFileEditorAgent | None",
    project_dir: str,
    instruction: str,
    chat_history: list[dict],
) -> dict | None:
    """Chạy dry_run sửa đa tệp, gửi bản xem trước về Zalo và trả về pending_action nếu hợp lệ."""
    if multi_editor is None:
        reply = "⚠️ Chưa tìm thấy tệp tools/multi_file_editor.py. Hãy tạo tệp này trước khi dùng sửa đa tệp."
        await zalo.reply_in_cloud(reply)
        chat_history.append({"role": "assistant", "content": reply})
        return None

    await zalo.reply_in_cloud(
        f"🛠️ Đang phân tích dự án `{project_dir}` và tạo bản vá đa tệp..."
    )

    try:
        res = await asyncio.to_thread(
            multi_editor.edit_multi_files,
            project_dir,
            instruction,
            True,  # dry_run=True: luôn xem trước và chờ xác nhận
        )
    except Exception as e:
        reply = f"❌ Lỗi khi lập kế hoạch/tạo bản vá đa tệp: {e}"
        await zalo.reply_in_cloud(reply)
        chat_history.append({"role": "assistant", "content": reply})
        return None

    if not res.get("ok"):
        reply = f"❌ {res.get('summary', 'Không tạo được bản vá hợp lệ.')}"
        await zalo.reply_in_cloud(reply)
        chat_history.append({"role": "assistant", "content": reply})
        return None

    diff_preview = str(res.get("diff_preview") or "").strip()
    preview_file = Path(BACKUP_ROOT_DIR) / "last_preview.diff"
    preview_file.parent.mkdir(parents=True, exist_ok=True)
    preview_file.write_text(diff_preview, encoding="utf-8")

    files_list = ", ".join(res.get("files", []))
    short_diff = diff_preview[:950] + ("\n... (xem đầy đủ tại " + str(preview_file) + ")" if len(diff_preview) > 950 else "")
    reply = (
        f"⚠️ XÁC NHẬN SỬA ĐA TỆP ({len(res.get('files', []))} tệp):\n"
        f"• Thư mục: {project_dir}\n"
        f"• Tệp ảnh hưởng: {files_list}\n"
        f"• Kế hoạch: {res.get('plan', '')}\n\n"
        f"{short_diff}\n\n"
        f"👉 Nhắn OK (hoặc ÁP DỤNG) để ghi thay đổi, hoặc HUY để bỏ qua."
    )
    await zalo.reply_in_cloud(reply)
    chat_history.append({"role": "assistant", "content": reply})
    return {
        "type": "multi_file_edit",
        "project_dir": project_dir,
        "files": res.get("files", []),
        "plan": res.get("plan", ""),
    }


def _execute_coding_pipeline(requirement: str, task_type: str, filename: str) -> tuple[str, str | None]:
    """Chạy cụm Multi-Agent lập trình Python, lưu tệp kết quả và mở lên VS Code."""
    try:
        from graph import build_graph
    except ImportError:
        from core.graph import build_graph  # type: ignore

    app = build_graph()
    initial_state = {
        "requirement": requirement,
        "user_requirement": requirement,
        "task_type": task_type,
        "existing_code": "",
        "code": "",
        "final_code": "",
        "test_code": "",
        "test_results": "",
        "error_log": "",
        "review_feedback": "",
        "iteration": 0,
        "max_iterations": 3,
        "status": "start",
    }

    result_state = app.invoke(initial_state)
    final_code = (
        result_state.get("final_code")
        or result_state.get("code")
        or result_state.get("solution_code")
        or ""
    ).strip()

    if not final_code:
        return "⚠️ Cụm Agent lập trình đã chạy xong nhưng chưa xuất được mã nguồn hoàn chỉnh.", None

    CODE_OUTPUT_DIR.mkdir(parents=True, exist_ok=True)
    saved_file = (CODE_OUTPUT_DIR / filename).resolve()
    saved_file.write_text(final_code + "\n", encoding="utf-8")

    try:
        AppControlAgent.open_in_vscode(str(saved_file))
        vscode_note = f"Đã tự động mở trong VS Code: {saved_file}"
    except Exception as e:
        vscode_note = f"Đã lưu tại: {saved_file} (chưa mở được VS Code: {e})"

    review_note = str(result_state.get("review_feedback") or "").strip()
    summary = f"✅ Hoàn tất lập trình & kiểm thử!\n• {vscode_note}"
    if review_note:
        summary += f"\n• Đánh giá Ruff/Reviewer: {review_note[:400]}"

    return summary, str(saved_file)


async def run_zalo_assistant():
    zalo = ZaloCloudAgent(profile_dir="D:/zalo_profile", headless=False)
    social = SocialMessagingAgent(profile_dir="D:/social_profile", headless=False) if SocialMessagingAgent else None
    multi_editor = (
        MultiFileEditorAgent(backup_root=BACKUP_ROOT_DIR, llm_role_name="code")
        if MultiFileEditorAgent
        else None
    )
    chat_history: list[dict] = []

    await zalo.wait_until_logged_in()
    await zalo.go_to_my_cloud()

    last_processed = await zalo.get_latest_cloud_command()
    pending_action: dict | None = None

    await zalo.reply_in_cloud(
        "Trợ lý điều khiển Laptop, Ứng dụng, Sửa đa tệp, Mạng xã hội & Web Research đã sẵn sàng!"
    )
    print("🚀 Đang lắng nghe lệnh từ Zalo 'Cloud của tôi'...")

    try:
        while True:
            await asyncio.sleep(POLL_INTERVAL)
            cmd = await zalo.get_latest_cloud_command()

            if not cmd or cmd == last_processed:
                continue

            last_processed = cmd
            normalized = cmd.strip().lower()
            print(f"📩 Nhận lệnh mới: {cmd}")

            if normalized in {"/stop", "tắt trợ lý", "tat tro ly"}:
                await zalo.reply_in_cloud("Đã tắt trợ lý điều khiển từ xa trên laptop.")
                break

            if pending_action is not None:
                if normalized in {"ok", "có", "co", "gửi", "gui", "xác nhận", "đồng ý", "áp dụng", "ap dung"}:
                    task = pending_action
                    pending_action = None
                    try:
                        if task["type"] == "zalo_send":
                            sent_to = await zalo.send_contact_message(
                                task["recipient"],
                                task["content"],
                                fallback_name=task.get("raw_recipient"),
                            )
                            reply = f"✅ Đã gửi cho [{sent_to}]: \"{task['content']}\""
                            await zalo.reply_in_cloud(reply)
                            chat_history.append({"role": "assistant", "content": reply})

                        elif task["type"] == "social_send":
                            if social is None:
                                raise RuntimeError("Chưa cấu hình mô-đun tools/social_messaging_agent.py.")
                            plat_label = "Instagram" if task["platform"] == "instagram" else "Facebook Messenger"
                            sent_to = await social.send_message(
                                task["platform"], task["recipient"], task["content"]
                            )
                            reply = f"✅ Đã gửi tin [{plat_label}] cho [{sent_to}]: \"{task['content']}\""
                            await zalo.reply_in_cloud(reply)
                            chat_history.append({"role": "assistant", "content": reply})

                        elif task["type"] == "pc_power":
                            mode_label = "Sleep" if task["mode"] == "sleep" else "tắt máy sau 60 giây"
                            await zalo.reply_in_cloud(f"⚡ Đang thực hiện {mode_label}...")
                            await asyncio.to_thread(PCControlAgent.power_action, task["mode"])

                        elif task["type"] == "pc_shell":
                            output = await asyncio.to_thread(PCControlAgent.run_powershell, task["command"])
                            reply = f"✅ Kết quả thực thi:\n{output}"
                            await zalo.reply_in_cloud(reply)
                            chat_history.append({"role": "assistant", "content": reply})

                        elif task["type"] == "multi_file_edit":
                            if multi_editor is None:
                                raise RuntimeError("Chưa cấu hình mô-đun tools/multi_file_editor.py.")
                            apply_res = await asyncio.to_thread(multi_editor.apply_pending)
                            prefix = "✅" if apply_res.get("ok") else "⚠️"
                            reply = f"{prefix} {apply_res['summary']}"
                            if apply_res.get("ok"):
                                raw_files = apply_res.get("files") or task.get("files", [])
                                proj_root = Path(task.get("project_dir") or DEFAULT_PROJECT_DIR).resolve()
                                opened_count = 0
                                for fitem in raw_files:
                                    if opened_count >= 5:
                                        break
                                    fpath = Path(fitem)
                                    if not fpath.is_absolute():
                                        fpath = (proj_root / fpath).resolve()
                                    if not fpath.is_file():
                                        continue
                                    try:
                                        await asyncio.to_thread(AppControlAgent.open_in_vscode, str(fpath))
                                        opened_count += 1
                                    except Exception:
                                        pass
                                if opened_count > 0:
                                    reply += f"\n• Đã mở {opened_count} tệp trong VS Code."
                            await zalo.reply_in_cloud(reply)
                            chat_history.append({"role": "assistant", "content": reply})
                    except Exception as e:
                        await zalo.reply_in_cloud(f"❌ Thực thi thất bại: {e}")

                elif normalized in {"huy", "hủy", "không", "khong", "cancel"}:
                    if pending_action.get("type") == "multi_file_edit" and multi_editor is not None:
                        multi_editor.pending_path.unlink(missing_ok=True)
                    pending_action = None
                    await zalo.reply_in_cloud("🚫 Đã hủy thao tác.")
                else:
                    await zalo.reply_in_cloud(
                        "⚠️ Bạn đang có thao tác chờ xác nhận. Hãy nhắn OK (hoặc ÁP DỤNG) để thực hiện, hoặc HUY để bỏ qua."
                    )
                continue

            # --- LỆNH TRỰC TIẾP CHO SỬA ĐA TỆP, TẠO TỆP MỚI & HOÀN TÁC ---
            direct_edit = _parse_multi_edit_command(cmd)
            if direct_edit is not None:
                project_dir, instruction = direct_edit
                chat_history.append({"role": "user", "content": cmd})
                pending_action = await _run_multi_file_preview(
                    zalo, multi_editor, project_dir, instruction, chat_history
                )
                continue

            new_file_cmd = _parse_new_file_command(cmd)
            if new_file_cmd is not None:
                project_dir, target_file = new_file_cmd
                chat_history.append({"role": "user", "content": cmd})
                try:
                    msg = await asyncio.to_thread(
                        AppControlAgent.create_file_in_vscode,
                        file_path=target_file,
                        content="",
                        project_dir=project_dir,
                        overwrite=False,
                        line=1,
                    )
                    await asyncio.sleep(1.0)
                    shot_path = await asyncio.to_thread(PCControlAgent.take_screenshot)
                    await zalo.send_file_in_cloud(shot_path, caption=f"✅ {msg}")
                    chat_history.append({"role": "assistant", "content": msg})
                except Exception as e:
                    reply = f"❌ Lỗi khi tạo tệp trong VS Code: {e}"
                    await zalo.reply_in_cloud(reply)
                    chat_history.append({"role": "assistant", "content": reply})
                continue

            is_rollback, rollback_tx = _parse_rollback_command(cmd)
            if is_rollback:
                chat_history.append({"role": "user", "content": cmd})
                if multi_editor is None:
                    reply = "⚠️ Chưa cấu hình mô-đun tools/multi_file_editor.py."
                else:
                    try:
                        rb_res = await asyncio.to_thread(multi_editor.rollback, rollback_tx)
                        prefix = "↩️" if rb_res.get("ok") else "⚠️"
                        reply = f"{prefix} {rb_res['summary']}"
                    except Exception as e:
                        reply = f"❌ Lỗi khi hoàn tác: {e}"
                await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})
                continue

            decision = await asyncio.to_thread(
                MainOrchestrator.process_message,
                cmd,
                "",
                chat_history[-10:],
            )
            chat_history.append({"role": "user", "content": cmd})

            # --- 0. NHÁNH SỬA ĐA TỆP & HOÀN TÁC (KHI ORCHESTRATOR ĐỊNH TUYẾN) ---
            if decision.action == "multi_file_edit":
                project_dir = str(getattr(decision, "project_dir", "") or "").strip() or DEFAULT_PROJECT_DIR
                instruction = (
                    str(getattr(decision, "edit_instruction", "") or "").strip()
                    or str(getattr(decision, "refined_requirement", "") or "").strip()
                    or cmd
                )
                pending_action = await _run_multi_file_preview(
                    zalo, multi_editor, project_dir, instruction, chat_history
                )

            elif decision.action == "multi_file_rollback":
                if multi_editor is None:
                    reply = "⚠️ Chưa cấu hình mô-đun tools/multi_file_editor.py."
                else:
                    try:
                        tx_id = str(getattr(decision, "tx_id", "") or "").strip() or None
                        rb_res = await asyncio.to_thread(multi_editor.rollback, tx_id)
                        prefix = "↩️" if rb_res.get("ok") else "⚠️"
                        reply = f"{prefix} {rb_res['summary']}"
                    except Exception as e:
                        reply = f"❌ Lỗi khi hoàn tác: {e}"
                await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})

            # --- 1. NHÁNH MỞ & ĐIỀU KHIỂN ỨNG DỤNG (WORD, EXCEL, VS CODE, VISUAL STUDIO, UI) ---
            elif decision.action == "app_control":
                try:
                    mode = decision.app_mode
                    if mode == "workflow":
                        msg = await asyncio.to_thread(
                            AppControlAgent.run_app_workflow,
                            decision.app_name,
                            decision.app_window,
                            decision.app_steps or [],
                        )
                    elif mode == "vscode_open":
                        msg = await asyncio.to_thread(
                            AppControlAgent.open_in_vscode,
                            target_path=decision.app_target,
                            line=decision.app_line,
                            base_dir=getattr(decision, "project_dir", "") or DEFAULT_PROJECT_DIR,
                        )
                    elif mode == "vscode_create":
                        msg = await asyncio.to_thread(
                            AppControlAgent.create_file_in_vscode,
                            file_path=decision.app_target,
                            content=getattr(decision, "app_content", ""),
                            project_dir=getattr(decision, "project_dir", "") or DEFAULT_PROJECT_DIR,
                            overwrite=False,
                            line=decision.app_line or 1,
                        )
                    elif mode == "vscode_cmd":
                        msg = await asyncio.to_thread(
                            AppControlAgent.run_vscode_command, decision.app_target
                        )
                    elif mode == "ui_click":
                        msg = await asyncio.to_thread(
                            AppControlAgent.click_ui_button, decision.app_window, decision.app_target
                        )
                    elif mode == "ui_hotkey":
                        msg = await asyncio.to_thread(
                            AppControlAgent.send_hotkey_to_window, decision.app_window, decision.app_target
                        )
                    elif mode == "ui_type":
                        msg = await asyncio.to_thread(
                            AppControlAgent.type_text_in_window,
                            decision.app_window,
                            decision.app_target,
                            decision.app_press_enter,
                        )
                    else:
                        msg = "Chế độ điều khiển ứng dụng không hợp lệ."

                    await asyncio.sleep(1.0)
                    shot_path = await asyncio.to_thread(PCControlAgent.take_screenshot)
                    await zalo.send_file_in_cloud(shot_path, caption=f"✅ {msg}")
                    chat_history.append({"role": "assistant", "content": msg})
                except Exception as e:
                    await zalo.reply_in_cloud(f"❌ Lỗi điều khiển ứng dụng: {e}")

            # --- 2. NHÁNH LẬP TRÌNH PYTHON MULTI-AGENT + MỞ VS CODE ---
            elif decision.action == "delegate_code":
                await zalo.reply_in_cloud(
                    f"⚙️ Đang chạy cụm Multi-Agent lập trình cho tệp `{decision.code_filename}`..."
                )
                try:
                    summary, saved_path = await asyncio.to_thread(
                        _execute_coding_pipeline,
                        decision.refined_requirement,
                        decision.task_type,
                        decision.code_filename,
                    )
                    if saved_path:
                        await zalo.send_file_in_cloud(saved_path, caption=summary)
                    else:
                        await zalo.reply_in_cloud(summary)
                    chat_history.append({"role": "assistant", "content": summary})
                except Exception as e:
                    await zalo.reply_in_cloud(f"❌ Lỗi khi chạy cụm lập trình: {e}")

            # --- 3. NHÁNH WEB RESEARCH KÈM LINK & ẢNH MINH HỌA ---
            elif decision.action == "web_research":
                label = "hình ảnh" if decision.research_type == "images" else "thông tin & ảnh minh họa"
                await zalo.reply_in_cloud(
                    f"🔎 Đang tìm kiếm {label} cho từ khóa: \"{decision.research_query}\"..."
                )
                try:
                    report, screenshots = await WebResearchAgent.research(
                        query=decision.research_query,
                        search_type=decision.research_type,
                        max_sources=3,
                        max_screenshots=2,
                    )
                    await zalo.reply_in_cloud(report)
                    chat_history.append({"role": "assistant", "content": report})

                    for idx, shot in enumerate(screenshots, start=1):
                        caption = f"🖼️ Ảnh {idx} ({shot['title']}):\n{shot['url']}"
                        await zalo.send_file_in_cloud(shot["path"], caption=caption)
                except Exception as e:
                    await zalo.reply_in_cloud(f"❌ Lỗi khi tìm kiếm web: {e}")

            # --- 4. NHÁNH ĐIỀU KHIỂN ZALO & MẠNG XÃ HỘI (FACEBOOK, INSTAGRAM) ---
            elif decision.action == "zalo_read":
                try:
                    matched_name, msgs = await zalo.read_contact_messages(
                        decision.zalo_recipient, limit=decision.zalo_limit
                    )
                    if not msgs:
                        reply = f"Không tìm thấy tin nhắn văn bản gần đây với [{matched_name}]."
                    else:
                        formatted_msgs = "\n".join(f"• {m}" for m in msgs)
                        reply = f"📩 {len(msgs)} tin gần nhất với [{matched_name}]:\n{formatted_msgs}"
                except Exception as e:
                    reply = f"❌ Không đọc được tin nhắn của '{decision.zalo_recipient}': {e}"
                await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})

            elif decision.action == "zalo_send":
                try:
                    matched_name = await zalo.check_recipient_name(decision.zalo_recipient)
                    pending_action = {
                        "type": "zalo_send",
                        "recipient": matched_name,
                        "raw_recipient": decision.zalo_recipient,
                        "content": decision.zalo_content,
                    }
                    reply = (
                        f"⚠️ XÁC NHẬN GỬI TIN ZALO:\n"
                        f"• Người nhận: [{matched_name}]\n"
                        f"• Nội dung: \"{decision.zalo_content}\"\n"
                        f"👉 Nhắn OK để gửi, hoặc HUY để hủy."
                    )
                except Exception as e:
                    reply = f"❌ Không tìm thấy '{decision.zalo_recipient}' trên Zalo: {e}"
                await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})

            elif decision.action == "social_send":
                plat_label = "Instagram" if decision.social_platform == "instagram" else "Facebook Messenger"
                if social is None:
                    reply = f"⚠️ Chưa tạo tệp tools/social_messaging_agent.py để gửi tin {plat_label}."
                else:
                    try:
                        matched_name = await social.check_recipient(
                            decision.social_platform, decision.social_recipient
                        )
                        pending_action = {
                            "type": "social_send",
                            "platform": decision.social_platform,
                            "recipient": matched_name,
                            "content": decision.social_content,
                        }
                        reply = (
                            f"⚠️ XÁC NHẬN GỬI TIN {plat_label.upper()}:\n"
                            f"• Người nhận: [{matched_name}]\n"
                            f"• Nội dung: \"{decision.social_content}\"\n"
                            f"👉 Nhắn OK để gửi, hoặc HUY để hủy."
                        )
                    except Exception as e:
                        reply = f"❌ Lỗi tìm người nhận trên {plat_label}: {e}"
                await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})

            # --- 5. NHÁNH ĐIỀU KHIỂN LAPTOP WINDOWS ---
            elif decision.action == "pc_screenshot":
                try:
                    print("📸 Đang chụp màn hình laptop...")
                    img_path = await asyncio.to_thread(PCControlAgent.take_screenshot)
                    print(f"📤 Đang gửi ảnh ({img_path}) lên Zalo...")
                    await zalo.send_file_in_cloud(img_path, caption="📸 Ảnh chụp màn hình laptop hiện tại.")
                    chat_history.append({"role": "assistant", "content": "[Đã gửi ảnh chụp màn hình laptop]"})
                    print("✅ Đã gửi ảnh chụp màn hình thành công!")
                except Exception as e:
                    print(f"❌ Lỗi chụp màn hình: {e}")
                    await zalo.reply_in_cloud(f"❌ Lỗi chụp màn hình: {e}")

            elif decision.action == "pc_system":
                try:
                    status = await asyncio.to_thread(PCControlAgent.get_system_status)
                    reply = f"💻 Trạng thái laptop:\n{status}"
                except Exception as e:
                    reply = f"❌ Không kiểm tra được hệ thống: {e}"
                await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})

            elif decision.action == "pc_open":
                try:
                    msg = await asyncio.to_thread(PCControlAgent.open_target, decision.pc_target)
                    reply = f"✅ {msg}"
                except Exception as e:
                    reply = f"❌ Không mở được '{decision.pc_target}': {e}"
                await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})

            elif decision.action == "pc_find_file":
                files = await asyncio.to_thread(PCControlAgent.search_files, decision.pc_keyword)
                if not files:
                    reply = f"Không tìm thấy tệp nào khớp với '{decision.pc_keyword}'."
                    await zalo.reply_in_cloud(reply)
                elif decision.pc_send_to_zalo:
                    try:
                        await zalo.send_file_in_cloud(files[0], caption=f"📎 Đã gửi tệp: {files[0]}")
                        reply = f"Đã gửi tệp {files[0]}"
                    except Exception as e:
                        reply = f"❌ Tìm thấy tệp {files[0]} nhưng lỗi khi gửi: {e}"
                        await zalo.reply_in_cloud(reply)
                else:
                    listing = "\n".join(f"{i + 1}. {p}" for i, p in enumerate(files))
                    reply = f"📂 Tìm thấy {len(files)} tệp:\n{listing}"
                    await zalo.reply_in_cloud(reply)
                chat_history.append({"role": "assistant", "content": reply})

            elif decision.action == "pc_power":
                mode = decision.pc_power_mode
                if mode in {"lock", "cancel_shutdown"}:
                    msg = await asyncio.to_thread(PCControlAgent.power_action, mode)
                    reply = f"🔒 {msg}"
                    await zalo.reply_in_cloud(reply)
                    chat_history.append({"role": "assistant", "content": reply})
                else:
                    pending_action = {"type": "pc_power", "mode": mode}
                    label = "đưa laptop vào chế độ Sleep" if mode == "sleep" else "tắt nguồn laptop (sau 60s)"
                    await zalo.reply_in_cloud(f"⚠️ Xác nhận {label}? Nhắn OK để thực hiện hoặc HUY để bỏ qua.")

            elif decision.action == "pc_shell":
                pending_action = {
                    "type": "pc_shell",
                    "command": decision.pc_ps_command,
                    "desc": decision.pc_description,
                }
                await zalo.reply_in_cloud(
                    f"⚠️ XÁC NHẬN CHẠY LỆNH WINDOWS:\n"
                    f"• Tác vụ: {decision.pc_description}\n"
                    f"• Lệnh: {decision.pc_ps_command}\n"
                    f"👉 Nhắn OK để chạy, hoặc HUY để hủy."
                )

            # --- 6. NHÁNH HỘI THOẠI TRỰC TIẾP ---
            elif decision.action == "chat":
                await zalo.reply_in_cloud(decision.chat_reply)
                chat_history.append({"role": "assistant", "content": decision.chat_reply})

    finally:
        if social is not None:
            await social.close()
        await zalo.close()


if __name__ == "__main__":
    asyncio.run(run_zalo_assistant())