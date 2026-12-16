"""
向量库磁盘维护测试：孤儿 segment 目录识别与清理
用临时目录 + 手写 chroma.sqlite3 模拟真实结构，不依赖真实向量库
"""
import os
import sqlite3

from utils import chroma_maintenance as cm

SEG_VECTOR = "656a20fb-833e-405b-aaa2-ddc901552ff3"
SEG_META = "ce43a4b3-e88f-49f2-a5ec-16ec472dfc95"
ORPHAN_1 = "05df123b-abeb-4c16-b958-13cae3ecf80f"
ORPHAN_2 = "36a9ad64-ed32-4ec0-ba48-95acc53fde1d"


def _make_db(root, collections=(("c1", "kb1"),)):
    conn = sqlite3.connect(os.path.join(root, "chroma.sqlite3"))
    conn.execute("create table collections (id text primary key, name text)")
    conn.execute("create table segments (id text primary key, type text, scope text, collection text)")
    conn.executemany("insert into collections values (?, ?)", collections)
    for col_id, _name in collections:
        conn.execute("insert into segments values (?, 'vector', 'VECTOR', ?)", (SEG_VECTOR, col_id))
        conn.execute("insert into segments values (?, 'metadata', 'METADATA', ?)", (SEG_META, col_id))
    conn.commit()
    conn.close()


def _make_dir(root, name):
    path = os.path.join(root, name)
    os.makedirs(path, exist_ok=True)
    with open(os.path.join(path, "data_level0.bin"), "wb") as f:
        f.write(b"x" * 16)
    return path


def test_get_collection_segment_ids(tmp_path):
    root = str(tmp_path)
    _make_db(root)
    assert set(cm.get_collection_segment_ids("kb1", root)) == {SEG_VECTOR, SEG_META}
    assert cm.get_collection_segment_ids("nope", root) == []


def test_list_segment_dirs_only_uuid_dirs(tmp_path):
    root = str(tmp_path)
    _make_db(root)
    _make_dir(root, SEG_VECTOR)
    _make_dir(root, ORPHAN_1)
    os.makedirs(os.path.join(root, "not-a-uuid"))
    with open(os.path.join(root, "some.txt"), "w") as f:
        f.write("keep")

    dirs = cm.list_segment_dirs(root)
    assert set(dirs) == {SEG_VECTOR, ORPHAN_1}


def test_sweep_removes_only_orphans(tmp_path):
    root = str(tmp_path)
    _make_db(root)
    _make_dir(root, SEG_VECTOR)   # 被引用，必须保留
    _make_dir(root, ORPHAN_1)
    _make_dir(root, ORPHAN_2)

    result = cm.sweep_orphan_segments(root)

    assert result["orphan_found"] == 2
    assert set(result["removed"]) == {ORPHAN_1, ORPHAN_2}
    assert os.path.isdir(os.path.join(root, SEG_VECTOR))
    assert not os.path.exists(os.path.join(root, ORPHAN_1))


def test_sweep_keeps_non_uuid_entries(tmp_path):
    root = str(tmp_path)
    _make_db(root)
    keep = os.path.join(root, "manual_backup")
    os.makedirs(keep)

    cm.sweep_orphan_segments(root)
    assert os.path.isdir(keep)


def test_remove_segment_dirs_ignores_unknown_names(tmp_path):
    root = str(tmp_path)
    _make_db(root)
    _make_dir(root, ORPHAN_1)

    result = cm.remove_segment_dirs(["../../etc", "not-a-uuid", ORPHAN_1], root)
    assert result["removed"] == [ORPHAN_1]
    assert result["failed"] == []


def test_no_db_returns_empty(tmp_path):
    """持久化目录为空时全部返回空，不抛异常"""
    root = str(tmp_path)
    assert cm.get_referenced_segment_ids(root) == set()
    assert cm.sweep_orphan_segments(root)["orphan_found"] == 0
