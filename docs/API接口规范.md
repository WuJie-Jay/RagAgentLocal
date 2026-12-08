#### 全局规范

- **统一响应格式**：所有非流式接口均返回 `{code, message, data}` 三段式结构
- **错误码体系**：
  - 200：成功
  - 400：参数错误
  - 404：资源不存在
  - 500：服务内部错误
  - 503：模型/向量库连接失败
- **流式接口规范**：SSE 协议，`data: {json内容}\n\n` 格式，结束标记 `data: {"done": true}\n\n`

#### 完整接口清单（按模块分类）

| 模块       | 接口路径                   | 方法     | 功能说明                |
|----------|------------------------|--------|---------------------|
| 系统       | `/health`              | GET    | 服务健康检查              |
| 知识库管理    | `/api/kb/list`         | GET    | 获取所有知识库列表           |
| 知识库管理    | `/api/kb/build`        | POST   | 上传路径构建知识库           |
| 知识库管理    | `/api/kb/delete`       | DELETE | 删除指定知识库             |
| 知识库管理    | `/api/kb/search`       | POST   | 相似度检索，返回原始片段        |
| 问答服务     | `/api/chat/qa`         | POST   | 单轮问答（非流式）           |
| 问答服务     | `/api/chat/stream`     | POST   | 流式问答（SSE）           |
| 会话服务     | `/api/session/create`  | POST   | 创建新会话，返回 session_id |
| 会话服务     | `/api/session/chat`    | POST   | 会话内多轮问答             |
| 会话服务     | `/api/session/history` | GET    | 获取指定会话的历史消息         |
| Agent 服务 | `/api/agent/chat`      | POST   | Agent 对话，支持工具调用     |