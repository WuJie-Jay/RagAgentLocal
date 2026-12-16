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
    def _prepare_context(
        query: str,
        collection_name: str = None,
        top_k: int = None,
        mode: str = None,
        enable_rerank: bool = None,
        enable_rewrite: bool = None,
        history: list = None
    ):
        """
        检索 → 精排 → 拼接上下文，同步与流式两条链路共用
        :return: (context_text, contexts_for_return)
        """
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
        contexts_for_return = []
        for idx, doc in enumerate(docs, 1):
            context_segments.append(f"[资料{idx}]\n{doc.page_content}")
            contexts_for_return.append({
                "content": doc.page_content,
                "metadata": doc.metadata
            })
        return "\n\n".join(context_segments), contexts_for_return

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
        RAG 问答主入口
        :param return_context: 是否返回参考上下文，用于前端溯源
        """
        context, contexts_for_return = RagService._prepare_context(
            query, collection_name, top_k, mode, enable_rerank, enable_rewrite, history
        )

        # 5. 大模型生成
        prompt = ChatPromptTemplate.from_template(RAG_CHAT_PROMPT)
        chain = prompt | get_llm() | StrOutputParser()
        answer = chain.invoke({"context": context, "question": query})

        # ========== 新增：答案相关性自检兜底 ==========
        answer = answer.strip()
        # 触发拒答的场景：明确拒答、答案过短、上下文无匹配关键词
        if "未提及相关内容" in answer or "无法为您解答" in answer:
            final_answer = answer
        else:
            # 简单关键词覆盖率校验：答案中核心词汇在上下文中的匹配比例
            answer_words = set([w for w in answer if len(w) > 1])
            context_words = set(context)
            if answer_words and context_words:
                overlap = len(answer_words & context_words) / len(answer_words)
                # 覆盖率低于阈值，判定为幻觉风险，降级拒答
                if overlap < 0.2 and len(answer) > 20:
                    final_answer = "参考资料中未提及相关内容，无法为您解答"
                else:
                    final_answer = answer
            else:
                final_answer = answer

        if return_context:
            return {
                "answer": final_answer,
                "contexts": contexts_for_return
            }
        return final_answer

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
        注意：流式路径不做答案相关性自检（逐 Token 输出时无法事后改写），
              幻觉兜底只在非流式的 chat() 生效。
        """
        context, _ = RagService._prepare_context(
            query, collection_name, top_k, mode, enable_rerank, enable_rewrite, history
        )

        # 大模型原生流式生成
        prompt = ChatPromptTemplate.from_template(RAG_CHAT_PROMPT)
        chain = prompt | get_llm() | StrOutputParser()

        # 逐 Token 产出
        for chunk in chain.stream({"context": context, "question": query}):
            yield chunk

    @staticmethod
    def stream_chat_events(
        query: str,
        collection_name: str = None,
        top_k: int = None,
        mode: str = None,
        enable_rerank: bool = None,
        enable_rewrite: bool = None,
        history: list = None
    ):
        """
        带溯源信息的流式事件流，供 SSE 接口使用
        事件顺序：先一段 contexts（检索完成后立刻推送，前端可先渲染参考资料），随后逐 token 的 delta
        :yield: {"type": "contexts"|"delta", "data": ...}
        """
        context, contexts = RagService._prepare_context(
            query, collection_name, top_k, mode, enable_rerank, enable_rewrite, history
        )
        yield {"type": "contexts", "data": contexts}

        prompt = ChatPromptTemplate.from_template(RAG_CHAT_PROMPT)
        chain = prompt | get_llm() | StrOutputParser()
        for chunk in chain.stream({"context": context, "question": query}):
            if chunk:
                yield {"type": "delta", "data": chunk}
