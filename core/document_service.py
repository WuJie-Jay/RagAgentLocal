"""
文档处理业务服务
对接上层接口与底层工具，封装完整入库流程，支持单文件/批量处理、异常容错
"""
import os
from utils.document_loader import load_document
from utils.text_splitter import split_documents
from utils.rag_base import build_vector_db
from config.settings import RAG_DEFAULT_COLLECTION


class DocumentService:
    @staticmethod
    def build_single_kb(
            file_path: str,
            collection_name: str = None,
            chunk_size: int = None,
            chunk_overlap: int = None
    ) -> dict:
        """
        单文件构建知识库
        :return: 构建结果统计
        """
        collection_name = collection_name or RAG_DEFAULT_COLLECTION

        # 1. 加载解析
        docs = load_document(file_path)

        # 2. 智能分块
        chunks = split_documents(docs, chunk_size=chunk_size, chunk_overlap=chunk_overlap)

        # 3. 向量化入库（复用已分块结果，避免二次解析；复用原有 Chroma 入库逻辑）
        build_vector_db(file_path, collection_name=collection_name, chunks=chunks)

        return {
            "success": True,
            "file_name": os.path.basename(file_path),
            "collection": collection_name,
            "chunk_count": len(chunks),
            "message": "知识库构建成功"
        }

    @staticmethod
    def build_batch_kb(
            file_path_list: list[str],
            collection_name: str = None,
            chunk_size: int = None,
            chunk_overlap: int = None
    ) -> dict:
        """
        批量文件构建知识库，单文件异常不中断整体任务
        :return: 批量处理汇总结果
        """
        collection_name = collection_name or RAG_DEFAULT_COLLECTION
        success_list = []
        fail_list = []
        total_chunks = 0

        for file_path in file_path_list:
            try:
                result = DocumentService.build_single_kb(
                    file_path,
                    collection_name=collection_name,
                    chunk_size=chunk_size,
                    chunk_overlap=chunk_overlap
                )
                success_list.append(result)
                total_chunks += result["chunk_count"]
            except Exception as e:
                fail_list.append({
                    "file_name": os.path.basename(file_path),
                    "error": str(e)
                })

        return {
            "collection": collection_name,
            "total_files": len(file_path_list),
            "success_count": len(success_list),
            "fail_count": len(fail_list),
            "total_chunks": total_chunks,
            "success_details": success_list,
            "fail_details": fail_list,
            "message": f"批量处理完成：成功{len(success_list)}个，失败{len(fail_list)}个"
        }


# 全局单例，方便外部调用
document_service = DocumentService()
