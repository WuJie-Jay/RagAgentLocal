# ==========================================================
# 企业级智能知识库 Agent 系统 —— 统一镜像（后端 + 前端共用）
# 说明：前后端依赖完全一致，只用一个镜像、两个启动命令，
#      避免把 3GB 依赖装两遍。构建产物实测约 3.38GB（见 docs/Docker部署指南.md）。
# ==========================================================
FROM python:3.10-slim

# Python 运行行为 + 时区
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    TZ=Asia/Shanghai \
    HF_HOME=/root/.cache/huggingface

WORKDIR /app

# curl 用于健康检查；build-essential 供少数无预编译轮子的依赖使用
RUN apt-get update \
    && apt-get install -y --no-install-recommends build-essential curl \
    && rm -rf /var/lib/apt/lists/*

# [关键] 先装 CPU 版 torch：默认 pip 装的是 CUDA 版，
# 会额外拖进 2GB+ 的 nvidia 依赖，本项目在容器内不跑 GPU 推理（推理交给宿主机 Ollama）
# 注意：必须用 --extra-index-url，只用 --index-url 会拿不到 PyPI 上的纯 Python 依赖（如 flit_core）
ARG TORCH_INDEX_URL=https://download.pytorch.org/whl/cpu
RUN pip install --timeout 60 --retries 5 \
        --index-url ${TORCH_INDEX_URL} --extra-index-url https://pypi.org/simple torch

# 依赖层单独一层：只改代码不会触发重装依赖
# PIP_INDEX_URL 可覆盖：默认官方源在本项目依赖场景下实测比国内镜像更快
# （实测 pypi.org 637 KB/s vs mirrors.aliyun.com 140 KB/s），如你的网络相反可覆盖为国内源
# 注意：此层显式清空代理变量，避免国内镜像走代理反而变慢/超时（构建 torch 时才会用到代理）
ARG PIP_INDEX_URL=https://pypi.org/simple
COPY requirements.txt .
RUN HTTPS_PROXY="" HTTP_PROXY="" https_proxy="" http_proxy="" \
    pip install --timeout 60 --retries 5 -i ${PIP_INDEX_URL} -r requirements.txt

# 业务代码
COPY . .

EXPOSE 8001 8501

# 默认启动后端；前端在 compose 中覆盖 command
CMD ["uvicorn", "api.app:app", "--host", "0.0.0.0", "--port", "8001"]

# 健康检查（compose 中统一使用该检查，前端不重复检查）
HEALTHCHECK --interval=30s --timeout=5s --start-period=90s --retries=3 \
    CMD curl -fsS http://127.0.0.1:8001/health || exit 1
