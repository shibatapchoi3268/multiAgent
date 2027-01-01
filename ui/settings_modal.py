import streamlit as st
from core.model_manager import PROVIDER_CATALOG, TASK_ROLES, ModelManager


class ApiSettingsModal:
    """Hộp thoại cài đặt API Key và phân bổ Model theo từng tầng xử lý."""

    @staticmethod
    @st.dialog("⚙️ Setting API Key & Phân bổ Model", width="large")
    def open() -> None:
        tab_keys, tab_assign = st.tabs(
            ["🔑 Thêm & Quản lý API Key", "🎯 Phân bổ Model theo vai trò"]
        )

        # =====================================================================
        # TAB 1: THÊM MỚI GOOGLE AI STUDIO KEY / HÃNG KHÁC & GÁN NHANH VAI TRÒ
        # =====================================================================
        with tab_keys:
            st.markdown("**➕ Thêm Model & API Key mới**")
            providers = list(PROVIDER_CATALOG.keys())

            col_p, col_m = st.columns(2)
            with col_p:
                provider = st.selectbox(
                    "Nhà phát triển:",
                    options=providers,
                    index=0,
                    key="modal_new_provider",
                )
            with col_m:
                available_models = PROVIDER_CATALOG[provider]["models"]
                model_name = st.selectbox(
                    "Tên Model:",
                    options=available_models,
                    key=f"modal_new_model_{provider}",
                )

            role_options = {
                "chat": "🧠 Mô hình chính (Giao tiếp & Điều phối phân việc)",
                "code": "💻 Mô hình quản lý Code Agent (Planner, Coder, Debugger)",
                "review": "🔎 Mô hình kiểm duyệt chất lượng (Reviewer)",
                "image": "🎨 Mô hình tạo ảnh & sơ đồ",
                "": "📁 Chỉ lưu vào danh sách (chưa gán ngay)",
            }
            quick_assign = st.selectbox(
                "Gán vai trò ngay sau khi lưu:",
                options=list(role_options.keys()),
                index=0,
                format_func=lambda k: role_options[k],
                key="modal_quick_assign_role",
            )

            api_key = st.text_input(
                "API Key:",
                type="password",
                placeholder="Dán Google AI Studio API Key (AIzaSy...) tại đây...",
                key="modal_new_api_key",
            )

            if st.button(
                "💾 Lưu & Áp dụng",
                type="primary",
                use_container_width=True,
                key="modal_save_key_btn",
            ):
                if not api_key.strip():
                    st.error("Vui lòng nhập API Key trước khi lưu.")
                else:
                    saved_label = ModelManager.save_model(
                        provider=provider,
                        model_name=model_name,
                        api_key=api_key,
                        assign_role=quick_assign,
                    )
                    st.success(f"Đã lưu và kích hoạt: **{saved_label}**")
                    st.rerun()

            st.divider()
            st.markdown("**📋 Danh sách API Key đã lưu**")

            custom_models = ModelManager.list_custom_models()
            if not custom_models:
                st.info(
                    "Chưa có API Key tùy chỉnh nào. Hãy dán Google AI Studio API Key ở trên để làm Mô hình chính."
                )
            else:
                for item in custom_models:
                    c_info, c_switch, c_del = st.columns([2.4, 2.3, 0.7])
                    with c_info:
                        st.markdown(f"**{item['model_name']}**")
                        st.caption(
                            f"{item['provider']} • `{ModelManager.mask_api_key(item.get('api_key', ''))}`"
                        )
                    with c_switch:
                        prov_models = PROVIDER_CATALOG.get(item["provider"], {}).get(
                            "models", [item["model_name"]]
                        )
                        cur_idx = (
                            prov_models.index(item["model_name"])
                            if item["model_name"] in prov_models
                            else 0
                        )
                        picked = st.selectbox(
                            "Đổi model:",
                            options=prov_models,
                            index=cur_idx,
                            label_visibility="collapsed",
                            key=f"sw_sel_{item['id']}",
                        )
                        if picked != item["model_name"]:
                            ModelManager.update_model_name(item["id"], picked)
                            st.rerun()
                    with c_del:
                        if st.button("Xóa", key=f"modal_del_{item['id']}"):
                            ModelManager.delete_model(item["id"])
                            st.rerun()

        # =====================================================================
        # TAB 2: PHÂN BỔ CHI TIẾT MODEL CHO TỪNG TÁC VỤ
        # =====================================================================
        with tab_assign:
            st.caption(
                "Cấu hình mô hình đảm nhiệm từng tầng: Mô hình chính điều phối và cụm Agent kỹ thuật."
            )

            all_models = ModelManager.list_models()
            model_map = {m["id"]: m for m in all_models}
            model_ids = list(model_map.keys())
            current_assignments = ModelManager.get_role_assignments()

            selected_assignments = {}
            for role_key, role_meta in TASK_ROLES.items():
                current_id = current_assignments.get(role_key, model_ids[0])
                default_idx = model_ids.index(current_id) if current_id in model_ids else 0

                selected_id = st.selectbox(
                    label=role_meta["label"],
                    options=model_ids,
                    index=default_idx,
                    format_func=lambda mid: ModelManager.format_label(model_map[mid]),
                    help=role_meta["desc"],
                    key=f"modal_assign_{role_key}",
                )
                selected_assignments[role_key] = selected_id

            st.divider()
            if st.button(
                "✅ Lưu phân bổ Model",
                type="primary",
                use_container_width=True,
                key="save_role_assignments_btn",
            ):
                ModelManager.set_role_assignments(selected_assignments)
                st.rerun()