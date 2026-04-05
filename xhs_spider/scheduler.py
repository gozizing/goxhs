# encoding: utf-8
"""
小红书数据采集框架 - 定时任务调度器
支持长期运行，持续采集和可选推送数据后台
"""
import time
import threading
import signal
import sys
import traceback
from loguru import logger

from xhs_spider.config import (
    load_cookie_pool, ensure_dirs, validate_config,
    SCHEDULER, DATA_BACKEND, DEFAULT_KEYWORDS, DEFAULT_SCENES,
)
from xhs_spider.cookie_pool import CookiePool
from xhs_spider.rate_limiter import RateLimiter
from xhs_spider.db import XhsDB
from xhs_spider.spider import XhsSpider
from xhs_spider.backend_client import BackendClient, build_push_data
from xhs_spider.exporter import XhsExporter
from xhs_spider.log_config import setup_logger, FatalError


class XhsScheduler:
    """定时任务调度器"""

    def __init__(self):
        self._running = False
        self._threads = []
        self.db = None
        self.spider = None
        self.backend_client = None
        self.exporter = None

    def _init_components(self):
        """初始化各组件"""
        ensure_dirs()
        setup_logger()
        validate_config()

        cookies = load_cookie_pool()
        if not cookies:
            logger.error("未找到任何cookie，请先配置")
            sys.exit(1)

        cookie_pool = CookiePool(cookies)
        rate_limiter = RateLimiter()
        self.db = XhsDB()
        self.backend_client = BackendClient()
        self.spider = XhsSpider(cookie_pool, self.db, rate_limiter, self.backend_client)
        self.exporter = XhsExporter(self.db)

        logger.info(f"调度器初始化完成")
        logger.info(f"  Cookie池: {cookie_pool.size} 个")
        logger.info(f"  数据后台: {'已启用' if self.backend_client.enabled else '未启用'}")
        logger.info(f"  采集间隔: {SCHEDULER['crawl_interval']}s")
        logger.info(f"  推送间隔: {SCHEDULER['push_interval']}s")
        logger.info(f"  采集城市: {SCHEDULER['cities']}")

    def start(self):
        """启动调度器"""
        self._init_components()
        self._running = True

        # 注册信号处理，优雅退出
        signal.signal(signal.SIGINT, self._signal_handler)
        signal.signal(signal.SIGTERM, self._signal_handler)

        logger.info("=" * 50)
        logger.info("  数据采集 - 定时任务启动")
        logger.info("=" * 50)

        # 启动采集线程
        crawl_thread = threading.Thread(target=self._crawl_loop, name="crawl_loop", daemon=True)
        crawl_thread.start()
        self._threads.append(crawl_thread)

        # 启动数据后台推送线程（如果已启用）
        if self.backend_client.enabled:
            push_thread = threading.Thread(target=self._push_loop, name="push_loop", daemon=True)
            push_thread.start()
            self._threads.append(push_thread)

        # 主线程保持运行
        try:
            while self._running:
                time.sleep(1)
        except KeyboardInterrupt:
            pass
        finally:
            self.stop()

    def stop(self):
        """停止调度器"""
        if not self._running:
            return
        self._running = False
        logger.info("正在停止调度器...")
        if self.spider:
            self.spider.stop()
        # 等待线程结束
        for t in self._threads:
            t.join(timeout=10)
        if self.db:
            self.db.close()
        logger.info("调度器已停止")

    def run_once(self):
        """单次执行（不循环），适合外部定时调度（如cron）"""
        self._init_components()
        self._running = True
        logger.info("执行单次采集任务...")
        try:
            self._do_crawl()
        except FatalError as e:
            logger.error(f"单次采集遇到致命错误: {e}")
        if self.backend_client.enabled:
            logger.info("执行单次数据后台推送...")
            self._do_push()
        # 输出统计
        self.exporter.export_summary()
        if self.db:
            self.db.close()

    def _signal_handler(self, signum, frame):
        """信号处理"""
        logger.info(f"收到信号 {signum}，准备退出...")
        self._running = False

    def _crawl_loop(self):
        """采集循环"""
        logger.info("[调度] 采集循环启动")
        # 启动时立即执行一次
        self._do_crawl()

        while self._running:
            interval = SCHEDULER["crawl_interval"]
            logger.info(f"[调度] 下次采集在 {interval}s 后 ({interval // 3600}h{(interval % 3600) // 60}m)")
            # 分段睡眠，方便及时响应停止信号
            for _ in range(interval):
                if not self._running:
                    return
                time.sleep(1)
            if self._running:
                self._do_crawl()

    def _push_loop(self):
        """数据后台推送循环"""
        logger.info("[调度] 后台推送循环启动")
        while self._running:
            interval = SCHEDULER["push_interval"]
            for _ in range(interval):
                if not self._running:
                    return
                time.sleep(1)
            if self._running:
                self._do_push()

    def _do_crawl(self):
        """执行一轮采集"""
        cities = SCHEDULER["cities"]
        num_per_query = SCHEDULER["notes_per_query"]
        keywords = DEFAULT_KEYWORDS[:2]
        scenes = DEFAULT_SCENES[:3]

        logger.info(f"[采集] 本轮: cities={cities}, keywords={keywords}, scenes={scenes}, num={num_per_query}")

        for city in cities:
            city = city.strip()
            if not city:
                continue
            if not self._running:
                break
            logger.info(f"[采集] 城市: {city}")
            try:
                all_stats = self.spider.run_batch_pipeline(city, keywords, scenes, num_per_query)
                total_fetched = sum(s.get('fetched', 0) for s in all_stats)
                total_skipped = sum(s.get('skipped', 0) for s in all_stats)
                total_failed = sum(s.get('failed', 0) for s in all_stats)
                logger.info(
                    f"[采集] {city} 完成: "
                    f"拉取={total_fetched} 跳过={total_skipped} 失败={total_failed}"
                )
            except FatalError as e:
                logger.error(f"[采集] {city} 致命错误: {e}")
                cp = self.spider.cookie_pool
                if cp.all_expired():
                    logger.error("[采集] 所有cookie均已过期/失效，停止调度器")
                    self._running = False
                    break
                elif cp.all_unavailable():
                    logger.warning("[采集] 所有cookie暂不可用，尝试解除风控，等待3分钟")
                    cp.unblock_all()
                    time.sleep(180)
                else:
                    cs = cp.get_stats()
                    logger.warning(
                        f"[采集] Cookie状态: 可用={cs['available']} "
                        f"风控={cs['blocked']} 过期={cs['expired']}，继续下一城市"
                    )
                break
            except Exception as e:
                logger.error(f"[采集] {city} 异常: {e}\n{traceback.format_exc()}")

        try:
            stats = self.db.get_stats()
            logger.info(f"[采集] 统计: {stats}")
        except Exception:
            pass

    def _do_push(self):
        """执行一轮数据后台推送（分批+版本号增量推送，含评论）"""
        try:
            batch_size = DATA_BACKEND["batch_size"]
            total_ok = 0
            total_fail = 0

            while True:
                pending = self.db.get_pending_push_notes(limit=batch_size)
                if not pending:
                    break

                # 构建推送数据（笔记+评论）
                push_items = []
                for item in pending:
                    comments = self.db.get_comments_by_note(item['note_id'])
                    push_items.append(build_push_data(item, comments))

                results = self.backend_client.push_batch(push_items)
                for r in results:
                    nid = r.get('note_id')
                    if not nid:
                        continue
                    if r.get('status') == 'ok':
                        self.db.mark_push_done(nid, r.get('msg', ''))
                        total_ok += 1
                    else:
                        self.db.mark_push_error(nid, r.get('msg', '未知错误'))
                        total_fail += 1

                del push_items, pending

                if not self._running:
                    break

            if total_ok > 0 or total_fail > 0:
                logger.info(f"[推送] 完成: 成功={total_ok} 失败={total_fail}")
            else:
                logger.info("[推送] 无待推送数据")

        except Exception as e:
            logger.error(f"[推送] 异常: {e}")
