# 更新日志

本项目遵循语义化版本：`主版本.次版本.修订号`。

## 未发布 — 质量基线

**新增**

- 新增 `tests/`：39 个 pytest 用例，覆盖文本清洗与分块、RRF 融合与检索缓存生命周期、16 个路由中的主链契约、异常分类；涉及向量库 / Ollama / Agent 的用例统一打桩，不联网、不加载模型
- 新增 `pytest.ini`（`testpaths` / `pythonpath`）与 `requirements-dev.txt`（pytest、pytest-cov、httpx）
- 新增 `.github/workflows/tests.yml`：CI 只跑不依赖模型权重的预处理链路用例，完整用例集需本地执行
- 新增 `GET /health/ready`：探测 Ollama 的 `/api/tags` 与 Chroma 持久化目录，未就绪返回 HTTP 503 并带业务码 `50001` / `50002`
- 新增 `requirements.lock.txt`：由实测环境 `pip freeze` 生成的 153 个包精确组合，剔除测试专用包，用于复现已验证版本
- 新增配置项 `ALLOWED_DOC_DIRS`（默认项目根目录 + `UPLOAD_DIR`）与 `ALLOWED_DOC_EXTENSIONS`

**改进**

- `POST /api/kb/build` 增加路径白名单校验：白名单外的路径、软链接越界、跨盘符路径、非受支持扩展名一律返回 `40001`，此前可读取服务器任意路径的文档
- 全局异常处理的错误码识别由「异常文本包含 connection」改为「按具体异常类型捕获」（`requests.ConnectionError` / `requests.Timeout` / `httpx.ConnectError` 等），文本匹配降级为兜底；抽出 `classify_exception` 便于单测
- `.env.example` 补充 `ALLOWED_DOC_DIRS` 说明与跨平台写法示例

**破坏性变更**

- 建库接口不再接受白名单外的绝对路径。若库文件位于项目目录之外，需通过 `ALLOWED_DOC_DIRS` 显式授权，否则调用会返回 `40001`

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
- docs 全套按代码复核重写：订正错误码体系（原写 HTTP 404/500，实为 5 位业务码）、前端建库方式（填服务器路径而非文件上传）、分块参数不可通过接口配置、SSE 接口已实现但前端未接入、镜像体积与依赖源实测结论

**修复**

- 清理根目录遗留的临时构建日志
- `docker-compose.yml` 镜像标签由 `1.3.0` 更新为 `1.4.0`，与版本号及部署文档保持一致
- 前端底部版本号显示由 `v1.2.0` 更新为 `v1.4.0`
- `start.py` 等待后端就绪的超时由 30 秒放宽到 120 秒：首次启动需加载 torch 与精排模型，实测 30–35 秒，原值会导致启动脚本误判超时
- `Dockerfile` 注释与实际不符处订正（镜像体积、依赖源推荐）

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
