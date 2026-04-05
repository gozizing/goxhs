# encoding: utf-8
"""
小红书数据采集框架 - Cookie池管理
支持两种不可用状态：
  - expired（过期/永久失效）：登录过期、cookie无效等，不可自动恢复
  - blocked（风控/临时禁用）：触发频率限制等，冷却后可恢复
"""
import threading
from typing import Optional

from loguru import logger


class CookiePool:
    """线程安全的Cookie池，支持轮换、风控标记和过期标记"""

    def __init__(self, cookies: list):
        if not cookies:
            raise ValueError("Cookie池不能为空，请在 .env 或 cookies.json 中配置至少一个cookie")
        self._cookies = list(cookies)
        self._index = 0
        self._lock = threading.Lock()
        self._blocked = set()  # 被风控的cookie索引（临时，可恢复）
        self._expired = set()  # 已过期的cookie索引（永久，不可恢复）
        self._use_count = {}  # 每个cookie的使用计数
        for i in range(len(self._cookies)):
            self._use_count[i] = 0
        logger.info(f"Cookie池初始化完成，共 {len(self._cookies)} 个cookie")

    @property
    def size(self):
        return len(self._cookies)

    @property
    def unavailable(self):
        """不可用的cookie数量（过期+风控）"""
        with self._lock:
            return len(self._expired | self._blocked)

    @property
    def available_count(self):
        with self._lock:
            return self.size - len(self._expired | self._blocked)

    def _is_unavailable(self, idx: int) -> bool:
        """判断某个cookie索引是否不可用（需在锁内调用）"""
        return idx in self._expired or idx in self._blocked

    def get(self) -> Optional[str]:
        """获取当前可用cookie，所有cookie均不可用时返回None"""
        with self._lock:
            unavailable = self._expired | self._blocked
            if len(unavailable) >= self.size:
                return None
            attempts = 0
            while attempts < self.size:
                idx = self._index % self.size
                if idx not in unavailable:
                    self._use_count[idx] += 1
                    return self._cookies[idx]
                self._index += 1
                attempts += 1
            return None

    def rotate(self):
        """切换到下一个可用cookie"""
        with self._lock:
            self._index += 1
            logger.debug(f"Cookie已轮换，当前索引: {self._index % self.size}")

    def mark_blocked(self, cookie_str: str):
        """标记某个cookie为风控状态（临时，可通过unblock恢复）"""
        with self._lock:
            for i, c in enumerate(self._cookies):
                if c == cookie_str:
                    if i in self._expired:
                        return  # 已过期的不再标记为风控
                    self._blocked.add(i)
                    avail = self.size - len(self._expired | self._blocked)
                    logger.warning(f"Cookie #{i} 被标记为风控状态，剩余可用: {avail}")
                    break

    def mark_expired(self, cookie_str: str):
        """标记某个cookie为过期/永久失效状态（不可自动恢复）"""
        with self._lock:
            for i, c in enumerate(self._cookies):
                if c == cookie_str:
                    self._expired.add(i)
                    self._blocked.discard(i)  # 从风控集合中移除（已升级为过期）
                    avail = self.size - len(self._expired | self._blocked)
                    logger.error(f"Cookie #{i} 已过期/失效（永久禁用），剩余可用: {avail}")
                    break

    def unblock_all(self):
        """解除所有cookie的风控状态（不影响已过期的cookie）"""
        with self._lock:
            count = len(self._blocked)
            self._blocked.clear()
            if count > 0:
                logger.info(f"已解除 {count} 个cookie的风控状态（过期cookie不受影响）")

    def all_expired(self) -> bool:
        """检查是否所有cookie都已过期"""
        with self._lock:
            return len(self._expired) >= self.size

    def all_unavailable(self) -> bool:
        """检查是否所有cookie都不可用（过期+风控）"""
        with self._lock:
            return len(self._expired | self._blocked) >= self.size

    def get_cookie_status(self, idx: int) -> str:
        """获取指定索引cookie的状态"""
        with self._lock:
            if idx in self._expired:
                return 'expired'
            if idx in self._blocked:
                return 'blocked'
            return 'ok'

    def get_stats(self) -> dict:
        """获取cookie池统计信息"""
        with self._lock:
            return {
                "total": self.size,
                "expired": len(self._expired),
                "blocked": len(self._blocked),
                "available": self.size - len(self._expired | self._blocked),
                "use_counts": dict(self._use_count),
                "expired_indices": set(self._expired),
                "blocked_indices": set(self._blocked),
            }
