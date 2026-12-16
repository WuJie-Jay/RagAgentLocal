"""
企业级智能知识库 Agent 系统 - Streamlit 前端
标题统一优化 | 清空对话越界修复 | 发送打断不丢失
"""
import streamlit as st
import requests
import json
import uuid
import time
import os

# ===================== 全局配置 =====================
st.set_page_config(
    page_title="智能知识库 Agent 系统",
    page_icon="🤖",
    layout="wide",
    initial_sidebar_state="expanded"
)

# [v1.3.0 改动] 支持环境变量覆盖：容器内由 compose 注入 API_BASE=http://backend:8001
API_BASE = os.getenv("API_BASE", "http://localhost:8001")


# ===================== 初始化会话状态 =====================
def init_session_state():
    defaults = {
        "current_kb": "default",
        "session_id": str(uuid.uuid4()),
        "messages": [],
        "kb_list": [],
        "kb_list_loaded": False,
        "show_stats_info": False,
        "stats_data": {},
        "show_delete_confirm": False,
        "is_generating": False,
        "temp_answer": "",
        # 知识库类长操作进行中的标志，非空时相关按钮全部禁用，避免重复点击
        "kb_busy": None,
        "kb_task": None
    }
    for key, value in defaults.items():
        if key not in st.session_state:
            st.session_state[key] = value


init_session_state()


# ===================== 后端接口封装 =====================
def api_get(path: str, params: dict = None):
    try:
        resp = requests.get(f"{API_BASE}{path}", params=params, timeout=30)
        resp.raise_for_status()
        res = resp.json()
        if not isinstance(res, dict) or "code" not in res:
            return {"code": -1, "message": "接口返回格式异常", "data": None}
        return res
    except Exception as e:
        return {"code": -1, "message": f"连接失败：{str(e)}", "data": None}


def api_post(path: str, data: dict = None, timeout: int = 60):
    try:
        resp = requests.post(f"{API_BASE}{path}", json=data, timeout=timeout)
        resp.raise_for_status()
        res = resp.json()
        if not isinstance(res, dict) or "code" not in res:
            return {"code": -1, "message": "接口返回格式异常", "data": None}
        return res
    except requests.exceptions.ReadTimeout:
        return {"code": -1, "message": "请求超时，模型正在处理中，请稍后重试或减少思考步数", "data": None}
    except Exception as e:
        return {"code": -1, "message": f"连接失败：{str(e)}", "data": None}


def refresh_kb_list():
    res = api_get("/api/kb/list")
    if res.get("code") == 200:
        data_list = res.get("data", [])
        st.session_state.kb_list = [item.get("name", "") for item in data_list if isinstance(item, dict)]
        st.session_state.kb_list_loaded = True
        return True
    st.session_state.kb_list_loaded = False
    return False


def stream_agent_answer(question: str, collection_name: str, session_id: str, placeholder, status_box):
    """
    消费 /api/agent/chat/stream 的 SSE 流：工具进度 → 参考资料 → 答案逐 token 渲染
    :return: (answer, contexts)
    """
    answer = ""
    contexts = []
    payload = {
        "session_id": session_id,
        "question": question,
        "collection_name": collection_name,
        "max_steps": 5
    }
    try:
        with requests.post(
            f"{API_BASE}/api/agent/chat/stream",
            json=payload,
            stream=True,
            timeout=(10, 300)
        ) as resp:
            if resp.status_code != 200:
                return f"请求失败：HTTP {resp.status_code}", []

            for raw in resp.iter_lines(decode_unicode=True):
                if not raw or not raw.startswith("data: "):
                    continue
                try:
                    event = json.loads(raw[len("data: "):])
                except json.JSONDecodeError:
                    continue

                if event.get("status"):
                    status_box.info(f"🧠 {event['status']}…")
                elif "contexts" in event:
                    contexts = event.get("contexts") or []
                    status_box.info("📚 已找到参考资料，正在组织回答…")
                elif "content" in event:
                    if not answer:
                        status_box.empty()
                    answer += event["content"]
                    placeholder.markdown(answer + "▌")
                    st.session_state.temp_answer = answer
                elif event.get("done"):
                    break
                elif "error" in event:
                    return answer or f"生成失败：{event['error']}", contexts
    except Exception as e:
        return answer or f"连接失败：{str(e)}", contexts

    return answer, contexts


if not st.session_state.kb_list_loaded:
    refresh_kb_list()


# ===================== 侧边栏 =====================
with st.sidebar:
    st.markdown("### 🤖 企业级智能知识库 Agent 系统")
    st.divider()

    st.subheader("知识库管理")
    _busy = st.session_state.kb_busy            # None / "build" / "delete"
    _busy_hint = {
        "build": "建库进行中，完成前已禁用相关操作",
        "delete": "删除进行中，完成前已禁用相关操作",
    }
    if _busy:
        st.info(f"⏳ {_busy_hint.get(_busy, '操作进行中')}")

    if not st.session_state.kb_list_loaded:
        st.error("知识库列表加载失败，请检查后端服务")
        if st.button("🔄 重试加载", use_container_width=True, disabled=_busy is not None):
            refresh_kb_list()
            st.rerun()

    kb_names = st.session_state.kb_list if st.session_state.kb_list else ["default"]
    current_kb = st.session_state.current_kb
    default_idx = kb_names.index(current_kb) if current_kb in kb_names else 0
    selected_kb = st.selectbox("当前使用知识库", options=kb_names, index=default_idx, disabled=_busy is not None)

    if selected_kb != st.session_state.current_kb:
        st.session_state.current_kb = selected_kb
        st.session_state.messages = []
        st.session_state.session_id = str(uuid.uuid4())
        st.session_state.show_stats_info = False
        st.session_state.show_delete_confirm = False
        st.session_state.stats_data = {}
        st.session_state.is_generating = False
        st.session_state.temp_answer = ""
        st.rerun()

    # 统计与删除
    col_stats, col_delete = st.columns(2, gap="small")
    with col_stats:
        if st.button("📊 统计", use_container_width=True, disabled=_busy is not None):
            res = api_post("/api/kb/stats", {"collection_name": selected_kb})
            if res.get("code") == 200:
                st.session_state.stats_data = res.get("data", {})
                st.session_state.show_stats_info = True
            else:
                st.session_state.stats_data = {"error": res.get("message", "获取失败")}
                st.session_state.show_stats_info = True

    with col_delete:
        if st.button("🗑️ 删除", use_container_width=True, type="secondary", disabled=_busy is not None):
            if selected_kb == "default":
                st.toast("默认知识库不可删除", icon="⚠️")
            else:
                st.session_state.show_delete_confirm = True

    # 统计结果卡片
    if st.session_state.show_stats_info:
        stats_card = st.container(border=True)
        with stats_card:
            data = st.session_state.stats_data
            if "error" in data:
                st.error(data["error"])
            else:
                st.markdown("✅ **查询成功**")
                st.metric("文档块数", f"{data.get('chunk_count', '未知')} 条")
                st.metric("向量维度", data.get('embedding_dim', '未知'))

    # 删除确认卡片
    if st.session_state.show_delete_confirm:
        warn_card = st.container(border=True)
        with warn_card:
            st.warning("⚠️ 确认删除该知识库？删除后不可恢复")
            col_yes, col_no = st.columns(2, gap="small")
            with col_yes:
                if st.button("确认删除", type="primary", use_container_width=True, disabled=_busy is not None):
                    # 两段式：这一轮只置标志并刷新，下一轮按钮即为禁用态，避免连点重复提交
                    st.session_state.kb_busy = "delete"
                    st.session_state.kb_task = {"kind": "delete", "name": selected_kb}
                    st.rerun()
            with col_no:
                if st.button("取消", use_container_width=True, disabled=_busy is not None):
                    st.session_state.show_delete_confirm = False
                    st.rerun()

    # 删除执行段：此时所有知识库按钮已禁用
    if st.session_state.kb_busy == "delete":
        task = st.session_state.kb_task or {}
        target_kb = task.get("name", selected_kb)
        with st.spinner(f"正在删除「{target_kb}」…"):
            res = api_post("/api/kb/delete", {"collection_name": target_kb}, timeout=120)
        st.session_state.kb_busy = None
        st.session_state.kb_task = None
        st.session_state.show_delete_confirm = False
        st.session_state.show_stats_info = False
        # 40401 说明该库已被删除（例如上一次点击已成功），按幂等成功处理
        if res.get("code") in (200, 40401):
            st.toast("删除成功" if res.get("code") == 200 else "该知识库已不存在", icon="✅")
            st.session_state.current_kb = "default"
            refresh_kb_list()
            st.session_state.messages = []
            st.session_state.session_id = str(uuid.uuid4())
            st.session_state.is_generating = False
            st.session_state.temp_answer = ""
            time.sleep(0.3)
            st.rerun()
        else:
            st.error(f"删除失败：{res.get('message', '未知错误')}")

    st.divider()

    st.subheader("构建知识库")
    new_kb_name = st.text_input("知识库名称", value="new_kb", disabled=_busy is not None)

    def _after_build_ok(res, kb_name):
        data = res.get("data", {})
        st.success(f"""
        ✅ 构建成功
        - 知识库：{data.get('collection', '')}
        - 分块数量：{data.get('chunk_count', 0)}
        """)
        refresh_kb_list()
        st.session_state.current_kb = kb_name
        st.rerun()

    tab_upload, tab_path = st.tabs(["上传文件", "服务器路径"])

    with tab_upload:
        uploaded_file = st.file_uploader(
            "选择文档", type=["md", "txt", "pdf", "docx"], disabled=_busy is not None
        )
        if st.button("⬆️ 上传并构建", use_container_width=True, type="primary", disabled=_busy is not None):
            if not uploaded_file or not new_kb_name:
                st.warning("请选择文件并填写知识库名称")
            else:
                # 文件内容先存进 session_state，下一轮禁用按钮后再真正上传
                st.session_state.kb_busy = "build"
                st.session_state.kb_task = {
                    "kind": "upload",
                    "name": new_kb_name,
                    "filename": uploaded_file.name,
                    "data": uploaded_file.getvalue()
                }
                st.rerun()

    with tab_path:
        file_path = st.text_input(
            "文档本地路径",
            placeholder="需位于 ALLOWED_DOC_DIRS 白名单目录内",
            disabled=_busy is not None
        )
        if st.button("✅ 开始构建", use_container_width=True, type="primary", disabled=_busy is not None):
            if not file_path or not new_kb_name:
                st.warning("请填写完整路径和知识库名称")
            else:
                st.session_state.kb_busy = "build"
                st.session_state.kb_task = {"kind": "path", "name": new_kb_name, "path": file_path}
                st.rerun()

    # 建库执行段：此时所有知识库按钮已禁用
    if st.session_state.kb_busy == "build":
        task = st.session_state.kb_task or {}
        kb_name = task.get("name", new_kb_name)
        kind = task.get("kind")
        with st.spinner("正在上传、解析并构建知识库…" if kind == "upload" else "正在解析文档并构建知识库…"):
            if kind == "upload":
                try:
                    resp = requests.post(
                        f"{API_BASE}/api/kb/upload",
                        files={"file": (task.get("filename", "doc.md"), task.get("data", b""))},
                        data={"collection_name": kb_name},
                        timeout=300
                    )
                    res = resp.json()
                except Exception as e:
                    res = {"code": -1, "message": f"上传失败：{str(e)}"}
            else:
                res = api_post("/api/kb/build", {"file_path": task.get("path", ""), "collection_name": kb_name}, timeout=300)

        st.session_state.kb_busy = None
        st.session_state.kb_task = None
        if res.get("code") == 200:
            _after_build_ok(res, kb_name)
        else:
            st.error(f"构建失败：{res.get('message', '未知错误')}")

    st.divider()

    # ========== 清空对话同步重置生成状态 ==========
    if st.button("🗑️ 清空当前对话", use_container_width=True, disabled=_busy is not None):
        st.session_state.messages = []
        st.session_state.session_id = str(uuid.uuid4())
        st.session_state.is_generating = False
        st.session_state.temp_answer = ""
        st.rerun()

    st.caption("v1.5.0 · 全本地化部署")


# ===================== 主区域 =====================
_elapsed = getattr(st.session_state, "last_elapsed", None)
_caption = f"当前知识库：**{st.session_state.current_kb}** | 模式：Agent 智能体（流式）"
if _elapsed:
    _caption += f" | 上一轮耗时：{_elapsed}s"
st.caption(_caption)
st.divider()

if not st.session_state.kb_list_loaded:
    st.error(f"⚠️  后端服务未连接，请确认后端服务已启动且可访问 {API_BASE}")
    st.stop()

# 打断兜底：上次生成被中断时自动补入历史
if st.session_state.is_generating and st.session_state.temp_answer:
    st.session_state.messages.append({
        "role": "assistant",
        "content": st.session_state.temp_answer,
        "contexts": []
    })
    st.session_state.is_generating = False
    st.session_state.temp_answer = ""

# 处理用户输入
user_input = st.chat_input("请输入你的问题...")
if user_input:
    # 发新问题前先收尾上一轮未完成的回答
    if st.session_state.is_generating and st.session_state.temp_answer:
        st.session_state.messages.append({
            "role": "assistant",
            "content": st.session_state.temp_answer,
            "contexts": []
        })

    st.session_state.messages.append({
        "role": "user",
        "content": user_input
    })
    st.session_state.is_generating = True
    st.session_state.temp_answer = ""
    st.rerun()

# 渲染所有历史消息
for idx, msg in enumerate(st.session_state.messages):
    msg_role = msg.get("role", "user")
    msg_content = msg.get("content", "")
    with st.chat_message(msg_role):
        st.markdown(msg_content)
        if msg_role == "assistant" and msg.get("contexts"):
            try:
                with st.expander("📑 查看参考资料", expanded=False):
                    for ctx_idx, ctx in enumerate(msg["contexts"], 1):
                        st.markdown(f"**[资料{ctx_idx}]**")
                        content = ctx.get("content", "")
                        st.write(content[:300] + "..." if len(content) > 300 else content)
                        if ctx.get("metadata"):
                            st.caption(f"来源：{ctx['metadata'].get('source', '未知')}")
                        st.divider()
            except Exception:
                pass

# ========== 修复点2：生成前增加非空校验，兜底防止越界 ==========
if st.session_state.is_generating:
    # 兜底：消息列表为空则直接终止生成
    if not st.session_state.messages:
        st.session_state.is_generating = False
        st.session_state.temp_answer = ""
        st.rerun()

    with st.chat_message("assistant"):
        message_placeholder = st.empty()
        status_box = st.empty()
        full_answer = ""
        contexts = []
        last_user_msg = st.session_state.messages[-1]["content"]

        # 统一走 Agent 流式链路：工具进度 → 参考资料 → 答案逐 token 输出
        start_time = time.time()
        full_answer, contexts = stream_agent_answer(
            last_user_msg,
            st.session_state.current_kb,
            st.session_state.session_id,
            message_placeholder,
            status_box
        )
        status_box.empty()
        st.session_state.last_elapsed = round(time.time() - start_time, 1)

        message_placeholder.markdown(full_answer)
        st.session_state.temp_answer = full_answer

        # 渲染当前回答的参考资料
        if contexts:
            with st.expander("📑 查看参考资料", expanded=False):
                for ctx_idx, ctx in enumerate(contexts, 1):
                    st.markdown(f"**[资料{ctx_idx}]**")
                    content = ctx.get("content", "")
                    st.write(content[:300] + "..." if len(content) > 300 else content)
                    if ctx.get("metadata"):
                        st.caption(f"来源：{ctx['metadata'].get('source', '未知')}")
                    st.divider()

    # 生成完成，正式存入历史
    st.session_state.messages.append({
        "role": "assistant",
        "content": full_answer,
        "contexts": contexts
    })
    st.session_state.is_generating = False
    st.session_state.temp_answer = ""
    st.rerun()
