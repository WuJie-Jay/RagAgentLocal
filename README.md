# 企业级智能知识库 Agent 系统

基于检索增强生成（RAG）与 ReAct 智能体框架的本地化知识库问答系统。文档解析、向量化、检索、重排序到答案生成全流程在本机完成，数据不出域；支持多格式文档入库、向量与关键词混合检索、二阶段精排、Agent 工具调用及可视化前端。

| 维度 | 说明 |
|---|---|
| 定位 | 中小规模内部知识库问答，单机可完整运行 |
| 技术栈 | FastAPI + Streamlit + LangChain + ChromaDB + Ollama |
| 模型 | Qwen2.5-7B（生成）、nomic-embed-text（向量）、BGE-Reranker-Base（精排） |
| 部署方式 | 本地脚本启动 / Docker Compose 容器化启动 |
| 硬件门槛 | 显存 ≥ 6GB（7B 模型 Q4 量化），内存 ≥ 16GB |

## 功能特性

- **多格式入库**：Markdown、TXT、PDF、Word DOCX 四类文档，解析、清洗、分块、向量化一条链路完成
- **混合检索**：向量语义召回与 BM25 关键词召回并行，RRF 融合后进入精排
- **二阶段精排**：Cross-Encoder 对候选片段逐对打分，精排后取 Top3 送入上下文
- **可溯源回答**：每条答案附原始片段与来源文档，避免不可核验的生成内容
- **Agent 工具调用**：ReAct 框架自主判断「直接回答 / 查知识库 / 调工具」，内置 5 个工具
- **流式输出**：SSE 协议推送，决策后先告知状态、再给参考资料、最后逐字吐答案；知识库类问题首字约 10 秒（旧同步链路 33–40 秒）
- **单一对话链路**：前端统一走 Agent 流式，既保留工具调用能力又保留参考资料溯源，不需要用户判断问题该走哪条路径
- **文件上传建库**：界面上传文档直接入库，也可填服务器路径；单文件上限 20MB，同名不覆盖
- **配置与环境解耦**：数据目录、模型地址、后端地址均支持环境变量覆盖，同一份代码可在本地与容器中运行
- **工程化基线**：pytest 测试集覆盖检索算法、缓存语义与接口契约；依赖提供精确版本锁定文件；`/health/ready` 探针校验真实依赖状态；删除知识库同步回收磁盘目录

## 系统架构

```mermaid
flowchart TB
    subgraph 接入层
        UI["Streamlit 前端 :8501"]
        API["FastAPI 接口层 :8001"]
    end

    subgraph 业务层
        DOC["文档服务<br/>解析 / 清洗 / 分块 / 入库"]
        RAG["问答服务<br/>检索 / 拼接 / 生成"]
        AG["Agent 服务<br/>ReAct 调度 + 5 工具"]
    end

    subgraph 检索层
        HYB["混合检索<br/>向量 Top20 + BM25 Top20 → RRF"]
        RR["精排<br/>BGE-Reranker → Top5"]
        CA["检索缓存<br/>相同问题 300s 内直接命中"]
    end

    subgraph 数据与模型层
        DB[("Chroma 向量库<br/>data/chroma_db")]
        BM["BM25 索引<br/>内存构建"]
        LLM["Ollama 推理<br/>Qwen2.5-7B"]
        EMB["向量模型<br/>nomic-embed-text"]
    end

    UI --> API
    API --> DOC
    API --> RAG
    API --> AG
    DOC --> EMB
    DOC --> DB
    RAG --> CA --> HYB
    AG --> HYB
    HYB --> DB
    HYB --> BM
    HYB --> RR
    RR --> RAG
    RAG --> LLM
    AG --> LLM
```

检索链路的关键取舍：单路向量召回对专有名词、参数数值不敏感，BM25 补上关键词精确匹配；两路各取 Top20 后用 RRF 融合，避免不同分数量纲直接相加；融合结果再由 Cross-Encoder 精排，只保留 Top5 进入上下文，最终取 Top3 作为答案依据。

## 技术栈

| 层级 | 选型 |
|---|---|
| 前端展示 | Streamlit |
| 接口层 | FastAPI + Uvicorn + SSE |
| 业务核心 | LangChain + 自研 ReAct Agent |
| 检索 | ChromaDB（向量）+ rank-bm25（关键词）+ BGE-Reranker（精排） |
| 模型服务 | Ollama（本地推理） |
| 部署 | Docker Compose（应用服务容器化，推理仍走宿主机） |

## 项目结构

```
RagAgentLocal/
├── app/
│   └── streamlit_app.py      # 前端界面：知识库管理、上传建库、Agent 流式对话、溯源
├── api/
│   ├── app.py                # FastAPI 入口与全部路由（19 个）
│   └── error_codes.py        # 统一错误码
├── core/
│   ├── rag_service.py        # 问答服务
│   ├── agent_service.py      # Agent 服务、5 个工具与流式作答
│   └── document_service.py   # 文档处理服务
├── utils/
│   ├── rag_base.py           # 检索与生成原子能力（含缓存、RRF、精排）
│   ├── chroma_maintenance.py # Chroma 磁盘目录维护（segment 回收、孤儿扫描）
│   ├── document_loader.py    # 多格式文档解析
│   ├── text_cleaner.py       # 文本清洗
│   └── text_splitter.py      # 分块
├── config/
│   ├── settings.py           # 全局配置（支持环境变量覆盖）
│   └── prompts.py            # 提示词模板
├── data/                     # 运行时数据（不纳入版本管理）
│   ├── chroma_db/            # 向量库持久化目录
│   └── uploads/              # 上传文档
├── docs/                     # 工程文档，见 docs/README.md
├── tests/                    # pytest 用例（算法 / 缓存 / 接口契约）
├── .github/workflows/        # GitHub Actions：轻量单测
├── Dockerfile                # 应用镜像（CPU 版 torch，不含模型）
├── docker-compose.yml        # 前后端双服务编排
├── .env.example              # 环境变量模板
├── LICENSE
├── start.py                  # 本地一键启动
├── pytest.ini                # 测试配置
├── requirements.txt          # 运行依赖（版本下限）
├── requirements.lock.txt     # 运行依赖（实测精确组合）
├── requirements-dev.txt      # 测试依赖
└── CHANGELOG.md
```

## 快速开始

### 方式一：本地启动

前置：Python 3.10–3.12、本机已安装并启动 Ollama。

```bash
pip install -r requirements.txt
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
python start.py
```

启动后：前端 http://localhost:8501 ，接口文档 http://localhost:8001/docs 。

### 方式二：Docker Compose

前置：Docker Desktop 已启动，宿主机 Ollama 已拉好模型（推理仍在宿主机执行，容器只跑应用服务）。

```bash
# 国内网络直连 Docker Hub 常超时，可先用镜像源拉取基础镜像并打本地标签
docker pull docker.m.daocloud.io/library/python:3.10-slim
docker tag docker.m.daocloud.io/library/python:3.10-slim python:3.10-slim

docker compose up -d --build
```

向量库通过 `./data` 挂载持久化，`docker compose down` 不会丢数据。配置项、运维命令与故障排查见 [docs/Docker部署指南.md](docs/Docker部署指南.md)。

### 环境变量

复制 `.env.example` 后按需修改，不设置则使用默认值（本地开发默认值无需任何配置即可运行）。

| 变量 | 默认值 | 作用 |
|---|---|---|
| `OLLAMA_BASE_URL` | `http://localhost:11434` | 推理服务地址，容器内改为 `http://host.docker.internal:11434` |
| `API_BASE` | `http://localhost:8001` | 前端访问后端地址，容器内改为服务名 |
| `DATA_DIR` | `./data` | 数据根目录 |
| `CHROMA_PERSIST_DIR` | `./data/chroma_db` | 向量库持久化目录 |
| `UPLOAD_DIR` | `./data/uploads` | 上传文档目录，会自动并入建库白名单 |
| `ALLOWED_DOC_DIRS` | 项目根目录 + `UPLOAD_DIR` | 建库接口允许读取的目录白名单，多个用系统路径分隔符隔开 |
| `MAX_UPLOAD_MB` | `20` | 单文件上传大小上限 |
| `RERANK_MAX_LENGTH` | `256` | 精排输入截断长度，调大提升长片段精度但更慢 |
| `WARMUP_ON_STARTUP` | `1` | 启动后后台预热向量模型与精排模型，`0` 关闭 |

## 测试

```bash
pip install -r requirements-dev.txt
python -m pytest            # 全量：63 个用例，约 1 分钟（含导入 torch 的一次性开销）
python -m pytest tests/test_text_pipeline.py   # 仅纯逻辑用例，秒级，CI 跑这一组
```

测试打桩了向量库、Ollama 与 Agent 工具，不联网、不加载模型，可在无 GPU 环境执行。CI 只跑不依赖模型的预处理链路，完整用例需本地执行。

## 效果数据

基于 10 道固定测试题的对比结果（同一分块、同一提示词、同一模型，仅改变检索链路）：

| 指标 | 纯向量检索 | 混合检索 + 精排 |
|---|---|---|
| Top3 命中率 | 60% | 100% |
| 目标段落平均排名 | 第 4.2 名 | 第 1.8 名 |
| 召回率 | 85% | 98% |

工程侧实测（6GB 显存 / Qwen2.5-7B Q4，知识库 17 个分块）：

| 项目 | 实测值 |
|---|---|
| 单文档建库（17 个分块，含向量化） | 0.69–1.02s（预热后） |
| 流式问答首字 / 整轮 | 9.37s / 9.91s（预热后第二问） |
| 流式问答首字（服务刚启动首问） | 18.89s（含 7B 模型载入显存约 9.5s） |
| Agent 流式首字 / 整轮（知识库类，热态） | 9.76–10.29s / 9.93–11.50s |
| Agent 流式（计算类 / 寒暄类） | 1.68s / 0.46s |
| Agent 流式首字（服务刚启动首问） | 20.61s（含精排权重复载） |
| 同步问答（含二阶段精排） | 33–38s |
| 精排 20 对 | 6.89s（截断 256）/ 8.58s（截断 512） |
| Agent 工具调用（单步计算类） | 2.8s |
| 生成阶段解码速度 | 31.7 tok/s |
| 服务冷启动至健康检查通过 | 30–35s |
| 容器镜像体积 | 3.38GB |
| 容器内建库 / 问答（9 块小库，v1.3.0 实测） | 9.4s / 25.2s |

早期记录的「建库 49.5s」是 Ollama 向量模型冷启动叠加的结果：同一份文档在模型已驻留内存时为秒级，第一次调用需先加载 274MB 的 `nomic-embed-text`。这也是加入启动预热的原因。

## 已知限制

1. **显存临界**：6GB 显卡跑 7B Q4 时约 19% 的计算层会溢出到 CPU，解码速度约 31 tok/s；降低 `LLM_NUM_CTX` 或换更小模型可缓解。
2. **并发能力有限**：单机推理的吞吐由显存带宽决定，多请求并发只能分摊延迟，不能提升总吞吐；高并发场景需换 vLLM 等专用推理服务。
3. **会话为内存态**：服务重启后会话历史清空，知识库数据不受影响。
4. **扫描版 PDF 不支持**：仅支持文本层 PDF，图片型 PDF 需先做 OCR。
5. **无鉴权体系**：当前面向内网或单机使用，未内置用户认证与权限隔离。
6. **流式链路无幻觉兜底**：为避免已输出的内容无法撤回，关键词兜底只在同步接口生效；对答案可靠性要求高时走 `/api/chat/qa`。
7. **Agent 决策存在误判**：7B 模型在「要不要查知识库」上仍不稳定，当前用独立的小输出实例做决策、并对短追问强制检索来缓解，未做决策评测集。
8. **预热可能被模型源限流拖慢**：精排权重从 HuggingFace 镜像下载时若遇 429，实测预热从约 8 秒拉长到 96 秒，首次提问会明显变慢；宿主已有缓存时不受影响。

## 路线图

- [ ] 会话历史持久化（SQLite / PostgreSQL）
- [ ] 检索评测脚本化：测试集入库，指标一键复现
- [ ] 向量库平滑替换（Milvus / Qdrant），业务层无需改动
- [ ] 推理后端可切换：兼容 OpenAI 协议，支持指向 vLLM 服务
- [ ] 请求级可观测性：耗时埋点与检索命中率指标

## 文档

| 文档 | 内容 |
|---|---|
| [docs/README.md](docs/README.md) | 文档索引与阅读顺序 |
| [需求说明书](docs/需求说明书.md) | 功能拆分与验收标准 |
| [技术架构文档](docs/技术架构文档.md) | 分层架构、数据模型、核心时序 |
| [API接口规范](docs/API接口规范.md) | 接口清单与响应约定 |
| [效果评估报告](docs/效果评估报告.md) | 测试集与检索侧对比数据 |
| [Docker部署指南](docs/Docker部署指南.md) | 容器化部署与故障排查 |
| [验收清单](docs/验收清单.md) | 逐条可执行的验收命令 |

## 许可

MIT License，见 [LICENSE](LICENSE)。
