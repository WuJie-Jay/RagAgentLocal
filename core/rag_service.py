"""
RAG 业务服务层
组合底层工具能力，封装完整问答流程，是上层接口、Agent 的统一调用入口
"""
from langchain_core.prompts import ChatPromptTemplate
from langchain_core.output_parsers import StrOutputParser

from utils.rag_base import (
    similarity_search,
    ensemble_retrieve,
    rerank_documents,
    rewrite_query,
    get_llm
)
from config.settings import (
    RAG_DEFAULT_COLLECTION,
    RAG_DEFAULT_TOP_K,
    RAG_RECALL_TOP_K,
    RAG_RERANK_TOP_N,
    RAG_DEFAULT_MODE,
    RAG_ENABLE_RERANK,
    RAG_ENABLE_REWRITE
)
from config.prompts import RAG_CHAT_PROMPT


class RagService:
    @staticmethod
    def chat(
        query: str,
        collection_name: str = None,
        top_k: int = None,
        mode: str = None,
        enable_rerank: bool = None,
        enable_rewrite: bool = None,
        history: list = None,
        return_context: bool = False
    ):
        """
        RAG 问答统一入口
        :param query: 用户问题
        :param collection_name: 知识库集合名
        :param top_k: 最终返回片段数
        :param mode: 检索模式 vector / ensemble
        :param enable_rerank: 是否开启二阶段精排
        :param enable_rewrite: 是否开启查询改写
        :param history: 对话历史，用于查询改写
        :param return_context: 是否返回参考片段等上下文
        :return: 默认返回答案字符串；return_context=True 返回字典
        """
        # 参数优先级：传参 > 全局配置 > 默认值
        collection_name = collection_name or RAG_DEFAULT_COLLECTION
        mode = mode or RAG_DEFAULT_MODE
        enable_rerank = enable_rerank if enable_rerank is not None else RAG_ENABLE_RERANK
        enable_rewrite = enable_rewrite if enable_rewrite is not None else RAG_ENABLE_REWRITE
        top_k = top_k or RAG_DEFAULT_TOP_K

        # 1. 查询改写（仅作用于检索环节）
        search_query = query
        if enable_rewrite and history:
            search_query = rewrite_query(query, history)

        # 2. 第一阶段：粗排检索
        recall_k = RAG_RECALL_TOP_K if enable_rerank else top_k
        if mode == "ensemble":
            docs = ensemble_retrieve(search_query, collection_name, top_k=recall_k)
        else:
            docs = similarity_search(search_query, collection_name, top_k=recall_k)

        # 3. 第二阶段：精排
        if enable_rerank:
            docs = rerank_documents(search_query, docs, top_n=RAG_RERANK_TOP_N)
            docs = docs[:top_k]

        # 4. 拼接上下文
        context_segments = []
        for idx, doc in enumerate(docs, 1):
            context_segments.append(f"[资料{idx}]\n{doc.page_content}")
        context = "\n\n".join(context_segments)

        # 5. 大模型生成答案
        prompt = ChatPromptTemplate.from_template(RAG_CHAT_PROMPT)
        chain = prompt | get_llm() | StrOutputParser()
        answer = chain.invoke({"context": context, "question": query})

        # 6. 返回结果
        if return_context:
            return {
                "answer": answer,
                "query": query,
                "search_query": search_query,
                "contexts": [
                    {"content": doc.page_content, "metadata": doc.metadata}
                    for doc in docs
                ]
            }
        return answer

    @staticmethod
    def debug_retrieve(
        query: str,
        collection_name: str = None,
        top_k: int = 20,
        enable_rerank: bool = True
    ) -> dict:
        """
        检索调试接口：返回粗排、精排全量中间结果，用于效果调优
        """
        collection_name = collection_name or RAG_DEFAULT_COLLECTION

        # 向量检索结果
        vector_docs = similarity_search(query, collection_name, top_k=top_k)
        # 混合检索结果
        ensemble_docs = ensemble_retrieve(query, collection_name, top_k=top_k)
        # 精排结果
        reranked_docs = rerank_documents(query, ensemble_docs, top_n=top_k) if enable_rerank else []

        def _format_docs(docs):
            return [
                {"content": doc.page_content[:120] + "...", "metadata": doc.metadata}
                for doc in docs
            ]

        return {
            "query": query,
            "vector_top10": _format_docs(vector_docs[:10]),
            "ensemble_top10": _format_docs(ensemble_docs[:10]),
            "reranked_top10": _format_docs(reranked_docs[:10])
        }

    @staticmethod
    def stream_chat(
        query: str,
        collection_name: str = None,
        top_k: int = None,
        mode: str = None,
        enable_rerank: bool = None,
        enable_rewrite: bool = None,
        history: list = None
    ):
        """
        原生 Token 级流式问答
        逐 Token 生成并返回，用于 SSE 流式输出
        :yield: 每次返回一个字符串片段
        """
        # 参数优先级：传参 > 全局配置 > 默认值
        collection_name = collection_name or RAG_DEFAULT_COLLECTION
        mode = mode or RAG_DEFAULT_MODE
        enable_rerank = enable_rerank if enable_rerank is not None else RAG_ENABLE_RERANK
        enable_rewrite = enable_rewrite if enable_rewrite is not None else RAG_ENABLE_REWRITE
        top_k = top_k or RAG_DEFAULT_TOP_K

        # 1. 查询改写
        search_query = query
        if enable_rewrite and history:
            search_query = rewrite_query(query, history)

        # 2. 第一阶段：粗排检索
        recall_k = RAG_RECALL_TOP_K if enable_rerank else top_k
        if mode == "ensemble":
            docs = ensemble_retrieve(search_query, collection_name, top_k=recall_k)
        else:
            docs = similarity_search(search_query, collection_name, top_k=recall_k)

        # 3. 第二阶段：精排
        if enable_rerank:
            docs = rerank_documents(search_query, docs, top_n=RAG_RERANK_TOP_N)
            docs = docs[:top_k]

        # 4. 拼接上下文
        context_segments = []
        for idx, doc in enumerate(docs, 1):
            context_segments.append(f"[资料{idx}]\n{doc.page_content}")
        context = "\n\n".join(context_segments)

        # 5. 大模型原生流式生成
        prompt = ChatPromptTemplate.from_template(RAG_CHAT_PROMPT)
        chain = prompt | get_llm() | StrOutputParser()

        # 逐 Token 产出
        for chunk in chain.stream({"context": context, "question": query}):
            yield chunk
