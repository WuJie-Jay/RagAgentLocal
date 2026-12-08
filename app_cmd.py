"""
命令行交互入口
企业级智能知识库 Agent 系统 - 命令行版本
"""
import os
import sys
from config.settings import RAG_DEFAULT_COLLECTION

# ========== 改动1：导入替换，从服务层调用，不再直接调工具层 ==========
from core.document_service import document_service  # 文档处理服务
from core.rag_service import RagService             # RAG 问答服务
from core.agent_service import run_react_agent         # Agent 服务保持原有调用


def print_title():
    """打印项目标题"""
    print("=" * 60)
    print("        企业级智能知识库 Agent 系统")
    print("        本地化部署 · 多路检索 · 二阶段精排 · Agent 工具调用")
    print("=" * 60)
    print()


def build_knowledge_base():
    """功能1：构建知识库（上传文档→分块→向量化入库）"""
    print("\n--- 构建知识库模式 ---")
    print("支持格式：.pdf / .txt / .md / .docx")
    file_path = input("请输入文档路径（相对/绝对路径均可）：").strip()

    if not os.path.exists(file_path):
        print(f"❌ 错误：文件不存在 → {file_path}")
        return

    while True:
        collection_name = input(f"请输入知识库集合名（默认 {RAG_DEFAULT_COLLECTION}）：").strip()
        if not collection_name:
            collection_name = RAG_DEFAULT_COLLECTION

        # ========== 新增：集合名校验 ==========
        import re
        # Chroma 命名规则：3-512位，仅允许字母数字._-，首尾必须是字母数字
        pattern = r'^[a-zA-Z0-9][a-zA-Z0-9._-]{1,510}[a-zA-Z0-9]$'
        if len(collection_name) < 3:
            print(f"❌ 集合名长度不能少于3个字符，当前：{len(collection_name)}个字符")
            print("💡 建议命名示例：test_kb、docs_v1、rag_demo")
            continue
        if not re.match(pattern, collection_name):
            print(f"❌ 集合名包含非法字符，仅允许字母、数字、. _ -，且首尾必须是字母或数字")
            continue
        break

    try:
        print("\n正在处理文档并构建知识库...")
        result = document_service.build_single_kb(
            file_path,
            collection_name=collection_name
        )
        print(f"✅ 知识库构建成功！")
        print(f"   集合名：{result['collection']}")
        print(f"   文件名：{result['file_name']}")
        print(f"   分块总数：{result['chunk_count']}")
    except Exception as e:
        print(f"❌ 构建失败：{str(e)}")


def rag_chat_mode():
    """功能2：基础 RAG 问答模式"""
    print("\n--- 智能问答模式 ---")
    print("默认配置：混合检索 + Rerank 精排 + 强约束防幻觉")
    print("输入问题即可获取答案，输入 q 返回主菜单\n")

    collection_name = input(f"请选择知识库集合名（默认 {RAG_DEFAULT_COLLECTION}）：").strip()
    if not collection_name:
        collection_name = RAG_DEFAULT_COLLECTION
    print(f"✅ 已连接知识库：{collection_name}\n")

    while True:
        question = input("你：").strip()
        if question.lower() == "q":
            print("退出问答模式，返回主菜单\n")
            break
        if not question:
            continue

        try:
            # ========== 改动3：对接 RagService，和API层复用同一套业务逻辑 ==========
            answer = RagService.chat(
                query=question,
                collection_name=collection_name,
                mode="ensemble",
                enable_rerank=True
            )
            print(f"AI：{answer}\n")
        except Exception as e:
            print(f"❌ 回答出错：{str(e)}\n")


def agent_chat_mode():
    """功能3：Agent 智能对话模式（支持多工具调用）"""
    print("\n--- Agent 智能对话模式 ---")
    print("支持自主调用知识库、计算器、时间工具，处理复杂多步任务")
    print("输入问题即可对话，输入 q 返回主菜单\n")

    # 新增：选择知识库集合
    collection_name = input(f"请选择知识库集合名（默认 {RAG_DEFAULT_COLLECTION}）：").strip()
    if not collection_name:
        collection_name = RAG_DEFAULT_COLLECTION
    print(f"✅ 已连接知识库：{collection_name}\n")

    chat_history = []

    while True:
        question = input("你：").strip()
        if question.lower() == "q":
            print("退出Agent模式，返回主菜单\n")
            break
        if not question:
            continue

        try:
            answer = run_react_agent(
                question,
                max_steps=5,
                chat_history=chat_history,
                collection_name=collection_name  # 透传集合名
            )
            print(f"\nAI：{answer}\n")

            chat_history.append({"role": "user", "content": question})
            chat_history.append({"role": "assistant", "content": answer})
            chat_history = chat_history[-6:]
        except Exception as e:
            print(f"❌ 执行出错：{str(e)}\n")


def main_menu():
    """主菜单循环"""
    print_title()
    while True:
        print("-" * 60)
        print("功能菜单：")
        print("  1. 构建知识库（上传文档并向量化）")
        print("  2. 智能 RAG 问答（混合检索+精排）")
        print("  3. Agent 智能对话（支持工具调用）")
        print("  4. 退出系统")
        print("-" * 60)
        choice = input("请输入功能编号：").strip()

        if choice == "1":
            build_knowledge_base()
        elif choice == "2":
            rag_chat_mode()
        elif choice == "3":
            agent_chat_mode()
        elif choice == "4":
            print("\n👋 感谢使用，再见！")
            sys.exit(0)
        else:
            print("❌ 无效输入，请输入 1-4 之间的数字\n")


if __name__ == "__main__":
    main_menu()
