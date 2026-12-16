"""
Chroma 磁盘目录维护
背景：Chroma 删除集合只移除元数据，HNSW 索引目录（以 segment UUID 命名）会残留在持久化目录下，
      长期使用会累积无用目录，并留下数据痕迹。
做法：以 chroma.sqlite3 的 segments 表为准，按集合精确清理其 segment 目录；
      另提供孤儿扫描作为兜底（覆盖历史残留与进程中断导致的半删除状态）。
约束：只删除「目录名是 UUID 且未被任何 segment 引用」的目录，其余内容一律不碰。
"""
import os
import re
import shutil
import sqlite3
import stat
import time

from config.settings import CHROMA_PERSIST_DIR

_UUID_PATTERN = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")


def db_path(persist_dir: str = None) -> str:
    return os.path.join(persist_dir or CHROMA_PERSIST_DIR, "chroma.sqlite3")


def _connect(persist_dir: str = None):
    path = db_path(persist_dir)
    if not os.path.exists(path):
        return None
    return sqlite3.connect(path, timeout=5)


def get_collection_segment_ids(collection_name: str, persist_dir: str = None) -> list:
    """查询集合对应的 segment id 列表（向量索引与元数据 segment 都会返回）"""
    conn = _connect(persist_dir)
    if conn is None:
        return []
    try:
        rows = conn.execute(
            "select s.id from segments s join collections c on s.collection = c.id where c.name = ?",
            (collection_name,),
        ).fetchall()
        return [row[0] for row in rows]
    except sqlite3.Error:
        return []
    finally:
        conn.close()


def get_referenced_segment_ids(persist_dir: str = None) -> set:
    """当前数据库中被引用的全部 segment id"""
    conn = _connect(persist_dir)
    if conn is None:
        return set()
    try:
        return {row[0] for row in conn.execute("select id from segments")}
    except sqlite3.Error:
        return set()
    finally:
        conn.close()


def list_segment_dirs(persist_dir: str = None) -> list:
    """持久化目录下符合 UUID 命名的子目录（Chroma 的 segment 目录）"""
    root = persist_dir or CHROMA_PERSIST_DIR
    if not os.path.isdir(root):
        return []
    return [
        name for name in os.listdir(root)
        if _UUID_PATTERN.match(name) and os.path.isdir(os.path.join(root, name))
    ]


def release_chroma_handles() -> bool:
    """
    释放 chromadb 内部系统缓存（PersistentClient 底层按路径共享同一实例）
    不释放的话，Windows 上 segment 目录会被进程长期占用，删除必然失败
    """
    try:
        from chromadb.api.shared_system_client import SharedSystemClient
        SharedSystemClient.clear_system_cache()
        return True
    except Exception:
        return False


def _remove_dir(path: str, retries: int = 5) -> bool:
    """删除目录，兼容 Windows 下句柄未及时释放的占用情况"""
    def _on_error(func, target, _exc):
        try:
            os.chmod(target, stat.S_IWRITE)
            func(target)
        except OSError:
            pass

    for attempt in range(retries):
        try:
            shutil.rmtree(path, onerror=_on_error)
        except OSError:
            pass
        if not os.path.exists(path):
            return True
        time.sleep(0.3 * (attempt + 1))
    return False


def remove_segment_dirs(segment_ids, persist_dir: str = None) -> dict:
    """按 segment id 删除对应目录（只处理 UUID 命名的目录）"""
    root = persist_dir or CHROMA_PERSIST_DIR
    removed, failed = [], []
    for seg_id in segment_ids:
        if not _UUID_PATTERN.match(seg_id):
            continue
        path = os.path.join(root, seg_id)
        if not os.path.isdir(path):
            continue
        if _remove_dir(path):
            removed.append(seg_id)
        else:
            failed.append(seg_id)
    return {"removed": removed, "failed": failed}


def sweep_orphan_segments(persist_dir: str = None) -> dict:
    """扫描并删除未被任何 segment 引用的 UUID 目录"""
    referenced = get_referenced_segment_ids(persist_dir)
    orphans = [name for name in list_segment_dirs(persist_dir) if name not in referenced]
    result = remove_segment_dirs(orphans, persist_dir)
    return {
        "orphan_found": len(orphans),
        "removed": result["removed"],
        "failed": result["failed"],
    }


def collect_segment_ids_for_delete(collection_name: str, persist_dir: str = None) -> list:
    """删除前记录集合的 segment id（删除后再查就查不到了）"""
    return get_collection_segment_ids(collection_name, persist_dir)
