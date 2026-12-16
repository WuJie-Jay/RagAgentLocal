"""
Agent 业务服务层
v1.1.0 效果优化版：精细化工具描述 + Few-shot示例 + 格式容错升级
基于 ReAct 思考框架，支持可插拔工具注册、多轮记忆、三级容错机制
"""
import json
import re
import chromadb
from langchain_core.tools import tool
from langchain_ollama import OllamaLLM

from core.rag_service import RagService
from utils.rag_base import get_llm, get_chroma_client
from config.settings import (
    LLM_MODEL,
    LLM_TEMPERATURE,
    LLM_NUM_CTX,
    LLM_NUM_THREAD,
    OLLAMA_BASE_URL,
    CHROMA_PERSIST_DIR,
    AGENT_DEFAULT_MAX_STEPS,
    AGENT_FORMAT_RETRY_TIMES
)

_decision_llm = None


def get_decision_llm():
    """
    决策专用小模型实例：只用来输出「Action + 参数」或 NO_TOOL
    单独限制 num_predict，避免 7B 在决策时输出长篇内心戏把首字拖到 20 秒
    """
    global _decision_llm
    if _decision_llm is None:
        _decision_llm = OllamaLLM(
            model=LLM_MODEL,
            base_url=OLLAMA_BASE_URL,
            temperature=0.0,
            num_predict=64,
            num_ctx=LLM_NUM_CTX,
            num_thread=LLM_NUM_THREAD
        )
    return _decision_llm


class AgentService:
    """
    Agent 服务主类
    封装工具注册、思考循环、容错处理、上下文管理
    """

    def __init__(self, collection_name: str = "default", chat_history: list = None):
        # 上下文状态
        self.collection_name = collection_name
        self.chat_history = chat_history or []

        # 初始化模型（复用全局 LLM 单例，避免每次对话重复新建连接）
        self.llm = get_llm()

        # 工具注册中心
        self.tools = []
        self.tool_map = {}
        self._register_default_tools()

        # 构建系统提示词
        self.system_prompt = self._build_system_prompt()

        # 容错配置
        self.max_format_retry = AGENT_FORMAT_RETRY_TIMES
        self.max_steps = AGENT_DEFAULT_MAX_STEPS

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
        """动态生成带工具信息 + Few-shot 示例的系统提示词"""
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
2. 常识类、闲聊类问题直接回答，不要调用工具
3. 一次只能调用一个工具，必须传入正确的参数名和参数值
4. ⚠️ 绝对禁止自行生成 Observation 内容，Observation 只能由系统返回，自己编造的结果无效
5. 工具调用失败就根据错误信息调整参数，不要强行回答
6. 知识库内的专业问题必须调用 knowledge_base_qa 查询，禁止用自身知识回答
7. 一次只能输出一步：要么输出 Thought+Action+Action Input，要么输出 Thought+Final Answer

【可用工具列表】
{tool_descs}

【正确示例 1：知识库查询】
Thought: 用户问的是系统产品定义，属于知识库内的专业内容，需要调用知识库查询
Action: knowledge_base_qa
Action Input: {{"question": "本系统的产品定义是什么"}}
Observation: 【知识库查询成功】本系统是一款企业级本地化智能知识库系统...
Thought: 我已经收集到足够信息，可以给出最终答案
Final Answer: 本系统是一款企业级本地化智能知识库系统...

【正确示例 2：数学计算】
Thought: 用户需要计算数学表达式，应该调用计算器工具
Action: calculator
Action Input: {{"expression": "256 * 12"}}
Observation: 计算成功，结果：3072
Thought: 我已经收集到足够信息，可以给出最终答案
Final Answer: 256 乘以 12 的结果是 3072。
"""

    # ===================== 输出解析（容错升级版） =====================
    @staticmethod
    def _parse_action(response: str) -> dict:
        """
        解析模型输出，提取动作或最终答案
        内置幻觉截断 + JSON 格式容错修正
        """
        # 强制截断：Observation 之后的内容全部丢弃（防止模型编造结果）
        obs_index = response.find("Observation:")
        if obs_index != -1:
            response = response[:obs_index].strip()

        # 优先匹配工具调用
        action_match = re.search(r"Action:\s*(\w+)", response)
        input_match = re.search(r"Action Input:\s*(\{[\s\S]*?\})", response)

        if action_match and input_match:
            tool_name = action_match.group(1).strip()
            raw_params = input_match.group(1).strip()

            # ========== JSON 格式容错修正 ==========
            try:
                params = json.loads(raw_params)
            except json.JSONDecodeError:
                # 修正1：单引号改双引号
                raw_params_fixed = raw_params.replace("'", '"')
                try:
                    params = json.loads(raw_params_fixed)
                except json.JSONDecodeError:
                    # 修正2：补全缺失的引号
                    try:
                        raw_params_fixed = re.sub(r'(\w+)(?=\s*:)', r'"\1"', raw_params_fixed)
                        params = json.loads(raw_params_fixed)
                    except json.JSONDecodeError:
                        return {"type": "error", "msg": "参数JSON格式错误，请修正后重新输出"}

            return {
                "type": "action",
                "tool_name": tool_name,
                "params": params
            }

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

            # 幻觉截断：丢弃模型编造的 Observation
            obs_index = full_response.find("Observation:")
            if obs_index != -1:
                clean_response = full_response[:obs_index].strip()
            else:
                clean_response = full_response.strip()

            # 干净内容加入上下文
            history += f"{clean_response}\n"

            # 解析输出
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
                        if tool_name not in self.tool_map:
                            obs = f"错误：不存在工具「{tool_name}」，请从可用工具中选择"
                        else:
                            try:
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
                format_retry = 0

            else:
                # 格式错误，重试机制
                format_retry += 1
                if format_retry > self.max_format_retry:
                    return "抱歉，多次输出格式错误，无法完成任务，请换一种提问方式"
                obs = f"格式错误：{result['msg']}，请严格按照指定格式重新输出"
                print(f"Observation: {obs}")
                history += f"Observation: {obs}\n"

        return "已达到最大思考步数，无法完成当前任务，请简化问题后重试"

    # ===================== 流式链路（决策 → 工具 → 逐 token 作答） =====================
    _TOOL_LABELS = {
        "knowledge_base_qa": "正在检索知识库",
        "calculator": "正在计算",
        "get_current_time": "正在读取系统时间",
        "get_kb_stats": "正在统计知识库",
        "list_collections": "正在读取知识库列表",
    }

    # 追问常见指代词：命中即视为「话题延续」，强制先查一次知识库
    _FOLLOWUP_MARKERS = ("它", "这个", "那个", "上面", "上述", "刚才", "前面", "该文档", "该知识库")

    def _looks_like_followup(self, user_input: str) -> bool:
        if not self.chat_history:
            return False
        question = user_input.strip()
        if len(question) > 24:
            return False
        return any(marker in question for marker in self._FOLLOWUP_MARKERS)

    def _build_decision_prompt(self, user_input: str, observations: list) -> str:
        """决策提示词：只负责判断「要不要调工具、调哪个」，不负责作答，输出很短"""
        tool_descs = "\n".join([f"- {t.name}: {t.description}" for t in self.tools])

        history_block = ""
        if self.chat_history:
            recent = self.chat_history[-4:]
            lines = [f"{m['role']}: {m['content'][:200]}" for m in recent]
            history_block = "【对话历史】\n" + "\n".join(lines) + "\n\n"

        obs_block = ""
        if observations:
            done = "\n".join([f"- 已调用 {name}" for name, _ in observations])
            obs_block = f"【本轮已完成的工具调用】\n{done}\n\n"

        return f"""你是一个工具调度器，只判断是否需要调用工具，不负责回答用户。
{tool_descs}

{history_block}{obs_block}【用户问题】{user_input}

【输出规则】只输出下面两种之一，不要输出任何解释、不要输出 Observation：
1. 需要调用工具时：
Action: 工具名
Action Input: {{"参数名": "参数值"}}
2. 已有足够信息（或问题本身不需要工具）时：
NO_TOOL

【判断原则】
- 知识库相关的专业问题、文档内容、技术参数、项目信息，一律调用 knowledge_base_qa
- 如果【对话历史】里上一轮是在回答知识库内容，本轮追问（如「它」「这个」「还有呢」）也必须调用 knowledge_base_qa
- 数学计算调用 calculator；询问当前时间调用 get_current_time；询问知识库统计或列表调用 get_kb_stats / list_collections
- 只有明确的闲聊、问候、或与知识库无关的通识问题才输出 NO_TOOL
- 拿不准时优先调用 knowledge_base_qa：多查一次只是慢几秒，不查导致答错更严重
- 如果【本轮已完成的工具调用】里已经包含所需信息，输出 NO_TOOL
"""

    def _build_answer_prompt(self, user_input: str, observations: list) -> str:
        """作答提示词：拿到工具结果后，只输出给用户看的最终答案"""
        history_block = ""
        if self.chat_history:
            recent = self.chat_history[-6:]
            lines = [f"{m['role']}: {m['content'][:300]}" for m in recent]
            history_block = "【对话历史】\n" + "\n".join(lines) + "\n\n"

        if observations:
            obs_text = "\n\n".join(
                [f"【工具结果：{name}】\n{content}" for name, content in observations]
            )
            rules = (
                "1. 只能依据上面的【工具结果】作答，不要用你自己的知识补充；\n"
                "2. 工具结果里没有的信息，明确说「参考资料中未提及相关内容」，不要编造；\n"
                "3. 需要计算或时间时直接引用工具给的结果。"
            )
        else:
            obs_text = "（本轮未调用工具）"
            rules = "这是常识或闲聊类问题，用简洁的中文直接作答，不要编造事实性细节。"

        return f"""你是一个严谨的助手。请只输出给用户的最终答案，不要输出 Thought、Action、Observation 等任何过程标签。
{history_block}【用户问题】{user_input}

【工具结果】
{obs_text}

【作答要求】
{rules}
"""

    @staticmethod
    def _parse_decision(response: str) -> dict:
        """解析决策输出：工具调用 / 无需工具"""
        obs_index = response.find("Observation:")
        if obs_index != -1:
            response = response[:obs_index]

        action_match = re.search(r"Action:\s*(\w+)", response)
        input_match = re.search(r"Action Input:\s*(\{[\s\S]*?\})", response)

        if action_match and input_match:
            raw_params = input_match.group(1).strip()
            params = None
            for candidate in (
                raw_params,
                raw_params.replace("'", '"'),
                re.sub(r'(\w+)(?=\s*:)', r'"\1"', raw_params.replace("'", '"')),
            ):
                try:
                    params = json.loads(candidate)
                    break
                except json.JSONDecodeError:
                    continue
            if params is None:
                return {"type": "no_tool"}
            return {"type": "action", "tool_name": action_match.group(1).strip(), "params": params}

        # 模型跑偏时按「不调工具、直接作答」处理，避免格式错误陷入重试
        return {"type": "no_tool"}

    def _run_tool(self, tool_name: str, params: dict) -> str:
        if tool_name not in self.tool_map:
            return f"错误：不存在工具「{tool_name}」，请从可用工具中选择"
        try:
            return self.tool_map[tool_name].invoke(params)
        except Exception as e:
            return f"工具执行失败：{str(e)}"

    def chat_stream_events(self, user_input: str):
        """
        流式 Agent 对话：先做一次轻量决策，执行工具，再用原生流式生成最终答案
        :yield: {"type": "status", "data": "正在检索知识库"}  工具执行进度
                {"type": "contexts", "data": [...]}          知识库检索片段（溯源用）
                {"type": "delta", "data": "文本"}            最终答案的增量 token
        说明：决策阶段必须用非流式调用拿完整输出才能解析 Action；
              只有最终作答走流式，因此首字延迟 = 决策 + 工具 + 预填充。
        """
        global _current_collection, _current_chat_history, _collected_contexts
        _current_collection = self.collection_name
        _current_chat_history = self.chat_history
        _collected_contexts = []

        observations = []
        called = set()
        step = 0

        # 追问兜底：带指代词且话题延续上一轮时，直接先查一次知识库，
        # 不把「是否要查」完全交给 7B 判断（实测会漏检，进而在没有资料的情况下瞎答）
        if self._looks_like_followup(user_input):
            signature = f"knowledge_base_qa:{user_input}"
            called.add(signature)
            yield {"type": "status", "data": self._TOOL_LABELS["knowledge_base_qa"]}
            observation = self._run_tool("knowledge_base_qa", {"question": user_input})
            observations.append(("knowledge_base_qa", observation))
            if _collected_contexts:
                yield {"type": "contexts", "data": list(_collected_contexts)}
            step += 1

        while step < self.max_steps:
            step += 1
            decision_prompt = self._build_decision_prompt(user_input, observations)
            decision = self._parse_decision(get_decision_llm().invoke(decision_prompt))
            if decision["type"] != "action":
                break

            tool_name = decision["tool_name"]
            params = decision["params"]

            # 同一工具不重复调用，避免死循环白烧时间
            signature = f"{tool_name}:{json.dumps(params, ensure_ascii=False, sort_keys=True)}"
            if signature in called:
                break
            called.add(signature)

            yield {"type": "status", "data": self._TOOL_LABELS.get(tool_name, f"正在调用 {tool_name}")}
            observation = self._run_tool(tool_name, params)
            observations.append((tool_name, observation))

            # 工具内部检索到的片段在这里回传，前端可先渲染参考资料
            if _collected_contexts:
                yield {"type": "contexts", "data": list(_collected_contexts)}

        prompt = self._build_answer_prompt(user_input, observations)
        for chunk in self.llm.stream(prompt):
            if chunk:
                yield {"type": "delta", "data": chunk}


# ===================== 全局上下文透传（工具层使用） =====================
_current_collection = "default"
_current_chat_history = []
_collected_contexts = []


def _reset_collected_contexts():
    """每次问答开始前清空，避免上一轮的片段混进本轮溯源"""
    global _collected_contexts
    _collected_contexts = []


def _collect_contexts(contexts: list):
    """把工具检索到的片段累积起来，按「来源 + 内容」去重"""
    global _collected_contexts
    seen = {(c.get("metadata", {}).get("source", ""), c.get("content", "")) for c in _collected_contexts}
    for ctx in contexts:
        key = (ctx.get("metadata", {}).get("source", ""), ctx.get("content", ""))
        if key not in seen:
            seen.add(key)
            _collected_contexts.append(ctx)


# ===================== 工具定义（精细化描述） =====================
@tool
def calculator(expression: str) -> str:
    """
    数学计算器工具。
    【适用场景】需要进行数学计算、算术运算、数值求解时调用
    【不适用场景】文字问题、概念查询、知识库问题
    参数 expression 为合法的数学表达式字符串，例如 "256 * 12"
    """
    try:
        result = eval(expression)
        return f"计算成功，结果：{result}"
    except Exception as e:
        return f"计算失败：{str(e)}"


@tool
def get_current_time() -> str:
    """
    获取当前系统时间工具。
    【适用场景】询问现在几点、当前日期时间时调用
    【不适用场景】历史时间、特定时区时间查询
    无需传入任何参数
    """
    from datetime import datetime
    return f"当前时间：{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}"


@tool
def knowledge_base_qa(question: str) -> str:
    """
    RAG知识库问答工具。
    【适用场景】用户询问知识库内的专业内容、文档定义、技术参数、系统架构等专业问题时调用
    【不适用场景】常识问题、闲聊、计算、时间查询
    参数 question 为用户的问题字符串。
    """
    print(f"\n[工具调试] 知识库查询：{question}")
    try:
        result = RagService.chat(
            query=question,
            collection_name=_current_collection,
            mode="ensemble",
            enable_rerank=True,
            enable_rewrite=True,
            history=_current_chat_history,
            return_context=True
        )
        answer = result["answer"]
        # 收集本次检索片段，供流式接口回传给前端做溯源
        _collect_contexts(result.get("contexts") or [])
        if not answer or "未提及相关内容" in answer:
            return "【知识库无结果】参考资料中未提及相关内容"
        return f"【知识库查询成功】{answer}"
    except Exception as e:
        return f"【知识库查询失败】{str(e)}"


@tool
def get_kb_stats(**kwargs) -> str:
    """
    获取当前知识库统计信息工具。
    【适用场景】用户询问知识库有多少文档、多少条数据、向量维度、统计信息时调用
    【不适用场景】问答、计算、闲聊
    无需传入任何参数
    """
    try:
        client = get_chroma_client()
        collection = client.get_collection(_current_collection)
        count = collection.count()
        dim = "未知"
        if count > 0:
            sample = collection.get(limit=1, include=["embeddings"])
            embeddings = sample.get("embeddings")
            if embeddings is not None and len(embeddings) > 0 and embeddings[0] is not None:
                dim = len(embeddings[0])
        return f"知识库「{_current_collection}」统计：\n- 文档块总数：{count} 条\n- 向量维度：{dim}"
    except Exception as e:
        return f"获取统计失败：{str(e)}"


@tool
def list_collections(**kwargs) -> str:
    """
    列出所有知识库集合工具。
    【适用场景】用户询问有哪些知识库、有哪些集合、系统有哪些库时调用
    【不适用场景】问答、计算、闲聊
    无需传入任何参数
    """
    try:
        client = get_chroma_client()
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
    agent = AgentService(collection_name="md_kb")
    result = agent.chat("本系统的产品定义是什么？")
    print("\n=== 最终输出 ===")
    print(result)
