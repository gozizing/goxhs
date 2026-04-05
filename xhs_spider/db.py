# encoding: utf-8
"""
小红书数据采集框架 - SQLite数据库模块
结构化存储笔记、评论数据，支持推送队列和搜索记录管理
"""
import sqlite3
import json
import time
import threading
from pathlib import Path
from loguru import logger

from xhs_spider.config import DB_PATH, ensure_dirs, SEARCH_PROGRESS_EXPIRE


def _clean_nbsp(text: str) -> str:
    """清除NBSP（不间断空格 \xa0）及其他不可见字符"""
    if not text or not isinstance(text, str):
        return text
    # 替换NBSP为普通空格
    text = text.replace('\xa0', ' ')
    # 替换其他常见不可见字符
    text = text.replace('\u200b', '')  # 零宽空格
    text = text.replace('\ufeff', '')  # BOM
    return text


class XhsDB:
    """SQLite数据库管理，线程安全"""

    _local = threading.local()

    def __init__(self, db_path: str = None):
        self.db_path = str(db_path or DB_PATH)
        ensure_dirs()
        self._init_db()

    def _get_conn(self) -> sqlite3.Connection:
        """每个线程使用独立连接"""
        if not hasattr(self._local, 'conn') or self._local.conn is None:
            self._local.conn = sqlite3.connect(self.db_path)
            self._local.conn.row_factory = sqlite3.Row
            self._local.conn.execute("PRAGMA journal_mode=WAL")
            self._local.conn.execute("PRAGMA foreign_keys=ON")
        return self._local.conn

    def _init_db(self):
        """初始化数据库表"""
        conn = self._get_conn()
        conn.executescript("""
            -- 笔记数据（核心表）
            CREATE TABLE IF NOT EXISTS notes (
                note_id TEXT PRIMARY KEY,
                note_url TEXT,
                title TEXT,
                content TEXT,
                note_type TEXT,
                tags TEXT,
                liked_count INTEGER DEFAULT 0,
                collected_count INTEGER DEFAULT 0,
                comment_count INTEGER DEFAULT 0,
                share_count INTEGER DEFAULT 0,
                user_id TEXT,
                nickname TEXT,
                ip_location TEXT,
                upload_time TEXT,
                city TEXT,
                query_keyword TEXT,
                fetch_time TEXT DEFAULT (datetime('now', 'localtime')),
                last_detail_fetch TEXT,
                raw_json TEXT
            );

            -- 评论数据
            CREATE TABLE IF NOT EXISTS comments (
                comment_id TEXT PRIMARY KEY,
                note_id TEXT NOT NULL,
                parent_comment_id TEXT DEFAULT '',
                user_id TEXT,
                nickname TEXT,
                content TEXT,
                like_count INTEGER DEFAULT 0,
                ip_location TEXT,
                upload_time TEXT,
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                FOREIGN KEY (note_id) REFERENCES notes(note_id)
            );

            -- 数据推送队列（含版本号，用于增量推送）
            CREATE TABLE IF NOT EXISTS push_queue (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                note_id TEXT NOT NULL UNIQUE,
                status TEXT DEFAULT 'pending',
                priority INTEGER DEFAULT 0,
                data_version INTEGER DEFAULT 1,
                push_version INTEGER DEFAULT 0,
                push_result TEXT,
                push_error TEXT,
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                processed_at TEXT,
                FOREIGN KEY (note_id) REFERENCES notes(note_id)
            );

            -- 搜索记录（合并搜索任务和搜索进度）
            CREATE TABLE IF NOT EXISTS search_records (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                city TEXT NOT NULL DEFAULT '',
                keyword TEXT NOT NULL DEFAULT '',
                scene TEXT DEFAULT '',
                query_text TEXT NOT NULL,
                sort_type INTEGER DEFAULT 0,
                notes_found INTEGER DEFAULT 0,
                max_page_reached INTEGER DEFAULT 0,
                has_more INTEGER DEFAULT 1,
                total_notes_found INTEGER DEFAULT 0,
                new_notes_found INTEGER DEFAULT 0,
                status TEXT DEFAULT 'pending',
                created_at TEXT DEFAULT (datetime('now', 'localtime')),
                last_search_at TEXT DEFAULT (datetime('now', 'localtime')),
                UNIQUE(query_text, sort_type)
            );

            -- 创建索引
            CREATE INDEX IF NOT EXISTS idx_notes_city ON notes(city);
            CREATE INDEX IF NOT EXISTS idx_notes_fetch_time ON notes(last_detail_fetch);
            CREATE INDEX IF NOT EXISTS idx_push_queue_status ON push_queue(status);
            CREATE INDEX IF NOT EXISTS idx_push_queue_version ON push_queue(data_version, push_version);
            CREATE INDEX IF NOT EXISTS idx_comments_note_id ON comments(note_id);
            CREATE INDEX IF NOT EXISTS idx_search_records_query ON search_records(query_text);
            CREATE INDEX IF NOT EXISTS idx_search_records_city ON search_records(city);
        """)
        conn.commit()
        logger.info(f"数据库初始化完成: {self.db_path}")

    # ================================================================
    # 搜索记录
    # ================================================================
    def add_search_record(self, city: str, keyword: str, scene: str,
                          query_text: str, sort_type: int = 0) -> int:
        """添加/更新搜索记录，返回记录ID"""
        conn = self._get_conn()
        cursor = conn.execute("""
            INSERT INTO search_records (city, keyword, scene, query_text, sort_type)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(query_text, sort_type) DO UPDATE SET
                city=excluded.city, keyword=excluded.keyword, scene=excluded.scene,
                last_search_at=datetime('now','localtime')
        """, (city, keyword, scene, query_text, sort_type))
        conn.commit()
        # 获取ID（ON CONFLICT 更新时 lastrowid 可能为0）
        if cursor.lastrowid:
            return cursor.lastrowid
        row = conn.execute(
            "SELECT id FROM search_records WHERE query_text=? AND sort_type=?",
            (query_text, sort_type)
        ).fetchone()
        return row['id'] if row else 0

    def update_search_record(self, record_id: int, notes_found: int, status: str = 'done'):
        conn = self._get_conn()
        conn.execute(
            "UPDATE search_records SET notes_found=?, status=? WHERE id=?",
            (notes_found, status, record_id)
        )
        conn.commit()

    def get_search_progress(self, query_text: str, sort_type: int) -> dict:
        """获取某个query+sort_type的搜索进度，过期则返回None"""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT * FROM search_records WHERE query_text=? AND sort_type=?",
            (query_text, sort_type)
        ).fetchone()
        if not row:
            return None
        progress = dict(row)
        # 检查是否过期
        last_at = progress.get('last_search_at', '')
        if last_at:
            from datetime import datetime
            try:
                last_time = datetime.strptime(last_at, '%Y-%m-%d %H:%M:%S')
                elapsed = (datetime.now() - last_time).total_seconds()
                if elapsed > SEARCH_PROGRESS_EXPIRE:
                    logger.debug(
                        f"[搜索进度] query='{query_text}' sort={sort_type} "
                        f"已过期({elapsed:.0f}s > {SEARCH_PROGRESS_EXPIRE}s)，视为无进度"
                    )
                    return None
            except (ValueError, TypeError):
                pass
        return progress

    def update_search_progress(self, query_text: str, sort_type: int,
                               max_page: int, has_more: bool,
                               total_found: int, new_found: int):
        """更新搜索进度（过期则重置，未过期则累加）"""
        conn = self._get_conn()
        existing = self.get_search_progress(query_text, sort_type)
        if existing:
            conn.execute("""
                UPDATE search_records SET
                    max_page_reached=MAX(max_page_reached, ?),
                    has_more=?,
                    total_notes_found=total_notes_found + ?,
                    new_notes_found=new_notes_found + ?,
                    last_search_at=datetime('now','localtime')
                WHERE query_text=? AND sort_type=?
            """, (max_page, int(has_more), total_found, new_found,
                  query_text, sort_type))
        else:
            conn.execute(
                "DELETE FROM search_records WHERE query_text=? AND sort_type=?",
                (query_text, sort_type)
            )
            conn.execute("""
                INSERT INTO search_records (query_text, sort_type, max_page_reached,
                    has_more, total_notes_found, new_notes_found, last_search_at)
                VALUES (?, ?, ?, ?, ?, ?, datetime('now','localtime'))
            """, (query_text, sort_type, max_page, int(has_more), total_found, new_found))
        conn.commit()

    def get_best_sort_type_for_query(self, query_text: str) -> int:
        """
        选择最优排序方式：优先选没用过/已过期的sort_type，
        其次选has_more=1且max_page最小的（还有新数据可翻）
        sort_type: 0=综合, 1=最新, 2=最热
        """
        used = {}
        for st in [0, 1, 2]:
            progress = self.get_search_progress(query_text, st)
            if progress:
                used[st] = progress

        for st in [0, 1, 2]:
            if st not in used:
                return st

        best_st, best_page = None, 999
        for st, info in used.items():
            if info['has_more'] and info['max_page_reached'] < best_page:
                best_st = st
                best_page = info['max_page_reached']

        if best_st is not None:
            return best_st

        return 1

    def get_start_page_for_query(self, query_text: str, sort_type: int) -> int:
        """获取下次搜索应从哪一页开始"""
        progress = self.get_search_progress(query_text, sort_type)
        if not progress:
            return 1
        if not progress['has_more']:
            return 1
        return progress['max_page_reached'] + 1

    def is_note_in_db(self, note_id: str) -> bool:
        """判断笔记是否已存在于数据库"""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT 1 FROM notes WHERE note_id=? LIMIT 1", (note_id,)
        ).fetchone()
        return row is not None

    def filter_new_note_ids(self, note_ids: list) -> set:
        """批量检查，返回不在数据库中的note_id集合"""
        if not note_ids:
            return set()
        conn = self._get_conn()
        placeholders = ','.join('?' * len(note_ids))
        rows = conn.execute(
            f"SELECT note_id FROM notes WHERE note_id IN ({placeholders})",
            note_ids
        ).fetchall()
        existing = {row['note_id'] for row in rows}
        return set(note_ids) - existing

    # ================================================================
    # 笔记数据
    # ================================================================
    def upsert_note(self, note: dict):
        """插入或更新笔记数据"""
        conn = self._get_conn()
        tags_str = json.dumps(note.get('tags', []), ensure_ascii=False) if isinstance(note.get('tags'),
                                                                                      list) else note.get('tags', '[]')

        # 清理NBSP及不可见字符
        title = _clean_nbsp(note.get('title', ''))
        content = _clean_nbsp(note.get('desc', ''))
        nickname = _clean_nbsp(note.get('nickname', ''))
        ip_location = _clean_nbsp(note.get('ip_location', ''))

        conn.execute("""
            INSERT INTO notes (note_id, note_url, title, content, note_type, tags,
                liked_count, collected_count, comment_count, share_count,
                user_id, nickname, ip_location, upload_time, city, query_keyword,
                fetch_time, raw_json)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, datetime('now','localtime'), ?)
            ON CONFLICT(note_id) DO UPDATE SET
                title=excluded.title,
                content=excluded.content,
                tags=excluded.tags,
                liked_count=excluded.liked_count,
                collected_count=excluded.collected_count,
                comment_count=excluded.comment_count,
                share_count=excluded.share_count,
                ip_location=excluded.ip_location,
                fetch_time=datetime('now','localtime'),
                raw_json=excluded.raw_json
        """, (
            note.get('note_id'),
            note.get('note_url'),
            title,
            content,
            note.get('note_type'),
            tags_str,
            note.get('liked_count', 0),
            note.get('collected_count', 0),
            note.get('comment_count', 0),
            note.get('share_count', 0),
            note.get('user_id'),
            nickname,
            ip_location,
            note.get('upload_time'),
            note.get('city', ''),
            note.get('query_keyword', ''),
            json.dumps(note, ensure_ascii=False, default=str),
        ))
        conn.commit()

    def update_note_detail_fetch_time(self, note_id: str):
        """更新笔记详情拉取时间"""
        conn = self._get_conn()
        conn.execute(
            "UPDATE notes SET last_detail_fetch=datetime('now','localtime') WHERE note_id=?",
            (note_id,)
        )
        conn.commit()

    def get_note_last_detail_fetch(self, note_id: str):
        """获取笔记上次详情拉取时间，返回Unix时间戳或None"""
        conn = self._get_conn()
        row = conn.execute(
            "SELECT last_detail_fetch FROM notes WHERE note_id=?",
            (note_id,)
        ).fetchone()
        if row and row['last_detail_fetch']:
            try:
                import datetime
                dt = datetime.datetime.strptime(row['last_detail_fetch'], "%Y-%m-%d %H:%M:%S")
                return dt.timestamp()
            except Exception:
                return None
        return None

    def should_fetch_detail(self, note_id: str, interval_seconds: int) -> bool:
        """判断是否应该拉取该笔记的详情"""
        last_fetch = self.get_note_last_detail_fetch(note_id)
        if last_fetch is None:
            return True
        return (time.time() - last_fetch) >= interval_seconds

    def get_note(self, note_id: str) -> dict:
        conn = self._get_conn()
        row = conn.execute("SELECT * FROM notes WHERE note_id=?", (note_id,)).fetchone()
        return dict(row) if row else None

    def get_notes(self, city: str = None, limit: int = None, offset: int = 0) -> list:
        conn = self._get_conn()
        query = "SELECT * FROM notes"
        params = []
        if city:
            query += " WHERE city=?"
            params.append(city)
        query += " ORDER BY fetch_time DESC"
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def get_notes_by_city(self, city: str, limit: int = 100) -> list:
        return self.get_notes(city=city, limit=limit, offset=0)

    def iter_notes(self, city: str = None, limit: int = None, batch_size: int = 200):
        fetched = 0
        offset = 0
        while True:
            if limit is not None:
                remaining = limit - fetched
                if remaining <= 0:
                    break
                current_limit = min(batch_size, remaining)
            else:
                current_limit = batch_size
            batch = self.get_notes(city=city, limit=current_limit, offset=offset)
            if not batch:
                break
            for row in batch:
                yield row
            fetched += len(batch)
            offset += len(batch)
            if len(batch) < current_limit:
                break

    def get_notes_count(self, city: str = None) -> int:
        conn = self._get_conn()
        if city:
            row = conn.execute("SELECT COUNT(*) as cnt FROM notes WHERE city=?", (city,)).fetchone()
        else:
            row = conn.execute("SELECT COUNT(*) as cnt FROM notes").fetchone()
        return row['cnt']

    # ================================================================
    # 评论数据
    # ================================================================
    def upsert_comment(self, comment: dict):
        """插入或更新单条评论"""
        conn = self._get_conn()
        nickname = _clean_nbsp(comment.get('nickname', ''))
        content = _clean_nbsp(comment.get('content', ''))
        ip_location = _clean_nbsp(comment.get('ip_location', ''))
        conn.execute("""
            INSERT INTO comments (comment_id, note_id, parent_comment_id,
                user_id, nickname, content, like_count, ip_location, upload_time)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(comment_id) DO UPDATE SET
                content=excluded.content,
                like_count=excluded.like_count
        """, (
            comment['comment_id'],
            comment['note_id'],
            comment.get('parent_comment_id', ''),
            comment.get('user_id', ''),
            nickname, content,
            comment.get('like_count', 0),
            ip_location,
            comment.get('upload_time', ''),
        ))
        conn.commit()

    def upsert_comments_batch(self, comments: list):
        """批量插入评论"""
        conn = self._get_conn()
        for c in comments:
            nickname = _clean_nbsp(c.get('nickname', ''))
            content = _clean_nbsp(c.get('content', ''))
            ip_location = _clean_nbsp(c.get('ip_location', ''))
            conn.execute("""
                INSERT INTO comments (comment_id, note_id, parent_comment_id,
                    user_id, nickname, content, like_count, ip_location, upload_time)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(comment_id) DO UPDATE SET
                    content=excluded.content,
                    like_count=excluded.like_count
            """, (
                c['comment_id'],
                c['note_id'],
                c.get('parent_comment_id', ''),
                c.get('user_id', ''),
                nickname, content,
                c.get('like_count', 0),
                ip_location,
                c.get('upload_time', ''),
            ))
        conn.commit()

    def get_comments_by_note(self, note_id: str) -> list:
        """获取笔记的全部评论"""
        return self.get_comments(note_id=note_id)

    def get_comments(self, note_id: str = None, limit: int = None,
                     offset: int = 0, hierarchy: bool = False) -> list:
        conn = self._get_conn()
        query = "SELECT * FROM comments"
        params = []
        if note_id:
            query += " WHERE note_id=?"
            params.append(note_id)
        if hierarchy:
            query += (
                " ORDER BY "
                "CASE WHEN parent_comment_id='' THEN comment_id ELSE parent_comment_id END ASC, "
                "CASE WHEN parent_comment_id='' THEN 0 ELSE 1 END ASC, "
                "upload_time ASC, like_count DESC"
            )
        else:
            query += " ORDER BY like_count DESC, upload_time ASC"
        if limit is not None:
            query += " LIMIT ? OFFSET ?"
            params.extend([limit, offset])
        rows = conn.execute(query, params).fetchall()
        return [dict(r) for r in rows]

    def iter_comments(self, note_id: str = None, limit: int = None,
                      batch_size: int = 500, hierarchy: bool = False):
        fetched = 0
        offset = 0
        while True:
            if limit is not None:
                remaining = limit - fetched
                if remaining <= 0:
                    break
                current_limit = min(batch_size, remaining)
            else:
                current_limit = batch_size
            batch = self.get_comments(
                note_id=note_id,
                limit=current_limit,
                offset=offset,
                hierarchy=hierarchy,
            )
            if not batch:
                break
            for row in batch:
                yield row
            fetched += len(batch)
            offset += len(batch)
            if len(batch) < current_limit:
                break

    def get_comments_count(self, note_id: str = None) -> int:
        conn = self._get_conn()
        if note_id:
            return conn.execute(
                "SELECT COUNT(*) as cnt FROM comments WHERE note_id=?", (note_id,)
            ).fetchone()['cnt']
        return conn.execute("SELECT COUNT(*) as cnt FROM comments").fetchone()['cnt']

    # ================================================================
    # 数据推送队列（支持版本号增量推送）
    # ================================================================
    def enqueue_for_push(self, note_id: str, priority: int = 0):
        """将笔记加入推送队列（重复入队时递增data_version）"""
        conn = self._get_conn()
        conn.execute("""
            INSERT INTO push_queue (note_id, priority, data_version, push_version)
            VALUES (?, ?, 1, 0)
            ON CONFLICT(note_id) DO UPDATE SET
                data_version = data_version + 1,
                status = CASE WHEN push_version < data_version THEN 'pending' ELSE status END,
                priority = MAX(priority, excluded.priority)
        """, (note_id, priority))
        conn.commit()

    def get_pending_push_notes(self, limit: int = 50) -> list:
        """获取待推送的笔记（status=pending 或 数据版本 > 已推送版本）"""
        conn = self._get_conn()
        rows = conn.execute("""
            SELECT q.note_id, q.priority, q.data_version, q.push_version,
                   n.title, n.content, n.tags, n.city, n.ip_location,
                   n.note_url, n.upload_time, n.liked_count, n.collected_count,
                   n.comment_count, n.share_count
            FROM push_queue q
            JOIN notes n ON q.note_id = n.note_id
            WHERE q.status = 'pending' OR q.data_version > q.push_version
            ORDER BY q.priority DESC, q.created_at ASC
            LIMIT ?
        """, (limit,)).fetchall()
        return [dict(r) for r in rows]

    def mark_push_done(self, note_id: str, result: str = None):
        """标记推送成功"""
        conn = self._get_conn()
        conn.execute("""
            UPDATE push_queue SET
                status='done',
                push_version=data_version,
                push_result=?,
                push_error=NULL,
                processed_at=datetime('now','localtime')
            WHERE note_id=?
        """, (result, note_id))
        conn.commit()

    def mark_push_error(self, note_id: str, error: str = None):
        """标记推送失败"""
        conn = self._get_conn()
        conn.execute("""
            UPDATE push_queue SET
                status='error',
                push_error=?,
                processed_at=datetime('now','localtime')
            WHERE note_id=?
        """, (error, note_id))
        conn.commit()

    def get_push_queue_stats(self) -> dict:
        conn = self._get_conn()
        pending = conn.execute(
            "SELECT COUNT(*) as cnt FROM push_queue WHERE status='pending'"
        ).fetchone()['cnt']
        need_push = conn.execute(
            "SELECT COUNT(*) as cnt FROM push_queue WHERE data_version > push_version"
        ).fetchone()['cnt']
        done = conn.execute(
            "SELECT COUNT(*) as cnt FROM push_queue WHERE status='done' AND data_version <= push_version"
        ).fetchone()['cnt']
        error_count = conn.execute(
            "SELECT COUNT(*) as cnt FROM push_queue WHERE status='error'"
        ).fetchone()['cnt']
        return {"pending": pending, "need_push": need_push, "done": done, "error": error_count}

    # ================================================================
    # 统计
    # ================================================================
    def get_stats(self) -> dict:
        conn = self._get_conn()
        notes_count = conn.execute("SELECT COUNT(*) as cnt FROM notes").fetchone()['cnt']
        comments_total = self.get_comments_count()
        cities = conn.execute("SELECT DISTINCT city FROM notes WHERE city != ''").fetchall()
        push_stats = self.get_push_queue_stats()
        return {
            "总笔记数": notes_count,
            "评论总数": comments_total,
            "已覆盖城市": [r['city'] for r in cities],
            "推送队列": push_stats,
        }

    def close(self):
        if hasattr(self._local, 'conn') and self._local.conn:
            self._local.conn.close()
            self._local.conn = None
