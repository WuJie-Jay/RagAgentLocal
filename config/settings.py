"""
全局配置文件
v1.3.0 容器化版：所有环境相关项支持环境变量覆盖（本地默认值保持不变）
"""
import os

# ===================== 路径配置 =====================
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.getenv("DATA_DIR", os.path.join(BASE_DIR, "data"))
CHROMA_PERSIST_DIR = os.getenv("CHROMA_PERSIST_DIR", os.path.join(DATA_DIR, "chroma_db"))
UPLOAD_DIR = os.getenv("UPLOAD_DIR", os.path.join(DATA_DIR, "uploads"))

# ===================== 建库文件路径白名单 =====================
# 建库接口只接受白名单目录下的文件，避免通过接口读取服务器上的任意文件。
# 默认白名单：项目根目录 + 上传目录；如需指向外部资料盘，用环境变量覆盖（多个目录用系统路径分隔符隔开）。
DEFAULT_ALLOWED_DOC_DIRS = os.pathsep.join([BASE_DIR, UPLOAD_DIR])
ALLOWED_DOC_DIRS = [
    os.path.abspath(os.path.expanduser(p.strip()))
    for p in os.getenv("ALLOWED_DOC_DIRS", DEFAULT_ALLOWED_DOC_DIRS).split(os.pathsep)
    if p.strip()
]
# 上传文件落盘目录固定加入白名单，避免上传后又被自己的校验拦住
_upload_abs = os.path.abspath(os.path.expanduser(UPLOAD_DIR))
if _upload_abs not in ALLOWED_DOC_DIRS:
    ALLOWED_DOC_DIRS.append(_upload_abs)
# 允许入库的文件类型：与 utils/document_loader.py 的解析器保持一致
ALLOWED_DOC_EXTENSIONS = [".md", ".txt", ".pdf", ".docx"]
# 上传文件体积上限（MB）：本地单机场景够用，也避免误传大文件把内存打满
MAX_UPLOAD_MB = int(os.getenv("MAX_UPLOAD_MB", "20"))

# ===================== 大模型配置 =====================
# [v1.3.0 改动] 支持环境变量覆盖：容器内需指向宿主机 Ollama（host.docker.internal）
OLLAMA_BASE_URL = os.getenv("OLLAMA_BASE_URL", "http://localhost:11434")
LLM_MODEL = "qwen2.5:7b-instruct-q4_K_M"
LLM_TEMPERATURE = 0.1  # 优化：降低温度，减少幻觉
LLM_MAX_TOKENS = 2048
LLM_NUM_CTX = 2048     # 上下文窗口：满足 RAG 场景即可，避免过大占用显存/内存
LLM_NUM_THREAD = 0     # 推理线程数：0 表示由 Ollama 自动按 CPU 核心分配

# 嵌入模型配置
EMBEDDING_MODEL = "nomic-embed-text"
EMBEDDING_DIM = 768

# ===================== 文档分块配置（调优后最优参数） =====================
CHUNK_SIZE = 500        # 最优分块大小：适配技术文档
CHUNK_OVERLAP = 50      # 重叠比例10%，兼顾上下文与去重
MIN_CHUNK_SIZE = 100

# ========== 兼容旧版本变量名（底层工具文件引用） ==========
DEFAULT_CHUNK_SIZE = CHUNK_SIZE
DEFAULT_CHUNK_OVERLAP = CHUNK_OVERLAP
DEFAULT_MIN_CHUNK_SIZE = MIN_CHUNK_SIZE

# ===================== RAG 检索配置（调优后最优参数） =====================
RAG_DEFAULT_COLLECTION = "default"
RAG_DEFAULT_MODE = "ensemble"
RAG_DEFAULT_TOP_K = 3

# 粗排召回数：扩大召回池，提升召回率
RAG_RECALL_TOP_K = 20

# 精排保留数：二阶段精排后保留给大模型的片段数
RAG_RERANK_TOP_N = 5

# 混合检索权重：向量0.7 : BM25 0.3，适配技术文档场景
RAG_HYBRID_WEIGHTS = [0.7, 0.3]

# RRF 融合参数
RRF_K = 60

# ===================== 功能开关 =====================
RAG_ENABLE_RERANK = True
RAG_ENABLE_REWRITE = True

# ===================== 性能缓存配置 =====================
ENABLE_RETRIEVE_CACHE = True    # 检索结果内存缓存开关（相同问题直接命中，跳过向量化计算）
RETRIEVE_CACHE_EXPIRE = 300     # 缓存过期时间（秒）

# 重排序模型说明（v1.3.0）
# 精排模型由 utils/rag_base.py 通过 HuggingFace 仓库名 "BAAI/bge-reranker-base" 加载，
# 原 RERANK_MODEL_PATH 配置项从未被代码引用，已移除，避免误以为模型需放在 ./models 下。
# 容器内复用宿主机缓存：挂载 ~/.cache/huggingface 并设置 HF_HUB_OFFLINE=1 即可离线加载。

# 精排输入截断长度：CPU 推理下 512 过长，256 与 512 在本项目语料上的 Top3 结果一致，耗时下降约 20%
RERANK_MAX_LENGTH = int(os.getenv("RERANK_MAX_LENGTH", "256"))

# 服务启动后在后台线程预热精排模型，避免首个问题额外承担约 10 秒的模型加载开销
WARMUP_ON_STARTUP = os.getenv("WARMUP_ON_STARTUP", "1") != "0"

# ===================== Agent 配置 =====================
AGENT_DEFAULT_MAX_STEPS = 5
AGENT_FORMAT_RETRY_TIMES = 2
