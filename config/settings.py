import os

# ========== 基础路径 ==========
BASE_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DATA_DIR = os.path.join(BASE_DIR, "data")
CHROMA_PERSIST_DIR = os.path.join(DATA_DIR, "chroma_db")
UPLOAD_DIR = os.path.join(DATA_DIR, "uploads")

# ========== 大模型配置 ==========
OLLAMA_BASE_URL = "http://localhost:11434"
LLM_MODEL = "qwen2.5:7b"
LLM_TEMPERATURE = 0.2
EMBEDDING_MODEL = "nomic-embed-text"

# ========== 文档处理配置 ==========
SUPPORTED_FILE_TYPES = [".md", ".txt", ".pdf", ".docx"]
DEFAULT_CHUNK_SIZE = 500
DEFAULT_CHUNK_OVERLAP = 50
ENABLE_TEXT_CLEAN = True
BATCH_MAX_FILES = 20
BATCH_FAIL_CONTINUE = True

# ========== RAG 核心配置 ==========
RAG_DEFAULT_COLLECTION = "default"
RAG_DEFAULT_TOP_K = 3          # 最终返回给大模型的片段数
RAG_RECALL_TOP_K = 20          # 粗排召回数量（精排前置）
RAG_RERANK_TOP_N = 5          # 精排后保留片段数
RAG_DEFAULT_MODE = "ensemble"  # vector / ensemble
RAG_ENABLE_RERANK = True       # 是否默认开启二阶段精排
RAG_ENABLE_REWRITE = False     # 单轮默认关闭查询改写，多轮手动开启
RAG_HYBRID_WEIGHTS = [0.8, 0.2]  # 向量检索权重 : BM25权重
RAG_MAX_HISTORY_ROUNDS = 3     # 查询改写保留的最大对话轮数

# ========== 服务配置 ==========
API_HOST = "0.0.0.0"
API_PORT = 8001
SESSION_MAX_HISTORY = 6
