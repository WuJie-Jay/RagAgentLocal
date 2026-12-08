# from langchain_community.document_loaders import PyPDFLoader
# 把原来的 PyPDFLoader 换成 PyMuPDFLoader
"""
文档加载解析器
支持 Markdown/TXT/PDF/DOCX 多格式统一解析，输出标准化 Document 对象
"""
import os
from langchain_core.documents import Document
from utils.text_cleaner import clean_text


def _load_txt_md(file_path: str) -> list[Document]:
    """加载 Markdown / 纯文本文件"""
    # 兼容中文编码：先试 UTF-8，失败降级 GBK
    try:
        with open(file_path, 'r', encoding='utf-8') as f:
            content = f.read()
    except UnicodeDecodeError:
        with open(file_path, 'r', encoding='gbk', errors='ignore') as f:
            content = f.read()

    content = clean_text(content)
    return [Document(page_content=content, metadata={"source": file_path, "file_type": os.path.splitext(file_path)[1].lower()})]


def _load_pdf(file_path: str) -> list[Document]:
    """加载 PDF 文件（纯文本版 PDF，扫描版不支持）"""
    try:
        from pypdf import PdfReader
    except ImportError:
        raise ImportError("解析 PDF 需要安装 pypdf，请执行 pip install pypdf")

    reader = PdfReader(file_path)
    docs = []
    for page_num, page in enumerate(reader.pages, 1):
        text = page.extract_text() or ""
        text = clean_text(text)
        if not text.strip():
            continue
        docs.append(Document(
            page_content=text,
            metadata={
                "source": file_path,
                "file_type": ".pdf",
                "page": page_num
            }
        ))
    return docs


def _load_docx(file_path: str) -> list[Document]:
    """加载 Word DOCX 文件"""
    try:
        from docx import Document as DocxDocument
    except ImportError:
        raise ImportError("解析 DOCX 需要安装 python-docx，请执行 pip install python-docx")

    doc = DocxDocument(file_path)
    paragraphs = [para.text.strip() for para in doc.paragraphs if para.text.strip()]
    content = clean_text('\n'.join(paragraphs))

    return [Document(page_content=content, metadata={"source": file_path, "file_type": ".docx"})]


def load_document(file_path: str) -> list[Document]:
    """
    统一文档加载入口：根据文件后缀自动选择解析器
    :param file_path: 文档绝对/相对路径
    :return: 标准化 Document 对象列表
    """
    if not os.path.exists(file_path):
        raise FileNotFoundError(f"文件不存在：{file_path}")

    ext = os.path.splitext(file_path)[1].lower()
    support_format = {
        '.md': _load_txt_md,
        '.txt': _load_txt_md,
        '.pdf': _load_pdf,
        '.docx': _load_docx
    }

    if ext not in support_format:
        raise ValueError(f"不支持的文件格式：{ext}，当前支持：{list(support_format.keys())}")

    return support_format[ext](file_path)


if __name__ == "__main__":
    # 测试：替换成你自己的PDF文件路径
    # pdf_path = "./data/uploads/test.pdf"
    # docs_pdf = load_document(pdf_path)
    #
    # # 打印前2页的内容预览
    # for i, doc in enumerate(docs_pdf[:2]):
    #     print(f"\n=== 第{i + 1}页 ===")
    #     print(f"内容预览：{doc.page_content[:200]}...")
    #     print(f"元信息：{doc.metadata}")

    md_path = "../data/uploads/test.md"
    docs_md = load_document(md_path)

    for i, doc in enumerate(docs_md[:1]):
        print(f"内容预览：{doc.page_content[:200]}...")
        print(f"元信息：{doc.metadata}")


