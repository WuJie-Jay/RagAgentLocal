"""
本地化 RAG 智能知识库后端 API 服务 V1.5.0
全量业务接口 + 原生流式输出 + 统一错误码 + 分级异常处理 + 完整会话管理
"""
import os
import sys
import json
import time
import re
import threading
from contextlib import asynccontextmanager
from typing import Optional, List, Dict

import requests
from fastapi import FastAPI, Request, HTTPException, UploadFile, File, Form
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.rag_service import RagService
from core.document_service import document_service
from core.agent_service import AgentService, run_react_agent
from api.error_codes import *
from config.settings import (
    ALLOWED_DOC_DIRS,
    ALLOWED_DOC_EXTENSIONS,
    CHROMA_PERSIST_DIR,
    MAX_UPLOAD_MB,
    OLLAMA_BASE_URL,
    UPLOAD_DIR,
    WARMUP_ON_STARTUP,
)
from utils.chroma_maintenance import (
    collect_segment_ids_for_delete,
    release_chroma_handles,
    remove_segment_dirs,
    sweep_orphan_segments,
)

# ===================== 连接类异常集合（按类型判错，文本匹配仅作兜底） =====================
# v1.4.1：错误码识别从「异常文本包含 connection」改为「捕获具体异常类型」
_CONNECT_EXCEPTIONS: tuple = ()
try:
    import httpx as _httpx
    _CONNECT_EXCEPTIONS += (
        _httpx.ConnectError,
        _httpx.ConnectTimeout,
        _httpx.ReadTimeout,
        _httpx.RemoteProtocolError,
    )
except ImportError:  # pragma: no cover - httpx 为 FastAPI 测试依赖，正常存在
    pass
_CONNECT_EXCEPTIONS += (
    requests.ConnectionError,
    requests.Timeout,
)

# ===================== 应用初始化 =====================
def _warmup_models():
    """
    后台预热：精排模型加载约 7-10 秒；向量模型首次调用会触发 Ollama 载入，建库前先跑一次
    两者都在后台线程完成，不阻塞服务启动，也不让首个用户请求承担这部分开销
    """
    start = time.time()
    try:
        from utils.rag_base import get_embeddings
        get_embeddings().embed_query("预热")
        print(f"[预热] 向量模型就绪，耗时 {time.time() - start:.1f}s")
    except Exception as e:  # 预热失败不影响服务启动，首个请求会重新尝试
        print(f"[预热] 向量模型加载失败（不影响启动）：{str(e)}")

    start = time.time()
    try:
        from utils.rag_base import get_reranker
        get_reranker()
        print(f"[预热] 精排模型就绪，耗时 {time.time() - start:.1f}s")
    except Exception as e:
        print(f"[预热] 精排模型加载失败（不影响启动）：{str(e)}")


@asynccontextmanager
async def lifespan(_app: FastAPI):
    if WARMUP_ON_STARTUP:
        threading.Thread(target=_warmup_models, daemon=True, name="model-warmup").start()
    yield


app = FastAPI(
    title="企业级智能知识库 Agent API",
    description="本地化部署 · 多路检索 · 二阶段精排 · Agent 工具调用 · 原生流式输出",
    version="1.5.0",
    lifespan=lifespan
)

# 跨域配置
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


# ===================== 请求日志中间件 =====================
@app.middleware("http")
async def log_request(request: Request, call_next):
    """全局请求日志：记录路径、耗时、状态码"""
    start_time = time.time()
    response = await call_next(request)
    process_time = round(time.time() - start_time, 3)
    print(f"[{response.status_code}] {request.method} {request.url.path} 耗时: {process_time}s")
    response.headers["X-Process-Time"] = str(process_time)
    return response


# ===================== 工具函数：集合名校验 =====================
def validate_collection_name(name: str) -> Optional[str]:
    """校验 Chroma 集合名合法性，返回错误信息，None 表示合法"""
    if len(name) < 3 or len(name) > 512:
        return "集合名长度必须在 3-512 个字符之间"
    pattern = r'^[a-zA-Z0-9][a-zA-Z0-9._-]{1,510}[a-zA-Z0-9]$'
    if not re.match(pattern, name):
        return "集合名仅允许字母、数字、. _ -，且首尾必须是字母或数字"
    return None


def validate_file_path(file_path: str) -> Optional[str]:
    """
    校验建库文件路径：必须落在白名单目录内、扩展名受支持
    返回错误信息，None 表示合法。
    说明：先 realpath 再比较，软链接指向白名单外同样会被拒绝。
    """
    if not file_path or not file_path.strip():
        return "文件路径不能为空"

    abs_path = os.path.realpath(os.path.abspath(os.path.expanduser(file_path.strip())))
    ext = os.path.splitext(abs_path)[1].lower()
    if ext not in ALLOWED_DOC_EXTENSIONS:
        return (
            f"不支持的文件类型「{ext or '无扩展名'}」，"
            f"仅支持 {' / '.join(ALLOWED_DOC_EXTENSIONS)}"
        )

    for allowed_dir in ALLOWED_DOC_DIRS:
        try:
            if os.path.commonpath([abs_path, os.path.realpath(allowed_dir)]) == os.path.realpath(allowed_dir):
                return None
        except ValueError:
            # Windows 下跨盘符时 commonpath 抛 ValueError，视为不在该白名单目录内
            continue

    return f"文件路径不在允许的目录内，可用目录：{'；'.join(ALLOWED_DOC_DIRS)}"


# ===================== 统一响应格式 =====================
from typing import Generic, TypeVar, Optional
T = TypeVar("T")

class ApiResponse(BaseModel, Generic[T]):
    code: int = SUCCESS
    message: str = SUCCESS_MSG
    data: Optional[T] = None

    @classmethod
    def success(cls, data: T = None, message: str = SUCCESS_MSG):
        return cls(code=SUCCESS, message=message, data=data)

    @classmethod
    def error(cls, code: int = SYSTEM_ERROR, message: str = SYSTEM_ERROR_MSG):
        return cls(code=code, message=message, data=None)


# ===================== 请求参数模型 =====================
class BuildKBRequest(BaseModel):
    file_path: str
    collection_name: Optional[str] = None

class SearchRequest(BaseModel):
    query: str
    collection_name: Optional[str] = None
    top_k: int = Field(default=5, ge=1, le=50)

class ChatRequest(BaseModel):
    question: str
    collection_name: Optional[str] = None
    mode: Optional[str] = "ensemble"
    enable_rerank: Optional[bool] = True
    top_k: Optional[int] = Field(default=3, ge=1, le=20)

class ChatSessionRequest(BaseModel):
    session_id: str
    question: str
    collection_name: Optional[str] = None
    mode: Optional[str] = "ensemble"
    enable_rerank: Optional[bool] = True
    enable_rewrite: bool = True
    top_k: Optional[int] = 3

class AgentChatRequest(BaseModel):
    session_id: str
    question: str
    collection_name: Optional[str] = None
    max_steps: int = Field(default=5, ge=1, le=10)

class CollectionRequest(BaseModel):
    collection_name: str


# ===================== 会话管理（内存版 + 生命周期） =====================
# 结构：session_id -> {history, create_time, update_time}
session_store: Dict[str, dict] = {}
agent_session_store: Dict[str, dict] = {}

def _get_session(store: dict, session_id: str) -> dict:
    """获取会话，不存在则新建"""
    if session_id not in store:
        now = time.time()
        store[session_id] = {
            "history": [],
            "create_time": now,
            "update_time": now
        }
    return store[session_id]

def get_session_history(session_id: str) -> List[dict]:
    return _get_session(session_store, session_id)["history"]

def append_session_history(session_id: str, user_msg: str, assistant_msg: str):
    sess = _get_session(session_store, session_id)
    sess["history"].append({"role": "user", "content": user_msg})
    sess["history"].append({"role": "assistant", "content": assistant_msg})
    sess["history"] = sess["history"][-6:]  # 保留最近3轮
    sess["update_time"] = time.time()


# ===================== 1. 系统接口 =====================
@app.get("/health", summary="服务健康检查")
def health_check():
    return ApiResponse.success(data={
        "status": "online",
        "version": "1.5.0"
    })


@app.get("/health/ready", summary="依赖就绪检查（Ollama / 向量库）")
def readiness_check():
    """
    真实探针：/health 只说明进程活着，本接口额外确认外部依赖可用。
    失败时 HTTP 返回 503，便于容器编排与监控直接判活；响应体仍带业务码。
    注意：这是全项目唯一不遵循「HTTP 恒 200」约定的接口，原因见 docs/API接口规范.md
    """
    checks = {}
    ollama_ok = True

    try:
        resp = requests.get(f"{OLLAMA_BASE_URL.rstrip('/')}/api/tags", timeout=3)
        if resp.status_code == 200:
            models = resp.json().get("models", [])
            checks["ollama"] = {"status": "up", "model_count": len(models)}
        else:
            ollama_ok = False
            checks["ollama"] = {"status": "down", "detail": f"HTTP {resp.status_code}"}
    except Exception as e:
        ollama_ok = False
        checks["ollama"] = {"status": "down", "detail": str(e)}

    vector_ok = True
    try:
        import chromadb
        client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        checks["vector_db"] = {"status": "up", "collection_count": len(client.list_collections())}
    except Exception as e:
        vector_ok = False
        checks["vector_db"] = {"status": "down", "detail": str(e)}

    if ollama_ok and vector_ok:
        return JSONResponse(status_code=200, content={
            "code": SUCCESS, "message": "ready", "data": checks
        })

    code = MODEL_CONNECT_ERROR if not ollama_ok else VECTOR_DB_ERROR
    message = MODEL_CONNECT_ERROR_MSG if not ollama_ok else VECTOR_DB_ERROR_MSG
    return JSONResponse(status_code=503, content={
        "code": code, "message": message, "data": checks
    })


# ===================== 2. 知识库管理接口 =====================
@app.get("/api/kb/list", summary="获取所有知识库列表")
def list_knowledge_bases():
    try:
        import chromadb
        from config.settings import CHROMA_PERSIST_DIR
        client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        collections = client.list_collections()
        data = [
            {"name": col.name, "count": col.count()}
            for col in collections
        ]
        return ApiResponse.success(data=data)
    except Exception as e:
        return ApiResponse.error(VECTOR_DB_ERROR, f"{VECTOR_DB_ERROR_MSG}：{str(e)}")


@app.post("/api/kb/build", summary="构建知识库")
def build_knowledge_base(req: BuildKBRequest):
    collection = req.collection_name or "default"
    err = validate_collection_name(collection)
    if err:
        return ApiResponse.error(PARAM_ERROR, f"{PARAM_ERROR_MSG}：{err}")

    if not os.path.exists(req.file_path):
        return ApiResponse.error(PARAM_ERROR, "文件不存在，请检查路径")

    # 路径白名单校验：只允许白名单目录内的受支持文件类型
    path_err = validate_file_path(req.file_path)
    if path_err:
        return ApiResponse.error(PARAM_ERROR, f"{PARAM_ERROR_MSG}：{path_err}")

    try:
        result = document_service.build_single_kb(
            req.file_path,
            collection_name=collection
        )
        return ApiResponse.success(data=result)
    except Exception as e:
        return ApiResponse.error(FILE_ERROR, f"{FILE_ERROR_MSG}：{str(e)}")


@app.post("/api/kb/upload", summary="上传文档并构建知识库")
async def upload_and_build(
    file: UploadFile = File(...),
    collection_name: Optional[str] = Form(None),
):
    """
    浏览器上传通道：文件先落盘到 UPLOAD_DIR，再复用单文件建库链路
    与 /api/kb/build 的区别只在「文件从哪来」，入库逻辑完全一致
    """
    collection = collection_name or "default"
    err = validate_collection_name(collection)
    if err:
        return ApiResponse.error(PARAM_ERROR, f"{PARAM_ERROR_MSG}：{err}")

    # 文件名只取 basename，防止用 ../ 之类的名字把文件写到白名单目录之外
    safe_name = os.path.basename((file.filename or "").replace("\\", "/"))
    ext = os.path.splitext(safe_name)[1].lower()
    if ext not in ALLOWED_DOC_EXTENSIONS:
        return ApiResponse.error(
            PARAM_ERROR,
            f"{PARAM_ERROR_MSG}：不支持的文件类型「{ext or '无扩展名'}」，仅支持 {' / '.join(ALLOWED_DOC_EXTENSIONS)}"
        )

    content = await file.read()
    if not content:
        return ApiResponse.error(PARAM_ERROR, "上传文件为空")
    if len(content) > MAX_UPLOAD_MB * 1024 * 1024:
        return ApiResponse.error(PARAM_ERROR, f"文件超过 {MAX_UPLOAD_MB}MB 上限")

    os.makedirs(UPLOAD_DIR, exist_ok=True)
    save_path = os.path.join(UPLOAD_DIR, safe_name)
    # 同名文件不覆盖，加序号区分，避免历史资料被悄悄替换
    if os.path.exists(save_path):
        stem, suffix = os.path.splitext(safe_name)
        save_path = os.path.join(UPLOAD_DIR, f"{stem}_{int(time.time())}{suffix}")

    try:
        with open(save_path, "wb") as f:
            f.write(content)
        result = document_service.build_single_kb(save_path, collection_name=collection)
        result["saved_path"] = save_path
        return ApiResponse.success(data=result)
    except Exception as e:
        return ApiResponse.error(FILE_ERROR, f"{FILE_ERROR_MSG}：{str(e)}")


@app.post("/api/kb/delete", summary="删除指定知识库")
def delete_knowledge_base(req: CollectionRequest):
    err = validate_collection_name(req.collection_name)
    if err:
        return ApiResponse.error(PARAM_ERROR, f"{PARAM_ERROR_MSG}：{err}")

    try:
        import chromadb
        import gc
        import time

        # 1. 连接数据库，删除前记录该集合的 segment id（删除后 sqlite 里就查不到了）
        client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        collections = [col.name for col in client.list_collections()]
        if req.collection_name not in collections:
            client = None
            gc.collect()
            return ApiResponse.error(RESOURCE_NOT_FOUND, f"知识库「{req.collection_name}」不存在")

        segment_ids = collect_segment_ids_for_delete(req.collection_name)

        # 2. 先失效进程内缓存：缓存里的向量库实例拿着文件句柄，不放手就删不掉目录
        from utils.rag_base import invalidate_collection_cache
        invalidate_collection_cache(req.collection_name)

        # 3. 删除集合元数据，并释放 chromadb 共享实例
        client.delete_collection(req.collection_name)
        del client
        release_chroma_handles()
        gc.collect()
        time.sleep(0.2)

        # 4. 按 segment id 清理 HNSW 磁盘目录，并顺带扫描历史孤儿目录
        cleaned = remove_segment_dirs(segment_ids)
        swept = sweep_orphan_segments()

        msg = f"知识库「{req.collection_name}」删除成功"
        if cleaned["removed"] or swept["removed"]:
            total = len(cleaned["removed"]) + len(swept["removed"])
            msg += f"，已清理磁盘目录 {total} 个"
        if cleaned["failed"] or swept["failed"]:
            msg += "，部分目录被占用未删除，可调用 /api/kb/cleanup 重试"

        return ApiResponse.success(message=msg)
    except Exception as e:
        return ApiResponse.error(VECTOR_DB_ERROR, f"{VECTOR_DB_ERROR_MSG}：{str(e)}")


@app.post("/api/kb/cleanup", summary="清理向量库孤儿目录")
def cleanup_vector_db():
    """
    维护接口：删除未被数据库引用的 segment 目录（历史删库残留、进程中断产生的半成品）
    只处理 UUID 命名目录，不触碰其余文件
    """
    try:
        result = sweep_orphan_segments()
        return ApiResponse.success(
            data=result,
            message=f"扫描到孤儿目录 {result['orphan_found']} 个，已清理 {len(result['removed'])} 个"
        )
    except Exception as e:
        return ApiResponse.error(VECTOR_DB_ERROR, f"{VECTOR_DB_ERROR_MSG}：{str(e)}")


@app.post("/api/kb/stats", summary="获取知识库统计信息")
def get_kb_stats(req: CollectionRequest):
    err = validate_collection_name(req.collection_name)
    if err:
        return ApiResponse.error(PARAM_ERROR, f"{PARAM_ERROR_MSG}：{err}")

    try:
        import chromadb
        from config.settings import CHROMA_PERSIST_DIR
        client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)

        # 先判断集合是否存在
        collections = [col.name for col in client.list_collections()]
        if req.collection_name not in collections:
            return ApiResponse.error(RESOURCE_NOT_FOUND, f"知识库「{req.collection_name}」不存在")

        collection = client.get_collection(req.collection_name)
        count = collection.count()
        dim = "未知"

        if count > 0:
            sample = collection.get(limit=1, include=["embeddings"])
            embeddings = sample.get("embeddings")
            # ========== 修复点：numpy 数组安全判断，不直接做布尔运算 ==========
            if embeddings is not None and len(embeddings) > 0:
                first_emb = embeddings[0]
                if first_emb is not None:
                    dim = len(first_emb)

        return ApiResponse.success(data={
            "collection_name": req.collection_name,
            "chunk_count": count,
            "embedding_dim": dim
        })
    except Exception as e:
        return ApiResponse.error(VECTOR_DB_ERROR, f"{VECTOR_DB_ERROR_MSG}：{str(e)}")


@app.post("/api/kb/search", summary="知识库相似度检索")
def knowledge_search(req: SearchRequest):
    collection = req.collection_name or "default"
    err = validate_collection_name(collection)
    if err:
        return ApiResponse.error(PARAM_ERROR, f"{PARAM_ERROR_MSG}：{err}")

    try:
        from utils.rag_base import similarity_search
        docs = similarity_search(req.query, collection, top_k=req.top_k)
        data = [
            {"content": doc.page_content, "metadata": doc.metadata}
            for doc in docs
        ]
        return ApiResponse.success(data=data)
    except Exception as e:
        return ApiResponse.error(VECTOR_DB_ERROR, f"{VECTOR_DB_ERROR_MSG}：{str(e)}")


# ===================== 3. 问答服务接口 =====================
@app.post("/api/chat/qa", summary="单轮RAG问答（非流式）")
def rag_single_chat(req: ChatRequest):
    collection = req.collection_name or "default"
    try:
        # 调用带上下文返回的方法
        result = RagService.chat(
            query=req.question,
            collection_name=collection,
            top_k=req.top_k,
            mode=req.mode,
            enable_rerank=req.enable_rerank,
            return_context=True
        )
        return ApiResponse.success(data={
            "answer": result["answer"],
            "contexts": result["contexts"]
        })
    except Exception as e:
        return ApiResponse.error(SYSTEM_ERROR, f"问答失败：{str(e)}")


@app.post("/api/chat/stream", summary="流式RAG问答（原生Token级 SSE）")
def rag_stream_chat(req: ChatRequest):
    """
    原生流式输出，逐 Token 推送；首个事件推送检索到的参考资料，便于前端先渲染溯源
    帧格式：data: {"contexts": [...]} → data: {"content": "..."} × N → data: {"done": true}
    """
    collection = req.collection_name or "default"

    def generate():
        try:
            # 调用带事件语义的流式生成：contexts 事件 + delta 事件
            for event in RagService.stream_chat_events(
                query=req.question,
                collection_name=collection,
                top_k=req.top_k,
                mode=req.mode,
                enable_rerank=req.enable_rerank
            ):
                if event["type"] == "contexts":
                    yield f"data: {json.dumps({'contexts': event['data']}, ensure_ascii=False)}\n\n"
                elif event["type"] == "delta" and event["data"]:
                    yield f"data: {json.dumps({'content': event['data']}, ensure_ascii=False)}\n\n"
            # 结束标记
            yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


# ===================== 4. 会话管理接口 =====================
@app.get("/api/session/list", summary="获取所有会话列表")
def list_sessions():
    data = [
        {
            "session_id": sid,
            "round": len(info["history"]) // 2,
            "create_time": info["create_time"],
            "update_time": info["update_time"]
        }
        for sid, info in session_store.items()
    ]
    return ApiResponse.success(data=data)


@app.post("/api/session/create", summary="创建新会话")
def create_session(session_id: str):
    if not session_id:
        return ApiResponse.error(PARAM_ERROR, "session_id 不能为空")
    _get_session(session_store, session_id)
    return ApiResponse.success(data={"session_id": session_id}, message="会话创建成功")


@app.post("/api/session/chat", summary="会话内多轮问答（带查询改写）")
def rag_session_chat(req: ChatSessionRequest):
    collection = req.collection_name or "default"
    try:
        history = get_session_history(req.session_id)

        answer = RagService.chat(
            query=req.question,
            collection_name=collection,
            top_k=req.top_k,
            mode=req.mode,
            enable_rerank=req.enable_rerank,
            enable_rewrite=req.enable_rewrite,
            history=history
        )

        append_session_history(req.session_id, req.question, answer)

        return ApiResponse.success(data={
            "answer": answer,
            "session_id": req.session_id,
            "round": len(history) // 2 + 1
        })
    except Exception as e:
        return ApiResponse.error(SYSTEM_ERROR, f"对话失败：{str(e)}")


@app.get("/api/session/history", summary="获取会话历史")
def get_session_history_api(session_id: str):
    if session_id not in session_store:
        return ApiResponse.error(RESOURCE_NOT_FOUND, "会话不存在")
    return ApiResponse.success(data={
        "session_id": session_id,
        "history": session_store[session_id]["history"]
    })


@app.post("/api/session/clear", summary="清空会话历史（保留会话ID）")
def clear_session(session_id: str):
    if session_id not in session_store:
        return ApiResponse.error(RESOURCE_NOT_FOUND, "会话不存在")
    session_store[session_id]["history"] = []
    session_store[session_id]["update_time"] = time.time()
    return ApiResponse.success(message="会话历史已清空")


@app.delete("/api/session/delete", summary="删除指定会话")
def delete_session(session_id: str):
    if session_id in session_store:
        del session_store[session_id]
    return ApiResponse.success(message="会话已删除")


# ===================== 5. Agent 服务接口 =====================
@app.post("/api/agent/chat", summary="Agent智能对话（支持工具调用）")
def agent_chat(req: AgentChatRequest):
    collection = req.collection_name or "default"
    try:
        history = _get_session(agent_session_store, req.session_id)["history"]

        answer = run_react_agent(
            user_input=req.question,
            max_steps=req.max_steps,
            chat_history=history,
            collection_name=collection
        )

        # 保存会话历史
        sess = _get_session(agent_session_store, req.session_id)
        sess["history"].append({"role": "user", "content": req.question})
        sess["history"].append({"role": "assistant", "content": answer})
        sess["history"] = sess["history"][-6:]
        sess["update_time"] = time.time()

        return ApiResponse.success(data={
            "answer": answer,
            "session_id": req.session_id,
            "round": len(sess["history"]) // 2
        })
    except Exception as e:
        return ApiResponse.error(SYSTEM_ERROR, f"Agent执行失败：{str(e)}")


@app.post("/api/agent/chat/stream", summary="Agent 流式对话（SSE，工具调用后逐 token 输出）")
def agent_chat_stream(req: AgentChatRequest):
    """
    帧格式：
      data: {"status": "正在检索知识库"}        工具执行进度（可能出现多次）
      data: {"contexts": [...]}                 知识库检索片段，供前端溯源
      data: {"content": "..."} × N              最终答案增量 token
      data: {"done": true, "round": 1}          结束
    说明：决策阶段用非流式调用（要解析 Action），只有最终作答走流式。
    """
    collection = req.collection_name or "default"

    def generate():
        answer_parts: List[str] = []
        contexts: List[dict] = []
        try:
            history = _get_session(agent_session_store, req.session_id)["history"]

            agent = AgentService(collection_name=collection, chat_history=history)
            agent.max_steps = req.max_steps

            for event in agent.chat_stream_events(req.question):
                event_type = event["type"]
                if event_type == "status":
                    yield f"data: {json.dumps({'status': event['data']}, ensure_ascii=False)}\n\n"
                elif event_type == "contexts":
                    contexts = event["data"]
                    yield f"data: {json.dumps({'contexts': contexts}, ensure_ascii=False)}\n\n"
                elif event_type == "delta" and event["data"]:
                    answer_parts.append(event["data"])
                    yield f"data: {json.dumps({'content': event['data']}, ensure_ascii=False)}\n\n"

            final_answer = "".join(answer_parts).strip()
            if not final_answer:
                final_answer = "抱歉，本次没有生成有效答案，请换一种提问方式"
                yield f"data: {json.dumps({'content': final_answer}, ensure_ascii=False)}\n\n"

            # 流式正常结束后才写入会话历史，中途断开不污染上下文
            sess = _get_session(agent_session_store, req.session_id)
            sess["history"].append({"role": "user", "content": req.question})
            sess["history"].append({"role": "assistant", "content": final_answer})
            sess["history"] = sess["history"][-6:]
            sess["update_time"] = time.time()

            yield f"data: {json.dumps({'done': True, 'round': len(sess['history']) // 2}, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(
        generate(),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}
    )


# ===================== 全局异常处理器 =====================
def classify_exception(exc: Exception) -> tuple:
    """
    异常分类：先按具体异常类型判定，类型无法识别时再用文本特征兜底
    返回 (code, message)
    """
    if isinstance(exc, _CONNECT_EXCEPTIONS):
        return MODEL_CONNECT_ERROR, MODEL_CONNECT_ERROR_MSG

    # 兜底：第三方 SDK 常把底层连接错误包装成普通 Exception，只能看文本特征
    err_str = str(exc).lower()
    if "connection" in err_str or "refused" in err_str or "ollama" in err_str:
        return MODEL_CONNECT_ERROR, MODEL_CONNECT_ERROR_MSG

    return SYSTEM_ERROR, f"{SYSTEM_ERROR_MSG}：{str(exc)}"


@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    code, msg = classify_exception(exc)

    print(f"[系统异常] {request.method} {request.url.path}：{str(exc)}")
    return JSONResponse(
        status_code=200,
        content={
            "code": code,
            "message": msg,
            "data": None
        }
    )


# ===================== 本地启动入口 =====================
if __name__ == "__main__":
    import uvicorn
    uvicorn.run(
        "api.app:app",
        host="0.0.0.0",
        port=8001,
        reload=True
    )
