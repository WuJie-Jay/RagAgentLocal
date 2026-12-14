# 企业级智能知识库 Agent 系统

基于检索增强生成（RAG）与 ReAct 智能体框架的本地化企业知识库系统，全私有化部署，数据不出域，支持多格式文档解析、多路混合检索、二阶段精排、Agent 工具调用、可视化前端交互，开箱即用。

## ✨ 功能特性

- **全本地化部署**：基于 Ollama 本地大模型，所有数据与计算均在本地完成，保障企业数据安全
- **多格式文档支持**：支持 Markdown、TXT、PDF、Word DOCX 四种主流文档格式一键入库
- **高质量检索**：向量语义检索 + BM25 关键词检索 + RRF 融合 + BGE 二阶段精排，Top3 命中率达 100%
- **Agent 智能体**：自研 ReAct 思考框架，内置知识库问答、计算器、时间、知识库统计、集合查询等可插拔工具
- **可视化交互**：Streamlit 前端界面，支持知识库管理、流式对话、原文溯源，开箱即用
- **工程化后端**：FastAPI 标准化接口，统一响应格式，错误码体系，原生 SSE 流式输出
- **一键启动**：单命令启动前后端服务，无需复杂配置，快速落地

## 🛠 技术栈

| 层级       | 技术选型                                              |
| ---------- | ----------------------------------------------------- |
| 前端展示层 | Streamlit                                             |
| 接口层     | FastAPI + Uvicorn + SSE 流式协议                      |
| 业务核心层 | LangChain + 自研 ReAct Agent                          |
| 数据存储层 | ChromaDB 嵌入式向量库                                 |
| 模型层     | Ollama + Qwen2.5:7b + nomic-embed-text + BGE-Reranker |

## 📁 项目结构

```
RagAgentLocal/
├── app/                    # 前端界面层
│   └── streamlit_app.py    # Streamlit 可视化前端
├── api/                    # 后端接口层
│   ├── app.py              # FastAPI 主入口
│   └── error_codes.py      # 统一错误码定义
├── core/                   # 业务服务层
│   ├── rag_service.py      # RAG 问答服务
│   ├── agent_service.py    # Agent 智能体服务
│   └── document_service.py # 文档处理服务
├── utils/                  # 工具能力层
│   ├── rag_base.py         # RAG 底层原子能力
│   ├── document_loader.py  # 多格式文档解析
│   ├── text_cleaner.py     # 文本清洗流水线
│   └── text_splitter.py    # 语义分块器
├── config/                 # 配置层
│   ├── settings.py         # 全局配置
│   └── prompts.py          # 提示词模板
├── data/                   # 数据目录
│   ├── chroma_db/          # 向量库持久化
│   └── uploads/            # 上传文档目录
├── start.py                # 一键启动脚本
├── requirements.txt        # 依赖清单
└── README.md               # 项目说明
```



## 🚀 快速开始

### 1. 环境要求

- Python 3.10 ~ 3.12
- Windows / Linux / macOS
- 显存 ≥ 6GB（运行 7B 模型）
- 已安装 Ollama 服务

### 2. 安装依赖

```bash
# 进入项目根目录
cd RagAgentLocal

# 安装依赖
pip install -r requirements.txt
```

### 3. 准备大模型环境

```
# 启动 Ollama 服务
# 拉取大模型与嵌入模型
ollama pull qwen2.5:7b
ollama pull nomic-embed-text
```

### 4. 一键启动（本地方式）

```
python start.py
```

脚本会自动启动后端 API 服务与前端界面：

- 后端接口地址：[http://localhost:8001](http://localhost:8001/)
- 后端接口文档：http://localhost:8001/docs
- 前端界面地址：[http://localhost:8501](http://localhost:8501/)

### 5. Docker 部署（方式二）

前置条件：Docker Desktop 已启动、宿主机已装 Ollama 并拉好模型（推理仍由宿主机承担，容器只跑应用服务）。

```bash
# 首次：国内网络先拉基础镜像并打标签
docker pull docker.m.daocloud.io/library/python:3.10-slim
docker tag docker.m.daocloud.io/library/python:3.10-slim python:3.10-slim

# 构建并启动
docker compose up -d --build
```

启动后同样访问 http://localhost:8501 与 http://localhost:8001/docs。向量库数据通过 `./data` 挂载持久化，`docker compose down` 不会丢数据。

完整说明（配置项、运维命令、故障排查）见 [docs/Docker部署指南.md](docs/Docker部署指南.md)。

## 📖 使用说明

### 知识库管理

1. 在侧边栏「构建知识库」中填入文档本地路径与知识库名称
2. 点击「开始构建」，系统自动完成解析、清洗、分块、向量化全流程
3. 构建成功后列表自动刷新，可在下拉框切换不同知识库
4. 支持查看统计信息、删除知识库等管理操作

### 智能对话

- 固定 Agent 智能体模式，可自主判断是否调用知识库、计算器等工具
- 支持逐字流式打字效果，交互体验流畅
- 自动维护会话历史，支持多轮指代问答

### 原文溯源

每条回答下方可展开「查看参考资料」，展示对应原文片段与来源信息，答案可追溯、可验证，降低幻觉风险。

## 📊 效果说明

基于标准技术文档测试集的量化结果：

| 指标             | 纯向量检索 | 混合检索 + 精排 |
| :--------------- | :--------- | :-------------- |
| Top3 命中率      | 60%        | 100%            |
| 目标段落平均排名 | 第4.2名    | 第1.8名         |
| 召回率           | 85%        | 98%             |

## ⚠️ 注意事项

1. **模型性能**：回答速度取决于本地硬件性能，6GB 显存环境下 7B 模型单轮回答约 5-10 秒
2. **文档格式**：当前仅支持文本版 PDF，扫描版图片 PDF 需先进行 OCR 识别
3. **数据持久化**：向量库数据默认保存在 `data/chroma_db` 目录，删除该目录将清空所有知识库
4. **会话存储**：当前为内存版会话管理，服务重启后会话历史会清空
5. **生产建议**：MVP 版本适用于中小规模内部场景，高并发生产环境建议升级向量库与模型部署方案

