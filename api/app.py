"""
本地化 RAG 智能知识库后端 API 服务 V1.2.0
全量业务接口 + 原生流式输出 + 统一错误码 + 分级异常处理 + 完整会话管理
"""
import os
import sys
import json
import time
import re
from typing import Optional, List, Dict

from fastapi import FastAPI, Request, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import StreamingResponse, JSONResponse
from pydantic import BaseModel, Field

sys.path.append(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.rag_service import RagService
from core.document_service import document_service
from core.agent_service import run_react_agent
from api.error_codes import *

# ===================== 应用初始化 =====================
app = FastAPI(
    title="企业级智能知识库 Agent API",
    description="本地化部署 · 多路检索 · 二阶段精排 · Agent 工具调用 · 原生流式输出",
    version="1.2.0"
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
        "version": "1.2.0"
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

    try:
        result = document_service.build_single_kb(
            req.file_path,
            collection_name=collection
        )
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
        import shutil
        import gc
        import stat
        import time
        from config.settings import CHROMA_PERSIST_DIR

        # 1. 连接数据库，提前记录待删除的集合ID
        client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        collections = [col.name for col in client.list_collections()]
        if req.collection_name not in collections:
            client = None
            gc.collect()
            return ApiResponse.error(RESOURCE_NOT_FOUND, f"知识库「{req.collection_name}」不存在")

        collection = client.get_collection(req.collection_name)
        collection_id = str(collection.id)
        target_dir = os.path.join(CHROMA_PERSIST_DIR, collection_id)

        # 2. 删除集合元数据
        client.delete_collection(req.collection_name)

        # 3. 彻底释放数据库连接，解除Windows文件占用
        del collection
        del client
        gc.collect()
        time.sleep(0.1)  # 短暂等待句柄释放

        # 4. 强制删除物理目录，最多重试3次，适配Windows占用延迟
        dir_deleted = False
        if os.path.exists(target_dir):
            def _rm_readonly(func, path, _):
                os.chmod(path, stat.S_IWRITE)
                func(path)

            for retry in range(3):
                try:
                    shutil.rmtree(target_dir, onerror=_rm_readonly)
                    if not os.path.exists(target_dir):
                        dir_deleted = True
                        break
                except Exception:
                    time.sleep(0.2)
                    continue

        msg = f"知识库「{req.collection_name}」删除成功"
        if dir_deleted:
            msg += "，磁盘文件已清理"
        else:
            msg += "，元数据已移除，残留文件重启服务后可手动清理"

        return ApiResponse.success(message=msg)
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
    原生流式输出，逐 Token 推送
    前端使用 EventSource 对接，格式：data: {"content": "xxx"}\n\n
    """
    collection = req.collection_name or "default"

    def generate():
        try:
            # 调用原生流式生成
            for chunk in RagService.stream_chat(
                query=req.question,
                collection_name=collection,
                top_k=req.top_k,
                mode=req.mode,
                enable_rerank=req.enable_rerank
            ):
                if chunk:
                    yield f"data: {json.dumps({'content': chunk}, ensure_ascii=False)}\n\n"
            # 结束标记
            yield f"data: {json.dumps({'done': True}, ensure_ascii=False)}\n\n"
        except Exception as e:
            yield f"data: {json.dumps({'error': str(e)}, ensure_ascii=False)}\n\n"

    return StreamingResponse(generate(), media_type="text/event-stream")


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


# ===================== 全局异常处理器 =====================
@app.exception_handler(Exception)
async def global_exception_handler(request: Request, exc: Exception):
    # 连接类异常识别
    err_str = str(exc).lower()
    if "connection" in err_str or "refused" in err_str or "ollama" in err_str:
        code = MODEL_CONNECT_ERROR
        msg = MODEL_CONNECT_ERROR_MSG
    else:
        code = SYSTEM_ERROR
        msg = f"{SYSTEM_ERROR_MSG}：{str(exc)}"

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
