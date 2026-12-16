"""
API 契约测试：用 FastAPI TestClient 覆盖六条主链与错误码
所有外部依赖（向量库 / 大模型 / Agent）均打桩，测试不联网、不加载模型
"""
import json
import os

import chromadb
import pytest
import requests
from fastapi.testclient import TestClient
from langchain_core.documents import Document

import api.app as api_app
import utils.rag_base as rag_base
from api.app import app
from api.error_codes import (
    MODEL_CONNECT_ERROR,
    PARAM_ERROR,
    RESOURCE_NOT_FOUND,
    SUCCESS,
    SYSTEM_ERROR,
    VECTOR_DB_ERROR,
)

client = TestClient(app)


# ===================== 打桩工具 =====================
class _FakeCollection:
    def __init__(self, name: str, count: int = 3):
        self.name = name
        self._count = count

    def count(self) -> int:
        return self._count


class _FakeChromaClient:
    def __init__(self, names=("kb1",)):
        self._names = list(names)
        self.deleted = None

    def list_collections(self):
        return [_FakeCollection(n) for n in self._names]

    def delete_collection(self, name):
        self.deleted = name


@pytest.fixture(autouse=True)
def _isolate_state():
    """每个用例前后清空内存会话与缓存，避免用例互相污染"""
    api_app.session_store.clear()
    api_app.agent_session_store.clear()
    rag_base._retrieve_cache.clear()
    yield
    api_app.session_store.clear()
    api_app.agent_session_store.clear()
    rag_base._retrieve_cache.clear()


# ===================== 1. 系统接口 =====================
class TestHealth:
    def test_health_always_online(self):
        resp = client.get("/health")
        body = resp.json()
        assert resp.status_code == 200
        assert body["code"] == SUCCESS
        assert body["data"]["status"] == "online"

    def test_ready_ok(self, monkeypatch):
        class _FakeResp:
            status_code = 200

            @staticmethod
            def json():
                return {"models": [{"name": "qwen2.5:7b"}]}

        monkeypatch.setattr(api_app.requests, "get", lambda *a, **kw: _FakeResp())
        monkeypatch.setattr(chromadb, "PersistentClient", lambda path: _FakeChromaClient())

        resp = client.get("/health/ready")
        body = resp.json()
        assert resp.status_code == 200
        assert body["code"] == SUCCESS
        assert body["data"]["ollama"]["status"] == "up"
        assert body["data"]["vector_db"]["status"] == "up"

    def test_ready_ollama_down(self, monkeypatch):
        def _boom(*args, **kwargs):
            raise requests.ConnectionError("Connection refused")

        monkeypatch.setattr(api_app.requests, "get", _boom)
        monkeypatch.setattr(chromadb, "PersistentClient", lambda path: _FakeChromaClient())

        resp = client.get("/health/ready")
        body = resp.json()
        assert resp.status_code == 503
        assert body["code"] == MODEL_CONNECT_ERROR
        assert body["data"]["ollama"]["status"] == "down"


# ===================== 2. 知识库管理 =====================
class TestKnowledgeBase:
    def test_list_collections(self, monkeypatch):
        monkeypatch.setattr(chromadb, "PersistentClient", lambda path: _FakeChromaClient(["kb1", "kb2"]))
        body = client.get("/api/kb/list").json()
        assert body["code"] == SUCCESS
        assert [item["name"] for item in body["data"]] == ["kb1", "kb2"]

    def test_list_falls_back_to_vector_db_error(self, monkeypatch):
        def _boom(path):
            raise RuntimeError("db locked")

        monkeypatch.setattr(chromadb, "PersistentClient", _boom)
        body = client.get("/api/kb/list").json()
        assert body["code"] == VECTOR_DB_ERROR

    def test_build_rejects_invalid_collection_name(self):
        body = client.post("/api/kb/build", json={"file_path": "x.md", "collection_name": "a"}).json()
        assert body["code"] == PARAM_ERROR
        assert "集合名长度" in body["message"]

    def test_build_rejects_missing_file(self, tmp_path):
        body = client.post(
            "/api/kb/build",
            json={"file_path": str(tmp_path / "not-exists.md"), "collection_name": "kb1"},
        ).json()
        assert body["code"] == PARAM_ERROR
        assert "文件不存在" in body["message"]

    def test_build_rejects_path_outside_whitelist(self, tmp_path, monkeypatch):
        """安全回归：白名单外的文件不允许入库"""
        allowed = tmp_path / "allowed"
        allowed.mkdir()
        outside = tmp_path / "outside.md"
        outside.write_text("敏感内容", encoding="utf-8")
        monkeypatch.setattr(api_app, "ALLOWED_DOC_DIRS", [str(allowed)])

        body = client.post(
            "/api/kb/build",
            json={"file_path": str(outside), "collection_name": "kb1"},
        ).json()
        assert body["code"] == PARAM_ERROR
        assert "不在允许的目录内" in body["message"]

    def test_build_rejects_unsupported_extension(self, tmp_path, monkeypatch):
        monkeypatch.setattr(api_app, "ALLOWED_DOC_DIRS", [str(tmp_path)])
        target = tmp_path / "secret.exe"
        target.write_bytes(b"MZ")

        body = client.post(
            "/api/kb/build",
            json={"file_path": str(target), "collection_name": "kb1"},
        ).json()
        assert body["code"] == PARAM_ERROR
        assert "不支持的文件类型" in body["message"]

    def test_build_success_inside_whitelist(self, tmp_path, monkeypatch):
        monkeypatch.setattr(api_app, "ALLOWED_DOC_DIRS", [str(tmp_path)])
        target = tmp_path / "doc.md"
        target.write_text("# 标题\n正文", encoding="utf-8")

        def _fake_build(file_path, collection_name=None, **kwargs):
            return {
                "success": True,
                "file_name": "doc.md",
                "collection": collection_name,
                "chunk_count": 2,
                "message": "知识库构建成功",
            }

        monkeypatch.setattr(api_app.document_service, "build_single_kb", _fake_build)

        body = client.post(
            "/api/kb/build",
            json={"file_path": str(target), "collection_name": "kb1"},
        ).json()
        assert body["code"] == SUCCESS
        assert body["data"]["chunk_count"] == 2

    def test_stats_collection_not_found(self, monkeypatch):
        monkeypatch.setattr(chromadb, "PersistentClient", lambda path: _FakeChromaClient([]))
        body = client.post("/api/kb/stats", json={"collection_name": "nope"}).json()
        assert body["code"] == RESOURCE_NOT_FOUND

    def test_delete_reports_cleaned_dirs(self, monkeypatch):
        """删库时要按 segment id 清理磁盘目录，而不是靠集合 UUID 猜路径"""
        monkeypatch.setattr(chromadb, "PersistentClient", lambda path: _FakeChromaClient(["kb1"]))
        monkeypatch.setattr(api_app, "collect_segment_ids_for_delete", lambda name: ["seg-1"])
        monkeypatch.setattr(api_app, "remove_segment_dirs", lambda ids: {"removed": list(ids), "failed": []})
        monkeypatch.setattr(
            api_app, "sweep_orphan_segments", lambda: {"orphan_found": 0, "removed": [], "failed": []}
        )

        body = client.post("/api/kb/delete", json={"collection_name": "kb1"}).json()
        assert body["code"] == SUCCESS
        assert "已清理磁盘目录 1 个" in body["message"]

    def test_delete_warns_when_dir_locked(self, monkeypatch):
        monkeypatch.setattr(chromadb, "PersistentClient", lambda path: _FakeChromaClient(["kb1"]))
        monkeypatch.setattr(api_app, "collect_segment_ids_for_delete", lambda name: ["seg-1"])
        monkeypatch.setattr(api_app, "remove_segment_dirs", lambda ids: {"removed": [], "failed": ["seg-1"]})
        monkeypatch.setattr(
            api_app, "sweep_orphan_segments", lambda: {"orphan_found": 0, "removed": [], "failed": []}
        )

        body = client.post("/api/kb/delete", json={"collection_name": "kb1"}).json()
        assert body["code"] == SUCCESS
        assert "/api/kb/cleanup" in body["message"]

    def test_cleanup_endpoint(self, monkeypatch):
        monkeypatch.setattr(
            api_app,
            "sweep_orphan_segments",
            lambda: {"orphan_found": 5, "removed": ["a", "b"], "failed": []},
        )
        body = client.post("/api/kb/cleanup").json()
        assert body["code"] == SUCCESS
        assert "已清理 2 个" in body["message"]

    def test_search_returns_docs(self, monkeypatch):
        monkeypatch.setattr(
            rag_base,
            "similarity_search",
            lambda query, collection, top_k=3: [
                Document(page_content="命中片段", metadata={"source": "a.md"})
            ],
        )
        body = client.post(
            "/api/kb/search",
            json={"query": "问题", "collection_name": "kb1", "top_k": 3},
        ).json()
        assert body["code"] == SUCCESS
        assert body["data"][0]["content"] == "命中片段"


class TestUpload:
    def test_upload_rejects_bad_extension(self, tmp_path, monkeypatch):
        monkeypatch.setattr(api_app, "UPLOAD_DIR", str(tmp_path))
        resp = client.post(
            "/api/kb/upload",
            files={"file": ("evil.exe", b"MZ", "application/octet-stream")},
            data={"collection_name": "kb1"},
        )
        assert resp.json()["code"] == PARAM_ERROR

    def test_upload_rejects_empty_file(self, tmp_path, monkeypatch):
        monkeypatch.setattr(api_app, "UPLOAD_DIR", str(tmp_path))
        resp = client.post(
            "/api/kb/upload",
            files={"file": ("empty.md", b"", "text/markdown")},
            data={"collection_name": "kb1"},
        )
        assert resp.json()["code"] == PARAM_ERROR

    def test_upload_strips_path_traversal(self, tmp_path, monkeypatch):
        """文件名里的路径分隔符必须被剥掉，文件只能落在 UPLOAD_DIR"""
        monkeypatch.setattr(api_app, "UPLOAD_DIR", str(tmp_path / "uploads"))
        monkeypatch.setattr(
            api_app.document_service,
            "build_single_kb",
            lambda path, collection_name=None, **kw: {"success": True, "chunk_count": 1, "collection": collection_name},
        )

        resp = client.post(
            "/api/kb/upload",
            files={"file": ("../../hack.md", b"# hi", "text/markdown")},
            data={"collection_name": "kb1"},
        )
        body = resp.json()
        assert body["code"] == SUCCESS
        saved = body["data"]["saved_path"]
        assert saved == os.path.join(str(tmp_path / "uploads"), "hack.md")
        assert not (tmp_path / "hack.md").exists()

    def test_upload_keeps_existing_file(self, tmp_path, monkeypatch):
        upload_dir = tmp_path / "uploads"
        upload_dir.mkdir()
        (upload_dir / "doc.md").write_text("旧内容", encoding="utf-8")
        monkeypatch.setattr(api_app, "UPLOAD_DIR", str(upload_dir))
        monkeypatch.setattr(
            api_app.document_service,
            "build_single_kb",
            lambda path, collection_name=None, **kw: {"success": True, "chunk_count": 1, "collection": collection_name},
        )

        body = client.post(
            "/api/kb/upload",
            files={"file": ("doc.md", b"# new", "text/markdown")},
            data={"collection_name": "kb1"},
        ).json()

        assert body["code"] == SUCCESS
        assert body["data"]["saved_path"] != str(upload_dir / "doc.md")
        assert (upload_dir / "doc.md").read_text(encoding="utf-8") == "旧内容"


# ===================== 3. 问答与会话 =====================
class TestChat:
    def test_single_qa_returns_answer_and_contexts(self, monkeypatch):
        monkeypatch.setattr(
            api_app.RagService,
            "chat",
            staticmethod(lambda **kwargs: {"answer": "这是答案", "contexts": ["片段1"]}),
        )
        body = client.post(
            "/api/chat/qa",
            json={"question": "问题", "collection_name": "kb1"},
        ).json()
        assert body["code"] == SUCCESS
        assert body["data"]["answer"] == "这是答案"
        assert body["data"]["contexts"] == ["片段1"]

    def test_stream_emits_contexts_then_tokens(self, monkeypatch):
        def _events(**kwargs):
            yield {"type": "contexts", "data": [{"content": "片段", "metadata": {"source": "a.md"}}]}
            yield {"type": "delta", "data": "你"}
            yield {"type": "delta", "data": "好"}

        monkeypatch.setattr(api_app.RagService, "stream_chat_events", staticmethod(_events))
        with client.stream("POST", "/api/chat/stream", json={"question": "问题"}) as resp:
            lines = [line for line in resp.iter_lines() if line]

        payloads = [json.loads(line[len("data: "):]) for line in lines]
        assert payloads[0]["contexts"][0]["content"] == "片段"
        assert payloads[1] == {"content": "你"}
        assert payloads[2] == {"content": "好"}
        assert payloads[-1] == {"done": True}

    def test_stream_reports_error_frame(self, monkeypatch):
        def _boom(**kwargs):
            raise RuntimeError("模型未启动")
            yield  # pragma: no cover

        monkeypatch.setattr(api_app.RagService, "stream_chat_events", staticmethod(_boom))
        with client.stream("POST", "/api/chat/stream", json={"question": "问题"}) as resp:
            lines = [line for line in resp.iter_lines() if line]

        payloads = [json.loads(line[len("data: "):]) for line in lines]
        assert "error" in payloads[-1]

    def test_session_chat_truncates_history_to_three_rounds(self, monkeypatch):
        monkeypatch.setattr(
            api_app.RagService,
            "chat",
            staticmethod(lambda **kwargs: "回答"),
        )
        for turn in range(5):
            body = client.post(
                "/api/session/chat",
                json={"session_id": "s1", "question": f"问题{turn}", "collection_name": "kb1"},
            ).json()
            assert body["code"] == SUCCESS

        history = client.get("/api/session/history", params={"session_id": "s1"}).json()["data"]["history"]
        assert len(history) == 6

    def test_session_history_not_found(self):
        body = client.get("/api/session/history", params={"session_id": "ghost"}).json()
        assert body["code"] == RESOURCE_NOT_FOUND


# ===================== 4. Agent =====================
class TestAgent:
    def test_agent_chat_success(self, monkeypatch):
        monkeypatch.setattr(api_app, "run_react_agent", lambda **kwargs: "Agent 答案")

        body = client.post(
            "/api/agent/chat",
            json={"session_id": "a1", "question": "统计知识块数量", "collection_name": "kb1"},
        ).json()
        assert body["code"] == SUCCESS
        assert body["data"]["answer"] == "Agent 答案"
        assert len(api_app.agent_session_store["a1"]["history"]) == 2

    def test_agent_failure_returns_system_error(self, monkeypatch):
        def _boom(**kwargs):
            raise RuntimeError("工具执行异常")

        monkeypatch.setattr(api_app, "run_react_agent", _boom)

        body = client.post(
            "/api/agent/chat",
            json={"session_id": "a2", "question": "问题", "collection_name": "kb1"},
        ).json()
        assert body["code"] == SYSTEM_ERROR

    def test_agent_stream_emits_status_contexts_and_deltas(self, monkeypatch):
        """流式帧顺序：status → contexts → delta × N → done"""

        def _events(self, user_input):
            yield {"type": "status", "data": "正在检索知识库"}
            yield {"type": "contexts", "data": [{"content": "片段", "metadata": {"source": "a.md"}}]}
            yield {"type": "delta", "data": "你"}
            yield {"type": "delta", "data": "好"}

        monkeypatch.setattr(api_app.AgentService, "chat_stream_events", _events)

        with client.stream(
            "POST",
            "/api/agent/chat/stream",
            json={"session_id": "a3", "question": "问题", "collection_name": "kb1"},
        ) as resp:
            lines = [line for line in resp.iter_lines() if line]

        payloads = [json.loads(line[len("data: "):]) for line in lines]
        assert payloads[0] == {"status": "正在检索知识库"}
        assert payloads[1]["contexts"][0]["content"] == "片段"
        assert payloads[2] == {"content": "你"}
        assert payloads[3] == {"content": "好"}
        assert payloads[-1]["done"] is True

    def test_agent_stream_writes_session_history(self, monkeypatch):
        def _events(self, user_input):
            yield {"type": "delta", "data": "答案"}

        monkeypatch.setattr(api_app.AgentService, "chat_stream_events", _events)

        with client.stream(
            "POST",
            "/api/agent/chat/stream",
            json={"session_id": "a4", "question": "问题", "collection_name": "kb1"},
        ) as resp:
            list(resp.iter_lines())

        history = api_app.agent_session_store["a4"]["history"]
        assert history[-2]["content"] == "问题"
        assert history[-1]["content"] == "答案"

    def test_agent_stream_reports_error_frame(self, monkeypatch):
        def _boom(self, user_input):
            raise RuntimeError("模型未启动")
            yield  # pragma: no cover

        monkeypatch.setattr(api_app.AgentService, "chat_stream_events", _boom)

        with client.stream(
            "POST",
            "/api/agent/chat/stream",
            json={"session_id": "a5", "question": "问题", "collection_name": "kb1"},
        ) as resp:
            lines = [line for line in resp.iter_lines() if line]

        payloads = [json.loads(line[len("data: "):]) for line in lines]
        assert "error" in payloads[-1]


class TestAgentDecisionParse:
    """决策解析是流式 Agent 的唯一格式风险点，单独覆盖"""

    @staticmethod
    def _parse(text):
        from core.agent_service import AgentService

        return AgentService._parse_decision(text)

    def test_parse_tool_call(self):
        result = self._parse('Action: calculator\nAction Input: {"expression": "23 * 17"}')
        assert result["type"] == "action"
        assert result["tool_name"] == "calculator"
        assert result["params"]["expression"] == "23 * 17"

    def test_parse_single_quote_params(self):
        result = self._parse("Action: calculator\nAction Input: {'expression': '1 + 1'}")
        assert result["type"] == "action"
        assert result["params"]["expression"] == "1 + 1"

    def test_no_tool(self):
        assert self._parse("NO_TOOL")["type"] == "no_tool"

    def test_garbled_output_falls_back_to_no_tool(self):
        assert self._parse("我觉得这个问题应该直接回答")["type"] == "no_tool"

    def test_fabricated_observation_is_truncated(self):
        text = 'Action: calculator\nAction Input: {"expression": "1+1"}\nObservation: 结果为 3'
        result = self._parse(text)
        assert result["type"] == "action"
        assert result["params"]["expression"] == "1+1"


# ===================== 5. 异常分类 =====================
class TestExceptionClassify:
    def test_connection_error_by_type(self):
        code, msg = api_app.classify_exception(requests.ConnectionError("boom"))
        assert code == MODEL_CONNECT_ERROR

    def test_timeout_by_type(self):
        code, _ = api_app.classify_exception(requests.Timeout("read timeout"))
        assert code == MODEL_CONNECT_ERROR

    def test_text_fallback_still_works(self):
        code, _ = api_app.classify_exception(RuntimeError("ollama is not running"))
        assert code == MODEL_CONNECT_ERROR

    def test_other_error_is_system_error(self):
        code, msg = api_app.classify_exception(ValueError("参数不合法"))
        assert code == SYSTEM_ERROR
        assert "参数不合法" in msg
