"""
全局配置文件
v1.1.0 效果优化版：调优后默认参数
"""
import os

# ===================== 路径配置 =====================
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
CHROMA_PERSIST_DIR = os.path.join(DATA_DIR, "chroma_db")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")

# ===================== 大模型配置 =====================
OLLAMA_BASE_URL = "http://localhost:11434"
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

# 重排序模型本地路径
RERANK_MODEL_PATH = os.path.join(BASE_DIR, "models", "bge-reranker-base")

# ===================== Agent 配置 =====================
AGENT_DEFAULT_MAX_STEPS = 5
AGENT_FORMAT_RETRY_TIMES = 2
