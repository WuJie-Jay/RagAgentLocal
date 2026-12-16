# 更新日志

本项目遵循语义化版本：`主版本.次版本.修订号`。

## v1.5.0 — 流式问答、上传通道与磁盘一致性

**新增**

- 新增 `POST /api/kb/upload`：Multipart 上传文件后直接建库，落盘 `UPLOAD_DIR` 并复用现有建库链路；文件名取 `basename` 防目录穿越，扩展名白名单、空文件与 `MAX_UPLOAD_MB`（默认 20MB）校验，同名文件追加时间戳不覆盖
- 新增 `POST /api/kb/cleanup`：扫描 `data/chroma_db` 下无集合引用的 segment 目录并回收，用于清理历史残留
- 新增 `utils/chroma_maintenance.py`：segment id 查询、孤儿目录扫描、Chroma 共享句柄释放、带退避重试的目录删除
- 新增 `GET /health/ready`：探测 Ollama 的 `/api/tags` 与 Chroma 持久化目录，未就绪返回 HTTP 503 并带业务码 `50001` / `50002`
- 新增 `tests/`：63 个 pytest 用例，覆盖文本清洗与分块、RRF 融合与检索缓存、接口主链契约（含上传、删库、清理、流式）、Agent 决策解析、磁盘维护；涉及向量库 / Ollama / Agent 的用例统一打桩，不联网、不加载模型
- 新增 `pytest.ini`（`testpaths` / `pythonpath`）、`requirements-dev.txt`、`.github/workflows/tests.yml`：CI 只跑不依赖模型权重的预处理链路用例
- 新增 `requirements.lock.txt`：由实测环境 `pip freeze` 生成的 153 个包精确组合，剔除测试专用包
- 新增配置项 `ALLOWED_DOC_DIRS`、`ALLOWED_DOC_EXTENSIONS`、`MAX_UPLOAD_MB`、`RERANK_MAX_LENGTH`、`WARMUP_ON_STARTUP`

**改进**

- 新增 `POST /api/agent/chat/stream`：Agent 对话流式接口，先推 `status`、再推工具检索到的 `contexts`、随后逐 token 推 `content`，结束推 `done`；决策阶段用独立的小输出模型实例（`num_predict=64`、`temperature=0`），只有最终作答走流式生成
- Agent 追问兜底：会话历史非空且问题很短（≤24 字、含指代词）时先强制检索一次，避免 7B 把追问判成「不需要查知识库」后用自身知识编造；同一 `tool:params` 重复出现即终止，防止原地打转
- 流式问答接通前端：`/api/chat/stream` 改为事件流，首帧推 `contexts`、随后推 `delta`，响应头带 `Cache-Control: no-cache` 与 `X-Accel-Buffering: no`；前端用 `requests` 流式读取边收边渲染，并显示上一轮耗时
- `rag_service` 抽出 `_prepare_context()`，同步问答、流式字符串、流式事件流共用同一段检索与精排逻辑，避免三条路径参数漂移
- 前端「构建知识库」改为「上传文件 / 服务器路径」两种方式
- 前端对话链路合并为 Agent 流式：移除侧栏「回答模式」切换，统一由 Agent 决策（查知识库 / 计算器 / 时间等），工具检索到的片段回传用于展示参考资料，Agent 模式同时具备溯源能力；同步 `/api/agent/chat` 与 `/api/chat/stream` 保留为开放能力
- 建库、上传、删除改为「先置进行中状态并刷新、再发请求」两段式：执行期间相关按钮与库选择进入禁用态，重复点击不会产生第二个请求；删除目标已不存在时按幂等处理（`40401` 视为成功）
- `agent_service` 决策解析失败一律回落为「不调工具」，避免格式错误触发重试死循环；工具返回长度做上限控制
- 删除知识库时同步回收磁盘目录：记录 segment id → 失效向量库与检索缓存 → 删集合 → 释放 Chroma 共享句柄 → `gc` → 删目录（5 次重试、递增退避）→ 全量扫描孤儿目录；删除失败降级为日志，接口语义不受影响
- RRF 融合去重键由 `page_content` 改为「`source` + 内容」，内容相同但来源不同的片段各自保留，溯源不再丢失来源
- 精排输入截断由 512 调整为 256 且可配置：20 对打分从 8.58 秒降到 6.89 秒，5 个问题 Top3 命中与 512 完全一致；`use_fp16` 仅在 CUDA 可用时开启（CPU 上无收益）
- 启动时后台线程预热向量模型与精排模型，把约 9.5 秒的模型加载成本从首个请求中移出
- `POST /api/kb/build` 增加路径白名单校验：白名单外的路径、软链接越界、跨盘符路径、非受支持扩展名一律返回 `40001`，此前可读取服务器任意路径的文档
- 全局异常处理的错误码识别由「异常文本包含 connection」改为「按具体异常类型捕获」（`requests.ConnectionError` / `requests.Timeout` / `httpx.ConnectError` 等），文本匹配降级为兜底；抽出 `classify_exception` 便于单测
- 并发与耗时数据在文档中按实测订正：建库 49.5 秒实际是向量模型冷启动叠加，预热后为 0.69–1.02 秒

**修复**

- 删除知识库后 Chroma segment 目录残留：原实现用 collection id 猜目录路径，而目录名是 segment UUID，必然删不掉；同时补上共享句柄释放，解决 Windows 下目录被占用
- 清理历史残留的 5 个孤儿 segment 目录（7 → 2）
- `.env.example` 补充新增配置项说明与跨平台写法示例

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
