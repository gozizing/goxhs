# encoding: utf-8
"""
小红书数据采集框架 - 数据结构化模块
"""
import re
import json


def parse_note(note_info: dict, city: str = '', keyword: str = '') -> dict:
    """
    将笔记原始数据解析为结构化格式

    :param note_info: handle_note_info() 返回的笔记数据
    :param city: 搜索城市
    :param keyword: 搜索关键词
    :return: 结构化笔记 dict
    """
    title = note_info.get('title', '') or ''
    desc = note_info.get('desc', '') or ''
    tags = note_info.get('tags', []) or []
    if isinstance(tags, str):
        try:
            tags = json.loads(tags)
        except Exception:
            tags = [tags]

    return {
        "note_id": note_info.get('note_id', ''),
        "city": city or note_info.get('city', ''),
        "query_keyword": keyword or note_info.get('query_keyword', ''),
        "title": title,
        "content": _clean_text(desc),
        "tags": tags,
        "ip_location": note_info.get('ip_location', ''),
        "note_url": note_info.get('note_url', ''),
        "upload_time": note_info.get('upload_time', ''),
        "liked_count": note_info.get('liked_count', 0),
        "collected_count": note_info.get('collected_count', 0),
        "comment_count": note_info.get('comment_count', 0),
    }


def parse_comment(comment_raw: dict, note_id: str) -> tuple:
    """
    解析单条评论（含递归处理二级评论）

    :return: (评论dict, 子评论list)
    """
    content = comment_raw.get('content', '') or ''
    sub_comments = comment_raw.get('sub_comments', []) or []

    create_time = comment_raw.get('create_time', 0)
    if create_time:
        from xhs_utils.data_util import timestamp_to_str
        upload_time = timestamp_to_str(create_time)
    else:
        upload_time = ''

    ip_location = comment_raw.get('ip_location', '') or ''
    user_info = comment_raw.get('user_info', {}) or {}
    like_count = comment_raw.get('like_count', 0) or 0

    result = {
        'comment_id': comment_raw.get('id', ''),
        'note_id': note_id,
        'parent_comment_id': '',
        'user_id': user_info.get('user_id', ''),
        'nickname': user_info.get('nickname', ''),
        'content': content,
        'like_count': like_count,
        'ip_location': ip_location,
        'upload_time': upload_time,
    }

    # 递归处理二级评论（回复）
    parsed_sub = []
    for sub in sub_comments:
        sub_result, sub_nested = parse_comment(sub, note_id)
        sub_result['parent_comment_id'] = result['comment_id']
        parsed_sub.append(sub_result)
        parsed_sub.extend(sub_nested)

    return result, parsed_sub


def parse_comments_batch(comments_raw: list, note_id: str) -> list:
    """
    批量解析评论列表（含二级评论），返回扁平化列表
    """
    all_comments = []
    for comment_raw in comments_raw:
        parsed, sub_parsed = parse_comment(comment_raw, note_id)
        all_comments.append(parsed)
        all_comments.extend(sub_parsed)
    return all_comments


def _clean_text(text: str) -> str:
    """清洗文本：去除特殊字符、多余空白"""
    if not text:
        return ""
    text = re.sub(
        r'[^\u4e00-\u9fa5\u3000-\u303fA-Za-z0-9\s，。！？、：；\u201c\u201d\u2018\u2019（）【】《》\x2d.,!?:;()\[\]@#&*+/]', '',
        text)
    text = re.sub(r'\s+', ' ', text).strip()
    return text
