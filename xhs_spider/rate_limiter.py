# encoding: utf-8
"""
小红书数据采集框架 - 限流器
模拟真人浏览行为：随机延迟 + 滑动窗口频率控制 + 冷却机制
"""
import time
import random
import threading
from collections import deque
from datetime import datetime
from loguru import logger

from xhs_spider.config import RATE_LIMIT, HUMAN_LIKE


class RateLimiter:
    """
    限流器：
    1. 每次请求前随机延迟（模拟真人）
    2. 分钟级滑动窗口频率控制
    3. 风控冷却机制
    """

    def __init__(self):
        self._lock = threading.Lock()
        # 滑动窗口：记录最近60秒内的请求时间戳
        self._search_timestamps = deque()
        self._detail_timestamps = deque()
        self._comment_timestamps = deque()
        self._cooldown_until = 0  # 冷却截止时间
        self._consecutive_blocks = 0  # 连续风控计数
        self._notes_since_break = 0  # 距离上次休息的笔记数

    def _clean_window(self, timestamps: deque):
        """清理60秒之前的时间戳"""
        now = time.time()
        while timestamps and timestamps[0] < now - 60:
            timestamps.popleft()

    def _check_minute_limit(self, timestamps: deque, max_per_minute: int, label: str) -> bool:
        """检查分钟级频率限制，超限则等待"""
        with self._lock:
            self._clean_window(timestamps)
            if len(timestamps) >= max_per_minute:
                wait_time = 60 - (time.time() - timestamps[0])
                if wait_time > 0:
                    logger.info(f"[限流] {label} 达到每分钟上限 {max_per_minute}次，等待 {wait_time:.1f}s")
                    time.sleep(wait_time)
                    self._clean_window(timestamps)
            timestamps.append(time.time())
        return True

    def wait_for_search(self):
        """搜索请求前的等待"""
        self._wait_cooldown()
        # 随机延迟
        interval = RATE_LIMIT["search_interval"]
        delay = random.uniform(interval[0], interval[1])
        logger.debug(f"[限流] 搜索请求延迟 {delay:.1f}s")
        time.sleep(delay)
        # 分钟级限制
        self._check_minute_limit(
            self._search_timestamps,
            RATE_LIMIT["max_search_per_minute"],
            "搜索"
        )

    def wait_for_detail(self):
        """详情请求前的等待"""
        self._wait_cooldown()
        # 随机延迟
        interval = RATE_LIMIT["detail_interval"]
        delay = random.uniform(interval[0], interval[1])
        logger.debug(f"[限流] 详情请求延迟 {delay:.1f}s")
        time.sleep(delay)
        # 分钟级限制
        self._check_minute_limit(
            self._detail_timestamps,
            RATE_LIMIT["max_detail_per_minute"],
            "详情"
        )

    def wait_for_comment(self):
        """评论请求前的等待"""
        self._wait_cooldown()
        interval = RATE_LIMIT.get("comment_interval", [2.0, 4.5])
        delay = random.uniform(interval[0], interval[1])
        logger.debug(f"[限流] 评论请求延迟 {delay:.1f}s")
        time.sleep(delay)
        self._check_minute_limit(
            self._comment_timestamps,
            RATE_LIMIT.get("max_comment_per_minute", 20),
            "评论"
        )

    def wait_for_comment_page(self):
        """二级评论翻页前的等待"""
        self._wait_cooldown()
        interval = RATE_LIMIT.get("comment_page_interval", [1.5, 3.0])
        delay = random.uniform(interval[0], interval[1])
        logger.debug(f"[限流] 二级评论翻页延迟 {delay:.1f}s")
        time.sleep(delay)

    def wait_for_page(self):
        """翻页请求前的等待"""
        self._wait_cooldown()
        interval = RATE_LIMIT["page_interval"]
        delay = random.uniform(interval[0], interval[1])
        logger.debug(f"[限流] 翻页延迟 {delay:.1f}s")
        time.sleep(delay)

    def maybe_micro_break(self):
        """拟人化休息：每采集N篇笔记后短暂休息"""
        self._notes_since_break += 1
        every = HUMAN_LIKE.get("micro_break_every", 5)
        if self._notes_since_break >= every:
            self._notes_since_break = 0
            interval = HUMAN_LIKE.get("micro_break", [8, 20])
            delay = random.uniform(interval[0], interval[1])
            logger.info(f"[拟人] 休息 {delay:.1f}s（每{every}篇笔记）")
            time.sleep(delay)

    def round_rest(self):
        """拟人化轮次休息：一轮采集完成后长休息"""
        interval = HUMAN_LIKE.get("round_rest", [120, 300])
        delay = random.uniform(interval[0], interval[1])
        logger.info(f"[拟人] 轮次休息 {delay:.0f}s")
        time.sleep(delay)

    def should_random_skip(self) -> bool:
        """拟人化随机跳过：以一定概率跳过笔记，模拟不是每条都看的行为"""
        rate = HUMAN_LIKE.get("random_skip_rate", 0.05)
        if random.random() < rate:
            logger.debug(f"[拟人] 随机跳过本条笔记 (rate={rate})")
            return True
        return False

    def is_active_hours(self) -> bool:
        """检查当前是否在活跃时间窗口内"""
        start, end = HUMAN_LIKE.get("active_hours", (8, 23))
        hour = datetime.now().hour
        return start <= hour < end

    def wait_for_active_hours(self):
        """如果不在活跃时间，等待直到活跃时间开始"""
        if self.is_active_hours():
            return
        start, _ = HUMAN_LIKE.get("active_hours", (8, 23))
        now = datetime.now()
        if now.hour >= start:
            # 已过今天的开始时间，等到明天
            wake_time = now.replace(hour=start, minute=0, second=0)
            import datetime as dt
            wake_time = wake_time + dt.timedelta(days=1)
        else:
            wake_time = now.replace(hour=start, minute=0, second=0)
        wait_secs = (wake_time - now).total_seconds()
        logger.info(f"[拟人] 当前非活跃时间 ({now.hour}时)，休眠至 {start}时 ({wait_secs:.0f}s)")
        time.sleep(wait_secs)

    def trigger_cooldown(self):
        """触发风控冷却，连续风控时递增冷却时间"""
        self._consecutive_blocks += 1
        base_cooldown = RATE_LIMIT["cooldown_on_block"]
        multiplier = HUMAN_LIKE.get("block_cooldown_multiplier", 2.0)
        cooldown = base_cooldown * (multiplier ** (self._consecutive_blocks - 1))
        cooldown = min(cooldown, 600)  # 最长10分钟
        self._cooldown_until = time.time() + cooldown
        logger.warning(f"[限流] 风控冷却 {cooldown:.0f}s (连续第{self._consecutive_blocks}次，递增)")

    def reset_block_count(self):
        """重置连续风控计数"""
        self._consecutive_blocks = 0

    def _wait_cooldown(self):
        """如果在冷却期内则等待"""
        remaining = self._cooldown_until - time.time()
        if remaining > 0:
            logger.info(f"[限流] 风控冷却中，等待 {remaining:.1f}s")
            time.sleep(remaining)

    def get_stats(self) -> dict:
        """获取限流器统计"""
        with self._lock:
            self._clean_window(self._search_timestamps)
            self._clean_window(self._detail_timestamps)
            self._clean_window(self._comment_timestamps)
            return {
                "search_last_minute": len(self._search_timestamps),
                "detail_last_minute": len(self._detail_timestamps),
                "comment_last_minute": len(self._comment_timestamps),
                "cooldown_remaining": max(0, self._cooldown_until - time.time()),
                "consecutive_blocks": self._consecutive_blocks,
            }
