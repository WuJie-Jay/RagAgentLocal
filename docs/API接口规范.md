# API 接口规范

| 项目 | 内容 |
|---|---|
| 文档版本 | v1.4.0 |
| 对应实现 | `api/app.py`（16 个路由） |
| 更新日期 | 2026-12-16 |
| 接口总数 | 16 |

## 1. 通用约定

### 1.1 基础信息

- Base URL：`http://127.0.0.1:8001`，容器内为 `http://backend:8001`
- 请求体：`Content-Type: application/json`
- 交互式文档：`http://127.0.0.1:8001/docs`（Swagger UI，随服务自动生成）
- 鉴权：无。

### 1.2 HTTP 状态与业务码

**除 `/health/ready` 外，所有接口的 HTTP 状态码恒为 200**，成败由响应体中的 `code` 判断。全局异常处理器同样以 HTTP 200 返回业务错误码，避免前端同时处理两套错误通道。

`/health/ready` 是唯一例外：依赖不可用时返回 HTTP 503，用于容器编排与监控直接判活（详见第 2 节）。

响应结构：

```json
{"code": 200, "message": "success", "data": {}}
```

业务码与实现对应关系（`api/error_codes.py`）：

| code | 常量 | 含义 |
|---|---|---|
| 200 | SUCCESS | 成功 |
| 40001 | PARAM_ERROR | 参数错误，如 `session_id` 为空 |
| 40002 | FORMAT_ERROR | 格式错误，如不支持的文档扩展名 |
| 40401 | RESOURCE_NOT_FOUND | 资源不存在，如会话不存在 |
| 50000 | SYSTEM_ERROR | 系统内部错误 |
| 50001 | MODEL_CONNECT_ERROR | 模型服务连接失败（Ollama 未启动等） |
| 50002 | VECTOR_DB_ERROR | 向量库操作失败 |
| 50003 | FILE_ERROR | 文件处理失败 |

说明：`50001` 默认按异常类型识别（`requests.ConnectionError` / `requests.Timeout` / `httpx.ConnectError` / `httpx.ReadTimeout` 等），类型无法识别时再按文本关键词（connection / refused / ollama）兜底，用于覆盖第三方 SDK 把底层连接错误包装成普通 `Exception` 的情况。分类逻辑见 `api/app.py` 的 `classify_exception`，有单测覆盖。

### 1.3 接口总览

| 模块 | 方法 | 路径 | 说明 |
|---|---|---|---|
| 系统 | GET | `/health` | 存活检查与版本号 |
| 系统 | GET | `/health/ready` | 依赖就绪检查（Ollama + 向量库） |
| 知识库 | GET | `/api/kb/list` | 知识库列表 |
| 知识库 | POST | `/api/kb/build` | 按服务器本地路径建库 |
| 知识库 | POST | `/api/kb/delete` | 删除知识库 |
| 知识库 | POST | `/api/kb/stats` | 知识库统计 |
| 知识库 | POST | `/api/kb/search` | 相似度检索（不生成答案） |
| 问答 | POST | `/api/chat/qa` | 单轮问答（非流式） |
| 问答 | POST | `/api/chat/stream` | 单轮问答（SSE 流式） |
| 会话 | GET | `/api/session/list` | 会话列表 |
| 会话 | POST | `/api/session/create` | 创建会话 |
| 会话 | POST | `/api/session/chat` | 会话内多轮问答 |
| 会话 | GET | `/api/session/history` | 会话历史 |
| 会话 | POST | `/api/session/clear` | 清空会话历史（保留 ID） |
| 会话 | DELETE | `/api/session/delete` | 删除会话 |
| Agent | POST | `/api/agent/chat` | ReAct Agent 对话（支持工具调用） |

注意：会话类接口的 `session_id` 通过 **Query 参数** 传递（`?session_id=xxx`），不放在请求体中。

## 2. 系统

### GET /health

无参数。

```json
{"code": 200, "message": "success", "data": {"status": "online", "version": "1.4.0"}}
```

用于容器健康检查与启动探测，只表示进程存活，**不做模型连通性校验**——Ollama 不可用时该接口仍返回 200。需要确认外部依赖是否真的可用，用 `/health/ready`。

### GET /health/ready

探测 Ollama 的 `/api/tags` 与 Chroma 持久化目录，任一项不可用即判定未就绪：

```json
{"code": 200, "message": "ready", "data": {"ollama": {"status": "up", "model_count": 4}, "vector_db": {"status": "up", "collection_count": 2}}}
```

失败时 HTTP 状态为 503，响应体仍带业务码（Ollama 不通 `50001`，向量库打不开 `50002`）：

```json
{"code": 50001, "message": "大模型服务连接失败，请检查 Ollama 服务是否启动", "data": {"ollama": {"status": "down", "detail": "Connection refused"}, "vector_db": {"status": "up", "collection_count": 2}}}
```

Ollama 探测超时设为 3 秒，不引入额外依赖。

## 3. 知识库管理

### GET /api/kb/list

无参数。

```json
{"code": 200, "message": "success", "data": [{"name": "accept_kb", "count": 15}]}
```

`count` 为集合内分块数，逐个集合统计。

### POST /api/kb/build

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| file_path | string | 是 | — | 服务器可访问的本地文件路径，须落在白名单目录内 |
| collection_name | string | 否 | `default` | 目标知识库名，不存在则创建 |

两道校验，任一不通过返回 `40001`（参数错误）：

1. **路径白名单**：文件必须位于 `ALLOWED_DOC_DIRS` 之内，默认是项目根目录 + `UPLOAD_DIR`。比较前先做 `realpath`，软链接指向白名单外同样会被拒绝；Windows 跨盘符路径直接判不通过。
2. **扩展名**：仅支持 `.md` `.txt` `.pdf` `.docx`。

分块参数（500/50）不通过接口传入，需修改 `config/settings.py`。

```json
{
  "code": 200, "message": "success",
  "data": {"success": true, "file_name": "README.md", "collection": "accept_kb", "chunk_count": 15, "message": "知识库构建成功"}
}
```

越界路径的返回：

```json
{"code": 40001, "message": "参数错误：文件路径不在允许的目录内，可用目录：D:\\PycharmProjects\\RagAgentLocal；D:\\PycharmProjects\\RagAgentLocal\\data\\uploads", "data": null}
```

### POST /api/kb/delete

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| collection_name | string | 是 | 要删除的知识库 |

```json
{"code": 200, "message": "知识库「accept_kb」删除成功，元数据已移除，残留文件重启服务后可手动清理", "data": null}
```

删除后元数据立即失效，但 Chroma 的磁盘 segment 目录会残留，需手工清理（见验收清单末项）。

### POST /api/kb/stats

| 参数 | 类型 | 必填 | 说明 |
|---|---|---|---|
| collection_name | string | 是 | 目标知识库 |

```json
{"code": 200, "message": "success", "data": {"collection_name": "accept_kb", "chunk_count": 15, "embedding_dim": 768}}
```

### POST /api/kb/search

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| query | string | 是 | — | 检索语句 |
| collection_name | string | 否 | `default` | 目标知识库 |
| top_k | int | 否 | 5 | 返回片段数，范围 1–50 |

```json
{"code": 200, "message": "success", "data": [{"content": "……", "metadata": {"source": "D:/.../README.md", "file_type": ".md"}}]}
```

该接口为纯向量相似度检索，**不走混合检索与精排**；需要完整链路请用问答接口。

## 4. 问答

### POST /api/chat/qa

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| question | string | 是 | — | 问题 |
| collection_name | string | 否 | `default` | 目标知识库 |
| mode | string | 否 | `ensemble` | 检索模式：`ensemble` 混合 / 其他值走纯向量 |
| enable_rerank | bool | 否 | `true` | 是否启用二阶段精排 |
| top_k | int | 否 | 3 | 送入上下文的片段数，范围 1–20 |

```json
{
  "code": 200, "message": "success",
  "data": {"answer": "……", "contexts": [{"content": "……", "metadata": {"source": "…", "file_type": ".md"}}]}
}
```

`contexts` 的条数等于 `top_k`（资料不足时可能更少）。前端用该字段渲染「查看参考资料」。

### POST /api/chat/stream

请求体同上。响应为 `text/event-stream`：

```
data: {"content": "这个"}
data: {"content": "项目"}
data: {"done": true}
```

异常时返回 `data: {"error": "..."}` 后结束。该接口已实现但前端当前未接入（前端走 `/api/agent/chat` 同步响应 + 本地逐字渲染）。

## 5. 会话

### GET /api/session/list

无参数，返回全部会话：

```json
{"code": 200, "message": "success", "data": [{"session_id": "…", "round": 3, "create_time": 1765000000.0, "update_time": 1765000100.0}]}
```

### POST /api/session/create?session_id=xxx

| 参数 | 位置 | 必填 | 说明 |
|---|---|---|---|
| session_id | query | 是 | 空值返回 `40001` |

```json
{"code": 200, "message": "会话创建成功", "data": {"session_id": "xxx"}}
```

`session_id` 相同则复用已有会话。

### POST /api/session/chat

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| session_id | string | 是 | — | 会话标识 |
| question | string | 是 | — | 问题 |
| collection_name | string | 否 | `default` | 目标知识库 |
| mode | string | 否 | `ensemble` | 检索模式 |
| enable_rerank | bool | 否 | `true` | 是否精排 |
| enable_rewrite | bool | 否 | `true` | 是否结合历史改写查询 |
| top_k | int | 否 | 3 | 上下文片段数 |

```json
{"code": 200, "message": "success", "data": {"answer": "……", "session_id": "xxx", "round": 2}}
```

会话历史只保留最近 6 条消息（3 轮），超出自动截断。

### GET /api/session/history?session_id=xxx

```json
{"code": 200, "message": "success", "data": {"session_id": "xxx", "history": [{"role": "user", "content": "…"}, {"role": "assistant", "content": "…"}]}}
```

会话不存在返回 `40401`。

### POST /api/session/clear?session_id=xxx

清空历史但保留会话 ID。会话不存在返回 `40401`。

```json
{"code": 200, "message": "会话历史已清空", "data": null}
```

### DELETE /api/session/delete?session_id=xxx

删除会话。会话不存在时同样返回成功（幂等）。

```json
{"code": 200, "message": "会话已删除", "data": null}
```

## 6. Agent

### POST /api/agent/chat

| 参数 | 类型 | 必填 | 默认 | 说明 |
|---|---|---|---|---|
| session_id | string | 是 | — | 会话标识 |
| question | string | 是 | — | 问题 |
| collection_name | string | 否 | `default` | 知识库问答工具使用的集合 |
| max_steps | int | 否 | 5 | 最大推理步数，范围 1–10 |

```json
{"code": 200, "message": "success", "data": {"answer": "23 乘以 17 的结果是 391。", "session_id": "accept_s1", "round": 1}}
```

注意：Agent 接口使用独立于 `session/*` 的另一套会话存储，同一 `session_id` 在两处的历史互不相通。

## 7. 前端实际调用情况

前端只使用 16 个接口中的 6 个，其余接口属于开放能力，供外部集成或后续接入：

| 前端功能 | 调用接口 |
|---|---|
| 加载知识库列表 | `GET /api/kb/list` |
| 查询统计 | `POST /api/kb/stats` |
| 删除知识库 | `POST /api/kb/delete` |
| 构建知识库 | `POST /api/kb/build` |
| 对话主链路 | `POST /api/agent/chat` |
| 渲染参考资料 | `POST /api/chat/qa`（取 `contexts`） |

## 8. 调用示例

```bash
# 建库
curl -X POST http://127.0.0.1:8001/api/kb/build \
  -H "Content-Type: application/json" \
  -d '{"file_path":"./README.md","collection_name":"demo_kb"}'

# 单轮问答
curl -X POST http://127.0.0.1:8001/api/chat/qa \
  -H "Content-Type: application/json" \
  -d '{"question":"支持哪些文档格式？","collection_name":"demo_kb","top_k":3}'

# Agent
curl -X POST http://127.0.0.1:8001/api/agent/chat \
  -H "Content-Type: application/json" \
  -d '{"session_id":"s1","question":"现在几点？","collection_name":"demo_kb"}'
```

## 9. 兼容性约定

- 新增接口只增不改，已有接口的必填参数与响应字段保持稳定；
- 响应体新增字段视为向后兼容，调用方应忽略未知字段；
- 破坏性变更（改字段名、改语义）需提升次版本号并在 `CHANGELOG.md` 中说明。
