"""
RAG 底层工具能力层
仅提供原子能力，不包含业务流程；业务编排统一在 core.rag_service

v1.2.0 性能优化：实例按集合复用 + 检索结果缓存，功能与接口签名保持不变
"""
import os
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

import time
import chromadb
from langchain_ollama import OllamaEmbeddings
from langchain_ollama import OllamaLLM
from langchain_chroma import Chroma
from langchain_core.documents import Document
from langchain_community.retrievers import BM25Retriever
from FlagEmbedding import FlagReranker

from config.settings import (
    CHROMA_PERSIST_DIR,
    OLLAMA_BASE_URL,
    EMBEDDING_MODEL,
    LLM_MODEL,
    LLM_TEMPERATURE,
    LLM_MAX_TOKENS,
    LLM_NUM_CTX,
    LLM_NUM_THREAD,
    RAG_HYBRID_WEIGHTS,
    RERANK_MAX_LENGTH,
    ENABLE_RETRIEVE_CACHE,
    RETRIEVE_CACHE_EXPIRE
)
from utils.document_loader import load_document
from utils.text_splitter import split_documents
from config.prompts import QUERY_REWRITE_PROMPT

# ========== 全局实例懒加载（单例复用，避免每次重复建连/加载模型） ==========
_embeddings = None
_llm = None
_reranker = None
_chroma_client = None

# LangChain Chroma 向量库按集合缓存：collection_name -> Chroma 实例
_vector_db_cache: dict = {}
# BM25 检索器按集合缓存：collection_name -> BM25Retriever
_bm25_cache: dict = {}
# 检索结果缓存：cache_key -> (docs, timestamp)
_retrieve_cache: dict = {}


# ========== 模型 / 客户端单例 ==========
def get_embeddings():
    global _embeddings
    if _embeddings is None:
        _embeddings = OllamaEmbeddings(model=EMBEDDING_MODEL, base_url=OLLAMA_BASE_URL)
    return _embeddings


def get_llm():
    global _llm
    if _llm is None:
        _llm = OllamaLLM(
            model=LLM_MODEL,
            base_url=OLLAMA_BASE_URL,
            temperature=LLM_TEMPERATURE,
            num_predict=LLM_MAX_TOKENS,
            num_ctx=LLM_NUM_CTX,
            num_thread=LLM_NUM_THREAD
        )
    return _llm


def get_reranker():
    global _reranker
    if _reranker is None:
        import torch
        # fp16 只在有 CUDA 时才有收益：CPU 上 fp16 需要来回转换，实测与 fp32 同速
        use_fp16 = torch.cuda.is_available()
        _reranker = FlagReranker(
            "BAAI/bge-reranker-base",
            use_fp16=use_fp16,
            max_length=RERANK_MAX_LENGTH
        )
    return _reranker


def get_chroma_client():
    """原生 Chroma 客户端全局单例，供检索/统计/列表工具复用，避免重复打开数据库文件"""
    global _chroma_client
    if _chroma_client is None:
        _chroma_client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
    return _chroma_client


# ========== 检索结果缓存工具 ==========
def _make_cache_key(prefix: str, query: str, collection: str, top_k: int) -> str:
    return f"{prefix}:{collection}:{top_k}:{query}"


def _read_cache(key: str):
    if not ENABLE_RETRIEVE_CACHE or key not in _retrieve_cache:
        return None
    docs, timestamp = _retrieve_cache[key]
    if time.time() - timestamp > RETRIEVE_CACHE_EXPIRE:
        del _retrieve_cache[key]
        return None
    return docs


def _write_cache(key: str, docs):
    if ENABLE_RETRIEVE_CACHE:
        _retrieve_cache[key] = (docs, time.time())


def _clear_cache_by_collection(collection_name: str):
    """入库/删除后清空对应集合的检索缓存，避免读到过期结果"""
    if not ENABLE_RETRIEVE_CACHE:
        return
    expired = [k for k in _retrieve_cache if f":{collection_name}:" in k]
    for k in expired:
        del _retrieve_cache[k]


def invalidate_collection_cache(collection_name: str):
    """建库/删库后统一失效三类缓存：向量库实例、BM25 检索器、检索结果"""
    _vector_db_cache.pop(collection_name, None)
    _bm25_cache.pop(collection_name, None)
    _clear_cache_by_collection(collection_name)


# ========== 向量库基础能力 ==========
def build_vector_db(file_path: str, collection_name: str = "default", chunks: list = None):
    """
    构建向量库：文档解析→分块→向量化入库（兼容历史调用）
    :param chunks: 可选，外部已分块好的 Document 列表；传入后跳过二次解析，避免重复 IO
    """
    if chunks is None:
        docs = load_document(file_path)
        chunks = split_documents(docs)

    print(f"\n正在向量化并存入向量库，共 {len(chunks)} 个文本块...")
    vector_db = Chroma.from_documents(
        documents=chunks,
        embedding=get_embeddings(),
        collection_name=collection_name,
        persist_directory=CHROMA_PERSIST_DIR
    )

    # 构建完成后失效该集合的缓存，保证下次读取到最新数据
    invalidate_collection_cache(collection_name)

    print(f"向量库构建完成，已持久化到 {CHROMA_PERSIST_DIR}")
    return vector_db


def get_vector_db(collection_name: str = "default") -> Chroma:
    """获取向量库实例（按集合缓存复用，避免每次新建连接重复加载元数据）"""
    if collection_name not in _vector_db_cache:
        _vector_db_cache[collection_name] = Chroma(
            persist_directory=CHROMA_PERSIST_DIR,
            embedding_function=get_embeddings(),
            collection_name=collection_name
        )
    return _vector_db_cache[collection_name]


def similarity_search(query: str, collection_name: str = "default", top_k: int = 3):
    """纯向量相似度检索（原子能力）"""
    cache_key = _make_cache_key("vector", query, collection_name, top_k)
    cached = _read_cache(cache_key)
    if cached is not None:
        return cached

    db = get_vector_db(collection_name)
    docs = db.similarity_search(query, k=top_k)
    _write_cache(cache_key, docs)
    return docs


# ========== 混合检索能力 ==========
def _doc_identity(doc) -> str:
    """
    融合用的文档标识：来源 + 内容
    v1.4.1 修正：早期只用 page_content 作键，不同文档里出现相同段落时会被合并，
    导致溯源只剩其中一个来源；带上 source 后可分别保留。
    """
    source = ""
    if getattr(doc, "metadata", None):
        source = str(doc.metadata.get("source", ""))
    return f"{source}\x00{doc.page_content}"


def rrf_fuse(rank_lists, weights=None, k=60):
    """RRF 倒数秩融合算法（按「来源 + 内容」去重，保留各自的来源信息）"""
    if weights is None:
        weights = [1.0] * len(rank_lists)

    scores = {}
    doc_map = {}

    for list_idx, rank_list in enumerate(rank_lists):
        weight = weights[list_idx]
        for rank, doc in enumerate(rank_list, 1):
            doc_id = _doc_identity(doc)
            doc_map[doc_id] = doc
            scores[doc_id] = scores.get(doc_id, 0) + weight * (1 / (k + rank))

    sorted_docs = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [doc_map[doc_id] for doc_id, _ in sorted_docs]


def _init_bm25_retriever(collection_name: str):
    """初始化 BM25 检索器，增加空集合容错；按集合缓存复用"""
    if collection_name in _bm25_cache:
        return _bm25_cache[collection_name]

    db = get_vector_db(collection_name)
    all_data = db.get()
    docs = [
        Document(page_content=content, metadata=meta)
        for content, meta in zip(all_data["documents"], all_data["metadatas"])
    ]

    if not docs:
        raise ValueError(f"知识库「{collection_name}」为空，请先构建知识库再查询")

    retriever = BM25Retriever.from_documents(docs)
    _bm25_cache[collection_name] = retriever
    return retriever


def ensemble_retrieve(query: str, collection_name: str = "default", top_k: int = 10):
    """多路混合检索：向量 + BM25 + RRF 融合，失败自动降级为纯向量"""
    cache_key = _make_cache_key("ensemble", query, collection_name, top_k)
    cached = _read_cache(cache_key)
    if cached is not None:
        return cached

    vector_docs = similarity_search(query, collection_name, top_k=top_k)

    try:
        bm25_retriever = _init_bm25_retriever(collection_name)
        bm25_retriever.k = top_k
        bm25_docs = bm25_retriever.invoke(query)
        fused_docs = rrf_fuse([vector_docs, bm25_docs], weights=RAG_HYBRID_WEIGHTS)
        result = fused_docs[:top_k]
    except Exception:
        # BM25 初始化失败直接降级为纯向量检索
        result = vector_docs[:top_k]

    _write_cache(cache_key, result)
    return result


# ========== 二阶段精排能力 ==========
def rerank_documents(query: str, docs: list[Document], top_n: int = 3):
    """BGE 重排序精排（原子能力）"""
    if not docs:
        return []

    reranker = get_reranker()
    pairs = [[query, doc.page_content] for doc in docs]
    scores = reranker.compute_score(pairs)

    scored_docs = list(zip(docs, scores))
    scored_docs.sort(key=lambda x: x[1], reverse=True)
    return [doc for doc, score in scored_docs[:top_n]]


# ========== 查询改写能力 ==========
def rewrite_query(query: str, history: list = None) -> str:
    """查询改写：结合历史补全指代（原子能力）"""
    if not history or len(history) == 0:
        return query

    recent_history = history[-6:]
    history_text = "\n".join([f"{item['role']}: {item['content']}" for item in recent_history])
    prompt = QUERY_REWRITE_PROMPT.format(history=history_text, query=query)

    llm = get_llm()
    result = llm.invoke(prompt)
    return result.strip()


# ========== 集合管理工具 ==========
def get_collection_stats(collection_name: str = "default"):
    """查看集合统计信息"""
    db = get_vector_db(collection_name)
    collection = db._collection
    doc_count = collection.count()

    print(f"\n=== 向量库状态检查 ===")
    print(f"集合名：{collection_name}")
    print(f"持久化路径：{CHROMA_PERSIST_DIR}")
    print(f"集合内文档块数量：{doc_count}")

    if doc_count == 0:
        print("⚠️ 当前集合为空，无向量数据")
        return

    sample = collection.get(limit=1, include=["embeddings", "documents", "metadatas"])
    embeddings_data = sample.get("embeddings")
    if embeddings_data is not None and len(embeddings_data) > 0:
        print(f"向量维度：{len(embeddings_data[0])}")

    docs = sample.get("documents", [])
    if docs:
        preview = docs[0][:80].replace("\n", " ")
        print(f"样本内容预览：{preview}...")


# ========== 兼容历史调用：单函数完整问答 ==========
# 保留原函数，内部委托给新服务层，历史代码零修改即可运行
def rag_answer(
    query: str,
    collection_name: str = "default",
    top_k: int = 3,
    mode: str = "vector",
    enable_rerank: bool = False,
    enable_rewrite: bool = False,
    history: list = None
) -> str:
    """兼容历史调用的快捷函数，内部委托给 RagService"""
    from core.rag_service import RagService
    return RagService.chat(
        query=query,
        collection_name=collection_name,
        top_k=top_k,
        mode=mode,
        enable_rerank=enable_rerank,
        enable_rewrite=enable_rewrite,
        history=history
    )
