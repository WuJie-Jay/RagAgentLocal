"""
Agent 业务服务层
基于 ReAct 思考框架，支持可插拔工具注册、多轮记忆、三级容错机制
与 RagService、DocumentService 对齐分层规范
"""
import json
import re
import chromadb
from langchain_core.tools import tool
from langchain_ollama import OllamaLLM

from core.rag_service import RagService
from config.settings import (
    LLM_MODEL,
    LLM_TEMPERATURE,
    OLLAMA_BASE_URL,
    CHROMA_PERSIST_DIR
)


class AgentService:
    """
    Agent 服务主类
    封装工具注册、思考循环、容错处理、上下文管理
    """

    def __init__(self, collection_name: str = "default", chat_history: list = None):
        # 上下文状态
        self.collection_name = collection_name
        self.chat_history = chat_history or []

        # 初始化模型
        self.llm = OllamaLLM(
            model=LLM_MODEL,
            base_url=OLLAMA_BASE_URL,
            temperature=LLM_TEMPERATURE
        )

        # 工具注册中心
        self.tools = []
        self.tool_map = {}
        self._register_default_tools()

        # 构建系统提示词
        self.system_prompt = self._build_system_prompt()

        # 容错配置
        self.max_format_retry = 2  # 格式错误最大重试次数
        self.max_steps = 5        # 最大思考步数

    # ===================== 工具注册 =====================
    def _register_default_tools(self):
        """注册默认工具集，可扩展"""
        default_tools = [
            calculator,
            get_current_time,
            knowledge_base_qa,
            get_kb_stats,
            list_collections
        ]
        for tool_obj in default_tools:
            self.add_tool(tool_obj)

    def add_tool(self, tool_obj):
        """添加单个工具（可插拔扩展）"""
        self.tools.append(tool_obj)
        self.tool_map[tool_obj.name] = tool_obj

    def _build_system_prompt(self) -> str:
        """动态生成带工具信息的系统提示词"""
        tool_names = ", ".join([t.name for t in self.tools])
        tool_descs = "\n".join([f"- {t.name}: {t.description}" for t in self.tools])

        return f"""
你是一个会思考、会调用工具的智能助手。解决问题时，请严格按照以下格式进行思考和行动：
Thought: 你对当前问题的分析，下一步打算做什么
Action: 要调用的工具名称，只能从 [{tool_names}] 中选择
Action Input: 调用工具的参数，严格按照JSON格式输出，必须包含所有必填参数
Observation: 工具执行后的结果（这一步由系统返回，你绝对不能自己写）
...（可以重复多轮 Thought/Action/Action Input/Observation）
当你认为信息足够、可以给出最终答案时，请输出：
Thought: 我已经收集到足够信息，可以给出最终答案
Final Answer: 你的最终答案

【硬性规则 - 违反会导致严重错误】
1. 必须严格按照上面的格式输出，不要多余内容
2. 常识类问题直接回答，不要调用知识库工具
3. 一次只能调用一个工具，必须传入正确的参数名和参数值
4. ⚠️ 绝对禁止自行生成 Observation 内容，Observation 只能由系统返回给你，自己编造的结果无效
5. 工具调用失败就根据错误信息调整参数，不要强行回答
6. RAG 技术、知识库相关的专业问题，必须调用 knowledge_base_qa 工具查询，禁止直接回答
7. 一次只能输出一步：要么输出 Thought+Action+Action Input，要么输出 Thought+Final Answer

可用工具列表：
{tool_descs}
"""

    # ===================== 输出解析 =====================
    @staticmethod
    def _parse_action(response: str) -> dict:
        """
        解析模型输出，提取动作或最终答案
        内置幻觉截断：自动丢弃模型编造的 Observation
        """
        # 强制截断：Observation 之后的内容全部丢弃（防止模型编造结果）
        obs_index = response.find("Observation:")
        if obs_index != -1:
            response = response[:obs_index].strip()

        # 优先匹配工具调用
        action_match = re.search(r"Action:\s*(\w+)", response)
        input_match = re.search(r"Action Input:\s*(\{[\s\S]*?\})", response)
        if action_match and input_match:
            try:
                params = json.loads(input_match.group(1).strip())
                return {
                    "type": "action",
                    "tool_name": action_match.group(1).strip(),
                    "params": params
                }
            except json.JSONDecodeError:
                return {"type": "error", "msg": "参数JSON格式错误，请修正后重新输出"}

        # 匹配最终答案
        final_match = re.search(r"Final Answer:\s*(.+)", response, re.DOTALL)
        if final_match:
            return {"type": "final", "content": final_match.group(1).strip()}

        return {"type": "error", "msg": "无法解析输出格式，请严格按照指定格式输出"}

    # ===================== 核心思考循环 =====================
    def chat(self, user_input: str) -> str:
        """
        Agent 对话主入口
        :param user_input: 用户问题
        :return: 最终答案
        """
        # 注入上下文到工具环境
        global _current_collection, _current_chat_history
        _current_collection = self.collection_name
        _current_chat_history = self.chat_history

        # 初始化对话上下文
        history = f"System: {self.system_prompt}\n\nUser: {user_input}\n"
        step = 0
        format_retry = 0
        last_tool = ""
        same_tool_count = 0

        while step < self.max_steps:
            step += 1
            print(f"\n--- 第 {step} 步思考 ---")

            # 模型推理
            full_response = self.llm.invoke(history).strip()
            print(full_response)

            # ========== 核心修复：截断幻觉内容再加入上下文 ==========
            # 只保留 Thought + Action + Action Input，丢弃模型编造的 Observation 和后续幻觉
            obs_index = full_response.find("Observation:")
            if obs_index != -1:
                clean_response = full_response[:obs_index].strip()
            else:
                clean_response = full_response.strip()

            # 把干净的思考内容加入上下文，绝对不能把假 Observation 加进去
            history += f"{clean_response}\n"

            # 解析输出（用截断后的内容解析）
            result = self._parse_action(full_response)

            if result["type"] == "final":
                print("\n=== 最终答案 ===")
                return result["content"]

            elif result["type"] == "action":
                tool_name = result["tool_name"]
                params = result["params"]

                # 死循环检测：连续调用同一工具且参数不变
                if tool_name == last_tool:
                    same_tool_count += 1
                    if same_tool_count >= 3:
                        obs = "错误：已连续多次调用同一工具，无法获取更多信息，请直接给出最终答案"
                    else:
                        # 执行工具
                        if tool_name not in self.tool_map:
                            obs = f"错误：不存在工具「{tool_name}」，请从可用工具中选择"
                        else:
                            try:
                                # ========== 修复：工具调用兼容多余参数，避免模型乱传参报错 ==========
                                obs = self.tool_map[tool_name].invoke(params)
                            except Exception as e:
                                obs = f"工具执行失败：{str(e)}，请检查参数后重试"
                else:
                    same_tool_count = 0
                    last_tool = tool_name
                    if tool_name not in self.tool_map:
                        obs = f"错误：不存在工具「{tool_name}」，请从可用工具中选择"
                    else:
                        try:
                            obs = self.tool_map[tool_name].invoke(params)
                        except Exception as e:
                            obs = f"工具执行失败：{str(e)}，请检查参数后重试"

                print(f"Observation: {obs}")
                history += f"Observation: {obs}\n"
                format_retry = 0  # 成功调用后重置格式重试计数

            else:
                # 格式错误，重试机制
                format_retry += 1
                if format_retry > self.max_format_retry:
                    return "抱歉，多次输出格式错误，无法完成任务，请换一种提问方式"
                obs = f"格式错误：{result['msg']}，请严格按照指定格式重新输出"
                print(f"Observation: {obs}")
                history += f"Observation: {obs}\n"

        return "已达到最大思考步数，无法完成当前任务，请简化问题后重试"


# ===================== 全局上下文透传（工具层使用） =====================
_current_collection = "default"
_current_chat_history = []


# ===================== 工具定义（可插拔扩展） =====================
@tool
def calculator(expression: str) -> str:
    """数学计算器工具。当需要进行数学计算、算术运算时调用，参数为合法的数学表达式字符串。"""
    try:
        result = eval(expression)
        return f"计算成功，结果：{result}"
    except Exception as e:
        return f"计算失败：{str(e)}"


@tool
def get_current_time() -> str:
    """获取当前系统时间，询问现在几点、当前时间时调用，无需参数。"""
    from datetime import datetime
    return f"当前时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"


@tool
def knowledge_base_qa(question: str) -> str:
    """
    RAG知识库问答工具。
    仅当用户询问知识库内的专业内容、文档信息时调用。
    常识问题、通用知识禁止调用此工具。
    参数 question 为用户的问题字符串。
    """
    print(f"\n[工具调试] 知识库查询：{question}")
    try:
        answer = RagService.chat(
            query=question,
            collection_name=_current_collection,
            mode="ensemble",
            enable_rerank=True,
            enable_rewrite=True,
            history=_current_chat_history
        )
        if not answer or "未提及相关内容" in answer:
            return "【知识库无结果】参考资料中未提及相关内容"
        return f"【知识库查询成功】{answer}"
    except Exception as e:
        return f"【知识库查询失败】{str(e)}"


@tool
def get_kb_stats(**kwargs) -> str:
    """
    获取当前知识库统计信息。
    当用户询问知识库有多少文档、多少条数据、向量维度时调用，无需传任何参数。
    """
    try:
        client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        collection = client.get_collection(_current_collection)
        count = collection.count()

        # ========== 修复：numpy 数组真值判断问题 ==========
        sample = collection.get(limit=1, include=["embeddings"])
        embeddings = sample.get("embeddings")
        if embeddings is not None and len(embeddings) > 0 and embeddings[0] is not None:
            dim = len(embeddings[0])
        else:
            dim = "未知"

        return f"知识库「{_current_collection}」统计：\n- 文档块总数：{count} 条\n- 向量维度：{dim}"
    except Exception as e:
        return f"获取统计失败：{str(e)}"


@tool
def list_collections(**kwargs) -> str:
    """
    列出系统中所有已创建的知识库集合。
    当用户询问有哪些知识库、有哪些集合时调用，无需传任何参数。
    """
    try:
        client = chromadb.PersistentClient(path=CHROMA_PERSIST_DIR)
        collections = client.list_collections()
        names = [col.name for col in collections]
        if not names:
            return "当前系统中暂无已创建的知识库"
        return f"已创建的知识库列表：\n" + "\n".join([f"- {name}" for name in names])
    except Exception as e:
        return f"获取列表失败：{str(e)}"


# ===================== 向后兼容：快捷函数 =====================
def run_react_agent(
    user_input: str,
    max_steps: int = 5,
    chat_history: list = None,
    collection_name: str = "default"
) -> str:
    """
    兼容历史调用的快捷函数
    原有代码零修改即可运行
    """
    agent = AgentService(collection_name=collection_name, chat_history=chat_history)
    agent.max_steps = max_steps
    return agent.chat(user_input)


# ===================== 本地测试 =====================
if __name__ == "__main__":
    agent = AgentService(collection_name="test_md")
    result = agent.chat("这个知识库有多少条数据？")
    print("\n=== 最终输出 ===")
    print(result)
