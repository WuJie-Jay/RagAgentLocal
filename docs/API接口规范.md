# API 接口规范

对应版本 v1.4.0，与 `api/app.py` 路由保持一致，共 15 个接口。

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
| 知识库管理    | `/api/kb/delete`       | POST   | 删除指定知识库             |
| 知识库管理    | `/api/kb/stats`        | POST   | 查询知识库统计（块数、向量维度）    |
| 知识库管理    | `/api/kb/search`       | POST   | 相似度检索，返回原始片段        |
| 问答服务     | `/api/chat/qa`         | POST   | 单轮问答（非流式），返回答案与溯源片段 |
| 问答服务     | `/api/chat/stream`     | POST   | 流式问答（SSE）           |
| 会话服务     | `/api/session/list`    | GET    | 获取全部会话列表            |
| 会话服务     | `/api/session/create`  | POST   | 创建新会话，返回 session_id |
| 会话服务     | `/api/session/chat`    | POST   | 会话内多轮问答（支持查询改写）     |
| 会话服务     | `/api/session/history` | GET    | 获取指定会话的历史消息         |
| 会话服务     | `/api/session/clear`   | POST   | 清空指定会话的历史消息         |
| 会话服务     | `/api/session/delete`  | DELETE | 删除指定会话              |
| Agent 服务 | `/api/agent/chat`      | POST   | Agent 对话，支持工具调用     |

#### 典型响应示例

```json
// POST /api/chat/qa
{
  "code": 200,
  "message": "success",
  "data": {
    "answer": "这个项目支持 Markdown、TXT、PDF、Word DOCX 四种格式。",
    "contexts": [
      {"content": "……", "metadata": {"source": "README.md", "chunk_index": 3}}
    ]
  }
}
```

```json
// POST /api/kb/stats
{"code": 200, "message": "success", "data": {"collection_name": "accept_kb", "chunk_count": 15, "embedding_dim": 768}}
```
