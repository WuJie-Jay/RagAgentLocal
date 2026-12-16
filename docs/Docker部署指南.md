# Docker 部署指南

| 项目 | 内容 |
|---|---|
| 文档版本 | v1.4.0 |
| 适用平台 | Windows（Docker Desktop + WSL2）/ Linux（Docker Engine） |
| 验证环境 | Windows 11 + Docker Desktop，镜像实测 3.38GB |

## 1. 方案说明：容器化封的是什么

容器里只跑**应用服务**（FastAPI 后端 + Streamlit 前端），模型推理由宿主机 Ollama 承担，精排模型通过挂载宿主机缓存复用。

| 容器化解决的 | 容器化不解决的 |
|---|---|
| Python 依赖与环境一致性（同一镜像在任何机器行为一致） | 模型下载（`ollama pull` 仍需手工执行，约 5GB） |
| 一条命令拉起前后端与网络编排 | 显卡与显存（推理在宿主机，容器不碰 GPU） |
| 依赖缺失、路径错位、端口约定等部署类问题 | 知识库内容准备（需自备文档） |

因此"一键启动"指的是**服务层**一键启动，不是"拿到仓库就能直接问答"。这一点在评估部署收益时应先说清。

## 2. 前置条件

| 项目 | 要求 | 检查方式 |
|---|---|---|
| Docker Desktop | 4.x 及以上 | `docker --version` |
| Compose | v2 及以上（`docker compose` 子命令） | `docker compose version` |
| WSL2 | Windows 必需，状态 Running | `wsl -l -v` |
| Ollama | 宿主机已安装并运行 | `curl http://127.0.0.1:11434/api/tags` |
| 模型 | `qwen2.5:7b` 与 `nomic-embed-text` 已拉取 | `ollama list` |
| 精排模型缓存 | 宿主机 `~/.cache/huggingface` 下含 `models--BAAI--bge-reranker-base`（约 1.08GB） | 目录存在即可 |
| 显存 | ≥ 6GB（7B 模型 Q4 量化） | `nvidia-smi` |
| 磁盘 | ≥ 10GB（镜像 3.38GB + 构建缓存与数据卷） | — |

准备工作：

```bash
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
```

精排模型无需在容器内下载：首次在宿主机运行一次问答，`FlagEmbedding` 会把 `BAAI/bge-reranker-base` 拉到 `~/.cache/huggingface`，之后容器只读挂载该目录即可。

## 3. 首次准备：基础镜像

国内网络直连 Docker Hub 常超时（实测超 180 秒无进度），先走镜像源拉取再打本地标签：

```bash
docker pull docker.m.daocloud.io/library/python:3.10-slim
docker tag docker.m.daocloud.io/library/python:3.10-slim python:3.10-slim
```

`Dockerfile` 中的 `FROM python:3.10-slim` 会命中本地标签，无需修改文件。实测拉取耗时约 260 秒。

备选源实测结果：`docker.1panel.live` 返回 403，`dockerproxy.net` TLS 超时，两者均不可用。

## 4. 构建

```bash
# 推荐：构建并后台启动
docker compose up -d --build

# 或分两步
docker compose build
docker compose up -d
```

### 4.1 需要代理的网络

torch 轮子从 `download.pytorch.org` 拉取，国内直连常读超时。若本机有 HTTP 代理（示例为 7890 端口）：

```bash
docker build \
  --build-arg HTTPS_PROXY=http://host.docker.internal:7890 \
  --build-arg HTTP_PROXY=http://host.docker.internal:7890 \
  -t ragagentlocal:1.4.0 .
```

代理只对 torch 层生效——`Dockerfile` 在依赖层显式清空了代理变量，避免国内镜像走代理反而更慢。

### 4.2 依赖源选择

`Dockerfile` 通过 `PIP_INDEX_URL` 参数控制依赖源，默认官方 PyPI。同一网络下的实测对比：

| 源 | 实测速度 |
|---|---|
| `pypi.org`（默认） | 637 KB/s |
| `mirrors.aliyun.com/pypi` | 140 KB/s |

结论与常见经验相反：本项目依赖体积大且以官方轮子为主，走官方源反而更快。如你的网络环境相反，可覆盖：

```bash
docker build --build-arg PIP_INDEX_URL=https://mirrors.aliyun.com/pypi/simple -t ragagentlocal:1.4.0 .
```

### 4.3 一个容易踩的坑

torch 安装必须用 `--index-url <pytorch源> --extra-index-url https://pypi.org/simple`。只用 `--index-url` 会替换整个源，导致 `flit_core` 这类纯 Python 依赖拿不到，构建在 torch 层直接失败。

### 4.4 耗时

| 场景 | 实测 |
|---|---|
| 首次全量构建（基础镜像已缓存） | 约 10 分钟 |
| 只改业务代码后增量重建 | 约 2 秒 |
| 首次额外拉取基础镜像 | 增加约 4 分钟 |

## 5. 启动与验证

```bash
docker compose ps
```

预期：`ragagent-backend` 为 `Up ... (healthy)`，`ragagent-frontend` 为 `Up`。

```bash
curl http://127.0.0.1:8001/health
# {"code":200,"message":"success","data":{"status":"online","version":"1.4.0"}}
```

| 入口 | 地址 |
|---|---|
| 前端界面 | http://localhost:8501 |
| 接口文档 | http://localhost:8001/docs |
| 健康检查 | http://localhost:8001/health |

后端首次启动需要加载 torch 与精排模型，健康检查的 `start-period` 设为 90 秒，前 1 分钟内显示 `health: starting` 属正常。

## 6. 配置项

`docker-compose.yml` 中已内置以下环境变量，按需修改：

| 变量 | compose 中的值 | 说明 |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://host.docker.internal:11434` | 容器内回指宿主机 Ollama |
| `API_BASE` | `http://backend:8001` | 前端通过 compose 服务名访问后端 |
| `HF_HUB_OFFLINE` | `1` | 禁止联网下载模型 |
| `TRANSFORMERS_OFFLINE` | `1` | 同上，作用于 transformers |
| `ENABLE_RETRIEVE_CACHE` | `true` | 检索结果内存缓存（300 秒过期） |
| `HF_CACHE_DIR` | `C:/Users/<用户名>/.cache/huggingface` | 宿主机模型缓存路径，仅 compose 插值使用 |

修改缓存路径：在项目根目录创建 `.env`（已被 `.gitignore` 忽略）：

```
HF_CACHE_DIR=D:/models/hf-cache
```

## 7. 数据持久化

`./data` 挂载到容器 `/app/data`，向量库落在宿主机 `data/chroma_db`：

```bash
docker compose down     # 停服并删除容器与网络，数据保留
docker compose up -d    # 重新启动，知识库仍在
```

只有删除 `data/chroma_db` 才会真正清空知识库。镜像更新不影响数据卷。

## 8. 常用运维命令

```bash
docker compose logs -f backend        # 跟踪后端日志（排查第一入口）
docker compose logs --tail=100 frontend
docker compose restart backend       # 只重启后端，不动前端
docker stats                         # 容器 CPU / 内存占用
docker compose down                  # 停服（保留数据与镜像）
docker compose down --rmi local      # 停服并删除本项目镜像
docker image prune -f                # 清理悬空镜像，释放构建缓存占用的磁盘
```

## 9. 故障排查

| 现象 | 原因 | 解决 |
|---|---|---|
| `failed to connect to the docker API ... npipe` | Docker Desktop 未启动 | 启动 Docker Desktop，等托盘图标变绿 |
| `docker pull` 卡住无进度 | Docker Hub 直连被阻断 | 用第 3 节的 daocloud 源拉取后打标签 |
| 构建报 `Could not find a version that satisfies flit_core` | torch 层只用 `--index-url`，替换了整个源 | 改用 `--index-url` + `--extra-index-url` |
| 构建时 pip `Read timed out` | 依赖下载网络抖动 | 配 `--build-arg HTTPS_PROXY`；已分层，重试会从失败层继续 |
| 构建卡在 requirements 层很久 | 选了慢源，不是卡死 | 用 `--progress=plain` 看实时日志；换源重试 |
| 后端报连接 11434 失败 | 容器内 `localhost` 指向容器自身 | 用 `host.docker.internal`；Linux 需 `extra_hosts` |
| Linux 下容器访问不到 Ollama | Ollama 只监听 `0.0.0.0` 以外的回环地址 | 设 `OLLAMA_HOST=0.0.0.0` 后重启 Ollama（Windows Docker Desktop 实测会转发宿主机回环端口，无需改动） |
| 精排时报模型下载失败 | 容器内无缓存且已禁用联网 | 确认 `HF_CACHE_DIR` 下存在 `models--BAAI--bge-reranker-base` |
| 前端容器一直 unhealthy | 镜像内置健康检查打的是 8001，前端容器内无后端 | compose 中前端已设 `healthcheck: disable: true` |
| 前端页面空白或连不上后端 | Streamlit 未监听 `0.0.0.0` | 确认启动命令带 `--server.address 0.0.0.0` |
| 检索报 `ModuleNotFoundError: rank_bm25` | 旧版 requirements 未声明该依赖 | 已在 v1.3.0 补齐，重建镜像即可 |
| 镜像体积 5GB+ | torch 装成了 CUDA 版 | 保持 Dockerfile 中 CPU 版 torch 的 `--index-url` |

## 10. 镜像体积与耗时（实测）

| 层 | 占用 |
|---|---|
| `python:3.10-slim` 基础镜像 | 186MB |
| 系统依赖（build-essential、curl） | 约 351MB |
| CPU 版 torch | 875MB |
| 其余 Python 依赖（chromadb / streamlit / langchain / FlagEmbedding / transformers） | 1.29GB |
| 业务代码 | < 1MB |
| **镜像合计** | **3.38GB** |

体积主要来自 `FlagEmbedding` 带入的 transformers / datasets / sentence-transformers 一整套，而不是精排模型本身。精排模型（1.08GB）**不进镜像**，通过挂载宿主机缓存复用，这是体积控制的关键。

## 11. 已知限制

1. **镜像标签随版本走**：`docker-compose.yml` 中 `image: ragagentlocal:1.4.0`，升级版本后第一次 `up` 会触发重建；如需复用旧镜像可手工 `docker tag` 到新标签。
2. **容器内不跑 GPU 推理**：Windows 容器 GPU 直通链路更长、失败面更大，且 6GB 显存只够一份模型，因此推理固定在宿主机。
3. **精排模型依赖宿主机缓存**：换机器或清理了 HF 缓存后，需要先在宿主机跑一次问答把模型拉下来。
4. **数据卷不含模型**：`./data` 只保存向量库与上传目录，模型与缓存都在宿主机，备份时需分别处理。
