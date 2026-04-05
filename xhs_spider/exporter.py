# encoding: utf-8
"""
小红书数据采集框架 - 数据导出模块
支持导出笔记、评论到Excel，以及待推送数据到JSON
导出路径: datas/export_<date>.xlsx
"""
import json
import time
import openpyxl
from loguru import logger

from xhs_spider.config import DATA_DIR, ensure_dirs
from xhs_spider.db import XhsDB


class XhsExporter:
    """数据导出器"""

    def __init__(self, db: XhsDB):
        self.db = db
        ensure_dirs()

    def _normalize_limit(self, limit: int = None) -> int:
        if limit is None:
            return None
        return None if limit <= 0 else limit

    def _new_workbook(self):
        return openpyxl.Workbook(write_only=True)

    def _append_note_row(self, ws, note: dict):
        ws.append([
            note.get('note_id', ''),
            note.get('title', ''),
            (note.get('content', '') or '')[:500],
            note.get('note_type', ''),
            note.get('tags', ''),
            note.get('liked_count', 0),
            note.get('collected_count', 0),
            note.get('comment_count', 0),
            note.get('share_count', 0),
            note.get('user_id', ''),
            note.get('nickname', ''),
            note.get('ip_location', ''),
            note.get('city', ''),
            note.get('query_keyword', ''),
            note.get('upload_time', ''),
            note.get('fetch_time', ''),
            note.get('last_detail_fetch', ''),
            note.get('note_url', ''),
        ])

    def _append_comment_row(self, ws, comment: dict, note: dict = None):
        parent_comment_id = comment.get('parent_comment_id', '')
        level = 2 if parent_comment_id else 1
        ws.append([
            comment.get('comment_id', ''),
            comment.get('note_id', ''),
            note.get('title', '') if note else '',
            parent_comment_id,
            level,
            comment.get('user_id', ''),
            comment.get('nickname', ''),
            (comment.get('content', '') or '')[:500],
            comment.get('like_count', 0),
            comment.get('ip_location', ''),
            comment.get('upload_time', ''),
        ])

    def _make_export_path(self, suffix: str = '') -> str:
        """生成导出文件路径: datas/export_<date>.xlsx"""
        tag = f"_{suffix}" if suffix else ""
        filename = f"export_{time.strftime('%Y%m%d')}{tag}.xlsx"
        return str(DATA_DIR / filename)

    def export_notes_to_excel(self, city: str = None, limit: int = 500) -> str:
        """导出笔记数据到Excel"""
        limit = self._normalize_limit(limit)
        note_iter = self.db.iter_notes(city=city, limit=limit, batch_size=200)
        first_note = next(note_iter, None)
        if not first_note:
            logger.warning("没有可导出的笔记数据")
            return ""

        file_path = self._make_export_path(city or "notes")

        wb = self._new_workbook()
        ws = wb.create_sheet("笔记数据")

        headers = [
            '笔记ID', '标题', '内容', '笔记类型', '标签',
            '点赞数', '收藏数', '评论数', '分享数',
            '用户ID', '昵称', 'IP归属地', '城市', '搜索关键词',
            '发布时间', '抓取时间', '上次详情拉取', '笔记URL'
        ]
        ws.append(headers)

        count = 0
        self._append_note_row(ws, first_note)
        count += 1
        for note in note_iter:
            self._append_note_row(ws, note)
            count += 1

        wb.save(file_path)
        logger.info(f"笔记数据已导出: {file_path} ({count} 条)")
        return file_path

    def export_comments_to_excel(self, note_id: str = None, limit: int = 500) -> str:
        """导出评论数据到Excel"""
        limit = self._normalize_limit(limit)
        comment_iter = self.db.iter_comments(note_id=note_id, limit=limit, batch_size=500, hierarchy=True)
        first_comment = next(comment_iter, None)
        if not first_comment:
            logger.warning("没有可导出的评论数据")
            return ""

        tag = f"comments_{note_id}" if note_id else "comments"
        file_path = self._make_export_path(tag)

        wb = self._new_workbook()
        ws = wb.create_sheet("评论数据")

        headers = [
            '评论ID', '笔记ID', '笔记标题', '父评论ID', '评论层级',
            '用户ID', '昵称', '评论内容', '点赞数', 'IP归属地', '发布时间'
        ]
        ws.append(headers)

        count = 0
        first_note = self.db.get_note(first_comment.get('note_id', ''))
        self._append_comment_row(ws, first_comment, first_note)
        count += 1
        note_cache = {first_comment.get('note_id', ''): first_note or {}}
        for c in comment_iter:
            current_note_id = c.get('note_id', '')
            current_note = note_cache.get(current_note_id)
            if current_note is None:
                current_note = self.db.get_note(current_note_id)
                note_cache[current_note_id] = current_note or {}
            self._append_comment_row(ws, c, current_note)
            count += 1

        wb.save(file_path)
        logger.info(f"评论数据已导出: {file_path} ({count} 条)")
        return file_path

    def export_notes_with_comments_to_excel(self, city: str = None, limit: int = 500) -> str:
        limit = self._normalize_limit(limit)
        note_iter = self.db.iter_notes(city=city, limit=limit, batch_size=100)
        first_note = next(note_iter, None)
        if not first_note:
            logger.warning("没有可导出的笔记数据")
            return ""

        file_path = self._make_export_path((city or "all") + "_notes_comments")
        wb = self._new_workbook()
        notes_ws = wb.create_sheet("笔记数据")
        comments_ws = wb.create_sheet("评论数据")

        notes_ws.append([
            '笔记ID', '标题', '内容', '笔记类型', '标签',
            '点赞数', '收藏数', '评论数', '分享数',
            '用户ID', '昵称', 'IP归属地', '城市', '搜索关键词',
            '发布时间', '抓取时间', '上次详情拉取', '笔记URL'
        ])
        comments_ws.append([
            '评论ID', '笔记ID', '笔记标题', '父评论ID', '评论层级',
            '用户ID', '昵称', '评论内容', '点赞数', 'IP归属地', '发布时间'
        ])

        note_count = 0
        comment_count = 0

        self._append_note_row(notes_ws, first_note)
        note_count += 1
        for comment in self.db.iter_comments(note_id=first_note.get('note_id', ''), batch_size=500, hierarchy=True):
            self._append_comment_row(comments_ws, comment, first_note)
            comment_count += 1

        for note in note_iter:
            self._append_note_row(notes_ws, note)
            note_count += 1
            for comment in self.db.iter_comments(note_id=note.get('note_id', ''), batch_size=500, hierarchy=True):
                self._append_comment_row(comments_ws, comment, note)
                comment_count += 1

        wb.save(file_path)
        logger.info(f"笔记+评论数据已导出: {file_path} (笔记 {note_count} 条, 评论 {comment_count} 条)")
        return file_path

    def export_push_queue_to_json(self, limit: int = 100) -> str:
        """导出待推送队列为JSON"""
        pending = self.db.get_pending_push_notes(limit)
        if not pending:
            logger.warning("推送队列为空")
            return ""

        push_batch = []
        for item in pending:
            push_batch.append({
                "note_id": item["note_id"],
                "city": item.get("city", ""),
                "title": item.get("title", ""),
                "content": (item.get("content", "") or "")[:2000],
                "tags": item.get("tags", ""),
                "ip_location": item.get("ip_location", ""),
            })

        filename = f"push_batch_{time.strftime('%Y%m%d_%H%M%S')}.json"
        file_path = str(DATA_DIR / filename)

        with open(file_path, 'w', encoding='utf-8') as f:
            json.dump(push_batch, f, ensure_ascii=False, indent=2)

        logger.info(f"待推送数据已导出: {file_path} ({len(push_batch)} 条)")
        return file_path

    def export_summary(self, city: str = None) -> str:
        """打印数据库汇总统计"""
        stats = self.db.get_stats()
        pq = stats['推送队列']
        summary_lines = [
            "=" * 50,
            "  数据采集 - 汇总统计",
            "=" * 50,
            f"  总笔记数: {stats['总笔记数']}",
            f"  评论总数: {stats['评论总数']}",
            f"  已覆盖城市: {', '.join(stats['已覆盖城市']) or '无'}",
            f"  推送队列 - 待推送: {pq.get('need_push', 0)}  待处理: {pq.get('pending', 0)}  已完成: {pq.get('done', 0)}  失败: {pq.get('error', 0)}",
        ]

        if city:
            city_count = self.db.get_notes_count(city)
            summary_lines.append(f"  [{city}] 笔记数: {city_count}")

        summary_lines.append("=" * 50)
        summary = "\n".join(summary_lines)
        logger.info(f"\n{summary}")
        return summary
