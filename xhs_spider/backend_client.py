# encoding: utf-8
"""
小红书数据采集框架 - 数据后台推送客户端
将采集到的笔记及评论数据批量推送给外部数据后台

接口约定（供数据后台参考实现）:

POST /push
请求体:
{
    "items": [
        {
            "note_id": "xxx",
            "city": "深圳",
            "title": "笔记标题...",
            "content": "完整正文...",
            "tags": ["标签1", "标签2"],
            "ip_location": "广东",
            "note_url": "https://...",
            "upload_time": "2026-01-01 12:00:00",
            "engagement": {
                "liked_count": 100,
                "collected_count": 50,
                "comment_count": 25,
                "share_count": 10
            },
            "comments": [
                {
                    "comment_id": "cid_1",
                    "content": "一级评论内容",
                    "nickname": "用户A",
                    "like_count": 5,
                    "ip_location": "广东",
                    "upload_time": "2026-01-01 12:05:00",
                    "replies": [
                        {
                            "comment_id": "cid_2",
                            "content": "二级回复内容",
                            "nickname": "用户B",
                            "like_count": 2,
                            "ip_location": "北京",
                            "upload_time": "2026-01-01 12:10:00",
                            "replies": []
                        }
                    ]
                }
            ]
        }
    ]
}

说明：
- comments 为树型结构，一级评论包含 replies 数组
- replies 为该评论的所有子回复（递归结构）
- 按点赞数降序、时间升序排列

期望响应:
{
    "success": true,
    "data": [
        { "note_id": "xxx", "status": "ok" },
        { "note_id": "yyy", "status": "error", "msg": "..." }
    ]
}
"""
import requests
from loguru import logger

from xhs_spider.config import DATA_BACKEND


class BackendClient:
    """数据后台推送客户端"""

    def __init__(self):
        cfg = DATA_BACKEND
        self.base_url = cfg["base_url"]
        self.health_url = self.base_url + cfg["health_endpoint"]
        self.push_url = self.base_url + cfg["push_endpoint"]
        self.api_key = cfg["api_key"]
        self.timeout = cfg["timeout"]
        self.batch_size = cfg["batch_size"]
        self.enabled = cfg["enabled"]

    def _headers(self) -> dict:
        headers = {
            "Content-Type": "application/json",
            "Accept": "application/json",
        }
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        return headers

    def is_available(self) -> bool:
        """检查数据后台是否可用"""
        if not self.enabled:
            return False
        try:
            resp = requests.get(
                self.health_url,
                headers=self._headers(),
                timeout=5
            )
            return resp.status_code == 200
        except Exception:
            return False

    def push_batch(self, items: list) -> list:
        """
        批量推送笔记数据（含评论）给数据后台
        :param items: 推送数据列表，每项包含笔记+评论
        :return: 后台返回的处理结果列表，每项含 note_id + status
        """
        if not self.enabled:
            logger.debug("[推送客户端] 未启用，跳过")
            return []

        results = []
        for i in range(0, len(items), self.batch_size):
            batch = items[i:i + self.batch_size]
            try:
                resp = requests.post(
                    self.push_url,
                    headers=self._headers(),
                    json={"items": batch},
                    timeout=self.timeout * 2
                )
                if resp.status_code == 200:
                    result = resp.json()
                    if result.get("success"):
                        batch_results = result.get("data", [])
                        results.extend(batch_results)
                        logger.info(f"[推送客户端] 批量成功 {len(batch_results)} 条")
                    else:
                        logger.warning(f"[推送客户端] 批量失败: {result.get('msg')}")
                        # 把本批全标记为失败
                        for item in batch:
                            results.append({
                                "note_id": item.get("note_id", ""),
                                "status": "error",
                                "msg": result.get("msg", "后台返回失败"),
                            })
                else:
                    logger.warning(f"[推送客户端] HTTP {resp.status_code}: {resp.text[:200]}")
                    for item in batch:
                        results.append({
                            "note_id": item.get("note_id", ""),
                            "status": "error",
                            "msg": f"HTTP {resp.status_code}",
                        })
            except requests.Timeout:
                logger.warning(f"[推送客户端] 批量超时")
                for item in batch:
                    results.append({"note_id": item.get("note_id", ""), "status": "error", "msg": "超时"})
            except requests.ConnectionError:
                logger.warning(f"[推送客户端] 无法连接: {self.base_url}")
                for item in batch:
                    results.append({"note_id": item.get("note_id", ""), "status": "error", "msg": "无法连接"})
            except Exception as e:
                logger.error(f"[推送客户端] 异常: {e}")
                for item in batch:
                    results.append({"note_id": item.get("note_id", ""), "status": "error", "msg": str(e)})

        return results


def build_comment_tree(comments: list) -> list:
    """
    将扁平评论列表转换为树型结构
    :param comments: 扁平评论列表（含 parent_comment_id）
    :return: 树型评论列表（一级评论，每个含 replies 数组）
    """
    if not comments:
        return []

    # 构建评论字典和子评论映射
    comment_dict = {}
    children_map = {}

    for c in comments:
        cid = c.get('comment_id', '')
        parent_id = c.get('parent_comment_id', '')

        # 构建评论节点
        comment_node = {
            "comment_id": cid,
            "content": c.get('content', ''),
            "nickname": c.get('nickname', ''),
            "like_count": c.get('like_count', 0),
            "ip_location": c.get('ip_location', ''),
            "upload_time": c.get('upload_time', ''),
            "replies": []
        }
        comment_dict[cid] = comment_node

        # 建立父子关系映射
        if parent_id:
            if parent_id not in children_map:
                children_map[parent_id] = []
            children_map[parent_id].append(cid)

    # 递归构建树
    def build_tree(comment_id: str):
        node = comment_dict.get(comment_id)
        if not node:
            return None
        child_ids = children_map.get(comment_id, [])
        for child_id in child_ids:
            child_node = build_tree(child_id)
            if child_node:
                node['replies'].append(child_node)
        return node

    # 找出所有一级评论（没有父评论的）
    root_comments = []
    for c in comments:
        if not c.get('parent_comment_id', ''):
            tree_node = build_tree(c.get('comment_id', ''))
            if tree_node:
                root_comments.append(tree_node)

    return root_comments


def build_push_data(note: dict, comments: list = None) -> dict:
    """
    构建推送数据项（笔记+树型评论）
    :param note: 笔记数据 dict
    :param comments: 扁平评论列表（含 parent_comment_id）
    :return: 推送数据结构（评论为树型）
    """
    # 将扁平评论转换为树型结构
    comments_tree = build_comment_tree(comments) if comments else []

    # tags 可能是 JSON 字符串，需要兼容处理
    tags = note.get("tags", [])
    if isinstance(tags, str):
        try:
            import json
            tags = json.loads(tags)
        except Exception:
            tags = [tags] if tags else []

    return {
        "note_id": note.get("note_id", ""),
        "city": note.get("city", ""),
        "query_keyword": note.get("query_keyword", ""),
        "title": note.get("title", ""),
        "content": note.get("content", ""),
        "tags": tags,
        "ip_location": note.get("ip_location", ""),
        "note_url": note.get("note_url", ""),
        "upload_time": note.get("upload_time", ""),
        "engagement": {
            "liked_count": note.get("liked_count", 0),
            "collected_count": note.get("collected_count", 0),
            "comment_count": note.get("comment_count", 0),
            "share_count": note.get("share_count", 0),
        },
        "comments": comments_tree,
    }
