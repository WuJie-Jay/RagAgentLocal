"""
检索原子能力测试：RRF 融合排序 + 检索结果缓存生命周期
不加载真实向量库与模型，只验证算法与缓存语义
"""
import time

from langchain_core.documents import Document

import utils.rag_base as rag_base


def _doc(content: str, source: str = "a.md") -> Document:
    return Document(page_content=content, metadata={"source": source})


class TestRRFFuse:
    def test_document_in_both_lists_ranks_first(self):
        vector_docs = [_doc("共同片段"), _doc("只在向量里")]
        bm25_docs = [_doc("共同片段"), _doc("只在BM25里")]

        fused = rag_base.rrf_fuse([vector_docs, bm25_docs], weights=[0.7, 0.3], k=60)
        assert fused[0].page_content == "共同片段"

    def test_result_deduplicated_by_content(self):
        vector_docs = [_doc("片段A"), _doc("片段B")]
        bm25_docs = [_doc("片段A"), _doc("片段C")]

        fused = rag_base.rrf_fuse([vector_docs, bm25_docs])
        assert len(fused) == len({d.page_content for d in fused}) == 3

    def test_same_content_different_source_kept_separately(self):
        """同内容不同来源不再被合并，避免丢失溯源信息"""
        vector_docs = [_doc("相同的段落", source="a.md")]
        bm25_docs = [_doc("相同的段落", source="b.md")]

        fused = rag_base.rrf_fuse([vector_docs, bm25_docs])
        assert len(fused) == 2
        assert {d.metadata["source"] for d in fused} == {"a.md", "b.md"}

    def test_doc_without_metadata_still_works(self):
        d = Document(page_content="无元信息片段")
        assert len(rag_base.rrf_fuse([[d], [d]])) == 1

    def test_default_equal_weights(self):
        fused = rag_base.rrf_fuse([[_doc("x")], [_doc("y")]])
        assert {d.page_content for d in fused} == {"x", "y"}

    def test_empty_input_returns_empty(self):
        assert rag_base.rrf_fuse([[], []]) == []


class TestRetrieveCache:
    def setup_method(self):
        rag_base._retrieve_cache.clear()

    def test_cache_hit_returns_same_docs(self):
        key = rag_base._make_cache_key("vector", "问题", "kb1", 5)
        docs = [_doc("命中片段")]
        rag_base._write_cache(key, docs)

        assert rag_base._read_cache(key) == docs
        assert key == "vector:kb1:5:问题"

    def test_expired_entry_removed(self, monkeypatch):
        monkeypatch.setattr(rag_base, "RETRIEVE_CACHE_EXPIRE", 0)
        key = "ensemble:kb1:5:过期问题"
        rag_base._retrieve_cache[key] = ([_doc("旧片段")], time.time() - 1)

        assert rag_base._read_cache(key) is None
        assert key not in rag_base._retrieve_cache

    def test_cache_disabled_by_switch(self, monkeypatch):
        monkeypatch.setattr(rag_base, "ENABLE_RETRIEVE_CACHE", False)
        key = "vector:kb1:5:开关关闭"
        rag_base._write_cache(key, [_doc("片段")])

        assert rag_base._read_cache(key) is None

    def test_clear_only_target_collection(self):
        rag_base._write_cache("vector:kb1:5:q1", [_doc("a")])
        rag_base._write_cache("vector:kb2:5:q1", [_doc("b")])

        rag_base._clear_cache_by_collection("kb1")

        assert rag_base._read_cache("vector:kb1:5:q1") is None
        assert rag_base._read_cache("vector:kb2:5:q1") is not None
