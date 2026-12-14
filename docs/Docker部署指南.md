# Docker 部署指南（v1.3.0）

从零到跑通容器化部署的完整步骤。适用于 Windows（Docker Desktop）/ Linux。

## 一、前置条件

| 项目 | 要求 | 检查方式 |
|---|---|---|
| Docker | Docker Desktop 4.x+ / Docker Engine 24+ | `docker --version` |
| Compose | v2 及以上 | `docker compose version` |
| WSL2 | Windows 必需 | `wsl -l -v`，状态应为 Running |
| Ollama | 宿主机本地安装并已拉模型 | `ollama list` |
| 显存 | ≥ 6GB（7B 模型） | 任务管理器 → 性能 → GPU |
| 磁盘 | 预留 5GB（镜像约 1.7GB） | — |

模型需提前在宿主机准备好：

```bash
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
```

> Ollama 不放进容器：宿主机已有模型与 GPU，容器内再跑一份会重复占显存。

## 二、首次准备：基础镜像

国内网络直连 Docker Hub 常超时，建议走镜像源拉取后本地打标签：

```bash
docker pull docker.m.daocloud.io/library/python:3.10-slim
docker tag docker.m.daocloud.io/library/python:3.10-slim python:3.10-slim
```

`Dockerfile` 中的 `FROM python:3.10-slim` 会自动命中本地这个标签，无需改动。

## 三、构建与启动

```bash
# 构建镜像（首次约 5-10 分钟，主要耗时在 torch 与依赖下载）
docker compose build

# 启动
docker compose up -d

# 查看状态
docker compose ps
```

预期：`ragagent-backend` 状态为 `running (healthy)`，`ragagent-frontend` 为 `running`。

访问地址：

- 前端界面：http://localhost:8501
- 后端接口文档：http://localhost:8001/docs
- 健康检查：http://localhost:8001/health

## 四、配置项

所有环境相关配置都通过环境变量注入，集中在 `docker-compose.yml`：

| 变量 | 默认值 | 说明 |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | 容器内回指宿主机 Ollama |
| `API_BASE` | `http://backend:8001` | 前端访问后端（compose 内部网络） |
| `HF_HUB_OFFLINE` | `1` | 禁止联网下载模型，只用挂载缓存 |
| `ENABLE_RETRIEVE_CACHE` | `true` | 检索结果内存缓存开关 |
| `HF_CACHE_DIR` | `C:/Users/<用户名>/.cache/huggingface` | 宿主机模型缓存路径 |

修改模型缓存路径：在项目根目录建 `.env`：

```
HF_CACHE_DIR=D:/models/hf-cache
```

## 五、数据持久化

`./data` 挂载到容器 `/app/data`，向量库落在宿主机 `data/chroma_db`：

```bash
docker compose down      # 停服，数据保留
docker compose up -d     # 重启，知识库仍在
```

只有 `rm -rf data/chroma_db` 才会真正清空知识库。

## 六、常用运维命令

```bash
docker compose logs -f backend    # 跟踪后端日志（排查第一入口）
docker compose logs --tail=100 frontend
docker stats                      # 查看容器 CPU / 内存占用
docker compose restart backend    # 只重启后端
docker compose down               # 停服（保留数据）
docker compose down --rmi local   # 停服并删除本项目镜像
```

## 七、常见问题

| 现象 | 原因 | 解决 |
|---|---|---|
| `failed to connect to the docker API ... npipe` | Docker Desktop 未启动 | 启动 Docker Desktop，等托盘图标变绿 |
| `docker pull` 卡住无进度 | Docker Hub 直连被阻断 | 用第二节的 daocloud 镜像源拉取后打标签 |
| 构建时 `Read timed out`（pip） | PyPI 网络不稳 | 重试 `docker compose build`；已配置分层缓存，会从失败层继续 |
| 前端页面空白 / 一直转圈 | Streamlit 未监听 `0.0.0.0` | 确认启动命令带 `--server.address 0.0.0.0` |
| 后端连不上 Ollama | 容器内 `localhost` 指向容器自身 | 用 `host.docker.internal`，Linux 需 `extra_hosts` |
| 对话报 `Connection refused` 到 11434 | Ollama 未监听或 Linux 下未对外开放 | Windows Docker Desktop 实测会转发宿主机 `127.0.0.1:11434`，无需改动；Linux 需设 `OLLAMA_HOST=0.0.0.0` 后重启 Ollama |
| 精排时报模型下载失败 | 容器内无缓存且禁用了联网 | 确认 `HF_CACHE_DIR` 指向的目录存在且含 `models--BAAI--bge-reranker-base` |
| 前端容器显示 unhealthy | 镜像内置健康检查针对 8001 | compose 中已对前端 `healthcheck: disable: true` |
| 构建报 `rank_bm25` 缺失 | 旧版 requirements 未声明 | 已在 v1.3.0 补齐 `rank-bm25` |
| 构建后镜像 5GB+ | torch 装成了 CUDA 版 | 保持 Dockerfile 中先装 `--index-url .../whl/cpu` 的 CPU 版 torch |

## 八、镜像体积说明（实测）

| 层 | 实测占用 |
|---|---|
| python:3.10-slim 基础镜像 | 186MB |
| 系统依赖（build-essential、curl） | 约 351MB |
| CPU 版 torch | 875MB |
| 其余 Python 依赖（chromadb / streamlit / langchain / FlagEmbedding / transformers） | 1.29GB |
| 业务代码 | < 1MB |
| **镜像合计（`docker images` 显示）** | **3.38GB** |

体积主要来自 `FlagEmbedding` 带进的 transformers / datasets / sentence-transformers 一整套，不是精排模型本身。

精排模型（1.08GB）**不进镜像**，通过挂载宿主机 HF 缓存复用，这是体积控制的关键。

构建耗时实测（本机，已缓存基础镜像）：

- 首次全量构建：约 10 分钟（主要耗时在依赖下载）
- 只改代码后增量重建：约 2 秒（依赖层命中缓存）
