"""
文档预处理链路测试：文本清洗 + 递归分块
这两步直接决定检索质量，且是纯函数，适合作为回归基线
"""
from langchain_core.documents import Document

from utils.text_cleaner import clean_text
from utils.text_splitter import split_documents


class TestCleanText:
    def test_remove_control_and_zero_width_chars(self):
        raw = "abc\u200bdef\x00ghi\ufeffjkl"
        assert clean_text(raw) == "abcdefghijkl"

    def test_normalize_line_endings(self):
        """统一 \r\n / \r 为 \n（行尾有标点，不会被当断句合并）"""
        assert clean_text("第一行。\r\n第二行。\r第三行。") == "第一行。\n第二行。\n第三行。"

    def test_merge_line_break_without_punctuation(self):
        """PDF 提取常见的换行断句：行尾无标点应与下一行合并"""
        raw = "这是一个被错误\n断开的句子。"
        assert clean_text(raw) == "这是一个被错误断开的句子。"

    def test_keep_line_break_when_sentence_ended(self):
        raw = "第一句结束。\n第二句开始。"
        assert clean_text(raw) == "第一句结束。\n第二句开始。"

    def test_compress_blank_lines_and_spaces(self):
        raw = "标题\n\n\n\n正文    有   多空格"
        assert clean_text(raw) == "标题\n\n正文 有 多空格"

    def test_empty_input(self):
        assert clean_text("") == ""
        assert clean_text(None) == ""


class TestSplitDocuments:
    def test_split_respects_chunk_size(self):
        docs = [Document(page_content="测试内容。" * 200, metadata={"source": "a.md"})]
        chunks = split_documents(docs, chunk_size=200, chunk_overlap=20)
        assert len(chunks) > 1
        # 递归字符分块允许少量溢出，给 10% 容差
        assert all(len(c.page_content) <= 220 for c in chunks)

    def test_metadata_preserved(self):
        docs = [Document(page_content="短文本", metadata={"source": "b.md", "file_type": ".md"})]
        chunks = split_documents(docs, chunk_size=500, chunk_overlap=50)
        assert len(chunks) == 1
        assert chunks[0].metadata["source"] == "b.md"

    def test_empty_documents(self):
        assert split_documents([], chunk_size=500, chunk_overlap=50) == []
