"""
全局统一错误码定义
前后端联调基准，所有错误通过 code 字段识别
"""

# ========== 成功 ==========
SUCCESS = 200
SUCCESS_MSG = "success"

# ========== 客户端错误 4xxxx ==========
PARAM_ERROR = 40001
PARAM_ERROR_MSG = "参数错误"

RESOURCE_NOT_FOUND = 40401
RESOURCE_NOT_FOUND_MSG = "资源不存在"

FORMAT_ERROR = 40002
FORMAT_ERROR_MSG = "格式错误"

# ========== 服务端错误 5xxxx ==========
SYSTEM_ERROR = 50000
SYSTEM_ERROR_MSG = "系统内部错误"

MODEL_CONNECT_ERROR = 50001
MODEL_CONNECT_ERROR_MSG = "大模型服务连接失败，请检查 Ollama 服务是否启动"

VECTOR_DB_ERROR = 50002
VECTOR_DB_ERROR_MSG = "向量库操作失败"

FILE_ERROR = 50003
FILE_ERROR_MSG = "文件处理失败"
