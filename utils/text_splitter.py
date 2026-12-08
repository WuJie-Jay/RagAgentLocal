"""
文本分块器
语义优先的递归字符分块，适配中文技术文档，减少语义腰斩
"""
from langchain_core.documents import Document
from langchain_text_splitters import RecursiveCharacterTextSplitter
from config.settings import DEFAULT_CHUNK_SIZE, DEFAULT_CHUNK_OVERLAP


def split_documents(
        docs: list[Document],
        chunk_size: int = None,
        chunk_overlap: int = None
) -> list[Document]:
    """
    智能分块：递归字符拆分，中文场景适配
    :param docs: 原始文档列表
    :param chunk_size: 块大小（字符数），不传走默认配置
    :param chunk_overlap: 重叠大小（字符数），不传走默认配置
    :return: 分块后的文档列表
    """
    chunk_size = chunk_size or DEFAULT_CHUNK_SIZE
    chunk_overlap = chunk_overlap or DEFAULT_CHUNK_OVERLAP

    splitter = RecursiveCharacterTextSplitter(
        chunk_size=chunk_size,
        chunk_overlap=chunk_overlap,
        separators=[
            "\n## ",  # Markdown 二级标题
            "\n### ",
            "\n\n",   # 段落分隔
            "。",     # 中文句号
            "！",
            "？",
            "\n",     # 换行
            "；",
            "，",
            " ",
            ""
        ],
        length_function=len,
        is_separator_regex=False
    )

    return splitter.split_documents(docs)

