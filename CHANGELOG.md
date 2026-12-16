# 更新日志

本项目遵循语义化版本：`主版本.次版本.修订号`。

## v1.4.0 — 文档与工程收口

**新增**

- 新增 `docs/验收清单.md`：11 项可复制命令与实测结果，覆盖建库、检索、问答、兜底、Agent、统计、持久化、删库
- 新增 `docs/README.md`：文档索引、阅读顺序与维护约定，避免文档散落无入口
- 新增 `.env.example`：5 个应用配置项与 2 个容器专用变量的取值说明
- 新增 `LICENSE`（MIT）

**改进**

- README 重写：补充 Mermaid 架构图、完整目录结构、环境变量表、设计取舍、已知限制与路线图；删除“开箱即用”等无法验证的表述，改为可复核的实测数据
- `docs/需求说明书.md` 与实现对齐：文档格式补 DOCX，内置工具由 3 个订正为 5 个
- `docs/API接口规范.md` 与路由对齐：补齐 `POST /api/kb/stats`、`GET /api/session/list`、`POST /api/session/clear`、`DELETE /api/session/delete` 共 4 个此前缺失的接口，接口总数订正为 15 个
- `docs/效果评估报告.md` 补齐检索侧对比数据与结论，生成侧标注为未量化并说明原因

**修复**

- 清理根目录遗留的临时构建日志

## v1.3.0 — 容器化与配置解耦

**新增**

- 新增 `Dockerfile`：统一镜像同时承载后端与前端，先装 CPU 版 torch 避免拉入 2GB+ 的 CUDA 依赖
- 新增 `docker-compose.yml`：`docker compose up -d --build` 一键起后端 8001 与前端 8501
- 新增 `.dockerignore`：排除 `data/`、`.git/`、缓存与模型目录，避免污染镜像
- 新增 `docs/Docker部署指南.md`：前置条件、镜像源、配置项、运维命令、故障排查

**改进**

- 所有环境相关配置支持环境变量覆盖：`OLLAMA_BASE_URL`、`API_BASE`、`DATA_DIR`、`CHROMA_PERSIST_DIR`、`UPLOAD_DIR`，本地默认值保持不变
- 容器内通过 `host.docker.internal` 回指宿主机 Ollama，推理与显存仍由宿主机承担
- 精排模型通过只读挂载 `~/.cache/huggingface` 复用宿主机缓存，配合 `HF_HUB_OFFLINE=1` 避免容器内联网下载
- 向量库通过 `./data` 挂卷持久化，`docker compose down` 不丢数据

**修复**

- `requirements.txt` 补充缺失的 `rank-bm25`：此前在干净环境安装后 BM25 检索会直接 ImportError
- 移除从未被代码引用的死配置 `RERANK_MODEL_PATH`，补充注释说明精排实际由 HF 仓库名加载
- 前端「后端未连接」提示改为显示真实 `API_BASE`，容器内不再误报端口 8001

## v1.2.0 — 性能优化

**改进**

- Chroma 客户端、向量库、BM25 检索器、LLM 实例全部改为全局单例复用，避免重复建连与重复建索引
- 新增检索结果内存缓存，默认 300 秒过期，入库与删库后自动失效
- 新增 `LLM_NUM_CTX`、`LLM_NUM_THREAD` 推理参数，限制上下文窗口、按 CPU 自动分配线程
- 构建知识库时复用已分块结果，去掉文档二次解析
- 关键节点增加全链路耗时打点

**优化**

- 提示词收敛，强制基于参考资料作答，降低幻觉
- Agent 输出格式规范化，提升工具调用稳定性

**说明**

- 与 v1.1.0 接口完全兼容，调用方无需改动
