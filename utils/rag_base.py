"""
RAG 底层工具能力层
仅提供原子能力，不包含业务流程；业务编排统一在 core.rag_service
"""
import os
os.environ["HF_ENDPOINT"] = "https://hf-mirror.com"
os.environ["HF_HUB_DISABLE_TELEMETRY"] = "1"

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
    RAG_HYBRID_WEIGHTS
)
from utils.document_loader import load_document
from utils.text_splitter import split_documents
from config.prompts import QUERY_REWRITE_PROMPT

# ========== 全局实例懒加载 ==========
_embeddings = None
_llm = None
_reranker = None
_bm25_retriever = None


def get_embeddings():
    global _embeddings
    if _embeddings is None:
        _embeddings = OllamaEmbeddings(model=EMBEDDING_MODEL, base_url=OLLAMA_BASE_URL)
    return _embeddings


def get_llm():
    global _llm
    if _llm is None:
        _llm = OllamaLLM(model=LLM_MODEL, base_url=OLLAMA_BASE_URL, temperature=LLM_TEMPERATURE)
    return _llm


def get_reranker():
    global _reranker
    if _reranker is None:
        _reranker = FlagReranker("BAAI/bge-reranker-base", use_fp16=True)
    return _reranker


# ========== 向量库基础能力 ==========
def build_vector_db(file_path: str, collection_name: str = "default"):
    """构建向量库：文档解析→分块→向量化入库（兼容历史调用）"""
    docs = load_document(file_path)
    chunks = split_documents(docs)

    print(f"\n正在向量化并存入向量库，共 {len(chunks)} 个文本块...")
    vector_db = Chroma.from_documents(
        documents=chunks,
        embedding=get_embeddings(),
        collection_name=collection_name,
        persist_directory=CHROMA_PERSIST_DIR
    )
    print(f"向量库构建完成，已持久化到 {CHROMA_PERSIST_DIR}")
    return vector_db


def get_vector_db(collection_name: str = "default") -> Chroma:
    """获取向量库实例"""
    return Chroma(
        persist_directory=CHROMA_PERSIST_DIR,
        embedding_function=get_embeddings(),
        collection_name=collection_name
    )


def similarity_search(query: str, collection_name: str = "default", top_k: int = 3):
    """纯向量相似度检索（原子能力）"""
    db = get_vector_db(collection_name)
    return db.similarity_search(query, k=top_k)


# ========== 混合检索能力 ==========
def rrf_fuse(rank_lists, weights=None, k=60):
    """RRF 倒数秩融合算法"""
    if weights is None:
        weights = [1.0] * len(rank_lists)

    scores = {}
    doc_map = {}

    for list_idx, rank_list in enumerate(rank_lists):
        weight = weights[list_idx]
        for rank, doc in enumerate(rank_list, 1):
            doc_id = doc.page_content
            doc_map[doc_id] = doc
            scores[doc_id] = scores.get(doc_id, 0) + weight * (1 / (k + rank))

    sorted_docs = sorted(scores.items(), key=lambda x: x[1], reverse=True)
    return [doc_map[doc_id] for doc_id, _ in sorted_docs]


def _init_bm25_retriever(collection_name: str):
    """初始化 BM25 检索器，增加空集合容错"""
    global _bm25_retriever
    db = get_vector_db(collection_name)
    all_data = db.get()
    docs = [
        Document(page_content=content, metadata=meta)
        for content, meta in zip(all_data["documents"], all_data["metadatas"])
    ]

    if not docs:
        raise ValueError(f"知识库「{collection_name}」为空，请先构建知识库再查询")

    _bm25_retriever = BM25Retriever.from_documents(docs)
    return _bm25_retriever


def ensemble_retrieve(query: str, collection_name: str = "default", top_k: int = 10):
    """多路混合检索：向量 + BM25 + RRF 融合，失败自动降级为纯向量"""
    global _bm25_retriever
    vector_docs = similarity_search(query, collection_name, top_k=top_k)

    try:
        if _bm25_retriever is None:
            _bm25_retriever = _init_bm25_retriever(collection_name)
        _bm25_retriever.k = top_k
        bm25_docs = _bm25_retriever.invoke(query)
        fused_docs = rrf_fuse([vector_docs, bm25_docs], weights=RAG_HYBRID_WEIGHTS)
        return fused_docs[:top_k]
    except Exception:
        # BM25 初始化失败直接降级为纯向量检索
        return vector_docs[:top_k]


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
