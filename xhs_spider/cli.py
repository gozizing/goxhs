# encoding: utf-8
"""
小红书数据采集框架 - 交互控制台
"""
import sys
import time as _time
from loguru import logger

from xhs_spider.config import (
    load_cookie_pool, ensure_dirs, validate_config,
    DEFAULT_KEYWORDS, DEFAULT_SCENES,
    DEFAULT_NOTES_PER_QUERY, NOTE_REFETCH_INTERVAL,
    DATA_BACKEND, SCHEDULER,
)
from xhs_spider.cookie_pool import CookiePool
from xhs_spider.rate_limiter import RateLimiter
from xhs_spider.db import XhsDB
from xhs_spider.spider import XhsSpider
from xhs_spider.exporter import XhsExporter
from xhs_spider.backend_client import BackendClient, build_push_data
from xhs_spider.log_config import setup_logger, FatalError

BANNER = """
╔═══════════════════════════════════════╗
║     小红书数据采集系统                  ║
║     XiaoHongShu Data Spider            ║
╚═══════════════════════════════════════╝
"""

MENU = """
┌──────── 采集 ────────────────────────┐
│  1. 关键词采集                        │
│  2. 城市场景采集                      │
├──────── 数据 ────────────────────────┤
│  3. 查看数据库统计                    │
│  4. 导出数据到Excel                   │
│  5. 导出待推送数据                    │
├──────── 系统 ────────────────────────┤
│  6. Cookie池 / 限流器状态             │
│  7. 设置帖子拉取间隔                  │
│  8. 数据后台状态 / 手动推送           │
│  0. 退出                             │
└──────────────────────────────────────┘
"""


def _input(prompt: str, default: str = '') -> str:
    """带默认值的输入"""
    if default:
        raw = input(f"{prompt} [{default}]: ").strip()
        return raw if raw else default
    return input(f"{prompt}: ").strip()


def _input_int(prompt: str, default: int = 0) -> int:
    """输入整数"""
    raw = input(f"{prompt} [{default}]: ").strip()
    if not raw:
        return default
    try:
        return int(raw)
    except ValueError:
        print(f"  ⚠ 输入无效，使用默认值: {default}")
        return default


def _input_list(prompt: str, defaults: list = None) -> list:
    """输入列表（逗号分隔）"""
    defaults = defaults or []
    show = ', '.join(defaults[:3]) + ('...' if len(defaults) > 3 else '')
    raw = input(f"{prompt}\n  默认: [{show}]\n  输入(逗号分隔，回车用默认): ").strip()
    if not raw:
        return defaults
    return [s.strip() for s in raw.split(',') if s.strip()]


def _choose_crawl_mode() -> str:
    """选择采集方式：快速采集（单次执行）或 拟人化采集（前台持续运行）"""
    print("\n  选择采集方式:")
    print("    a. 快速采集 — 执行单次，完成后返回菜单")
    print("    b. 拟人化采集 — 前台持续运行，模拟真人行为，Ctrl+C 退出")
    mode = input("  请选择 [a]: ").strip().lower() or 'a'
    if mode not in ('a', 'b'):
        print("  ⚠ 无效选项，默认快速采集")
        mode = 'a'
    return mode


class XhsCLI:
    """交互控制台"""

    def __init__(self):
        self.db = None
        self.spider = None
        self.exporter = None
        self.cookie_pool = None
        self.rate_limiter = None
        self.backend_client = None
        self._refetch_interval = NOTE_REFETCH_INTERVAL

    def _init_components(self):
        """初始化各组件"""
        ensure_dirs()
        setup_logger()
        validate_config()

        cookies = load_cookie_pool()
        if not cookies:
            print("\n  ❌ 未找到任何cookie！请配置 cookies.json")
            sys.exit(1)

        self.cookie_pool = CookiePool(cookies)
        self.rate_limiter = RateLimiter()
        self.db = XhsDB()
        self.backend_client = BackendClient()
        self.spider = XhsSpider(self.cookie_pool, self.db, self.rate_limiter)
        self.exporter = XhsExporter(self.db)

        print(f"\n  ✅ 系统初始化完成")
        print(f"     Cookie池: {self.cookie_pool.size} 个")
        print(f"     数据库: {self.db.db_path}")
        print(f"     拉取间隔: {self._refetch_interval // 3600}h")
        be = DATA_BACKEND
        print(f"     数据后台: {'已启用 (' + be['base_url'] + ')' if self.backend_client.enabled else '未启用'}")

    def run(self):
        """主循环"""
        print(BANNER)
        self._init_components()

        handlers = {
            '1': self._keyword_search,
            '2': self._city_scene_crawl,
            '3': self._show_stats,
            '4': self._export_excel,
            '5': self._export_push_data,
            '6': self._show_system_status,
            '7': self._set_refetch_interval,
            '8': self._backend_menu,
        }

        while True:
            print(MENU)
            choice = input("  请输入选项编号: ").strip()

            if choice == '0':
                print("\n  👋 再见！")
                if self.db:
                    self.db.close()
                break

            handler = handlers.get(choice)
            if not handler:
                print("\n  ⚠ 无效选项")
                continue

            try:
                handler()
            except KeyboardInterrupt:
                print("\n\n  ⚠ 操作已中断")
                if self.spider:
                    self.spider.stop()
            except Exception as e:
                logger.error(f"操作异常: {e}")
                print(f"\n  ❌ 操作异常: {e}")

    # ── 采集 ──────────────────────────────────────

    def _keyword_search(self):
        """关键词采集：输入关键词进行搜索采集"""
        print("\n  === 关键词采集 ===")
        keyword = _input("  输入搜索关键词", DEFAULT_KEYWORDS[0] if DEFAULT_KEYWORDS else "")
        if not keyword:
            print("  ⚠ 关键词不能为空")
            return

        city = _input("  输入城市名称（可选，回车跳过）", "")
        num = _input_int("  拉取笔记数", DEFAULT_NOTES_PER_QUERY)

        query_display = f"{city} {keyword}" if city else keyword
        print(f"\n  📋 采集计划: 搜索「{query_display}」，拉取 {num} 条")

        mode = _choose_crawl_mode()

        if _input("\n  确认开始? (y/n)", "y").lower() != 'y':
            return

        if mode == 'a':
            # 快速采集：单次执行
            print("\n  🚀 开始采集... (Ctrl+C 中断)")
            try:
                stats = self.spider.run_search_pipeline(city, keyword, num=num)
            except FatalError as e:
                print(f"\n  ❌ 致命错误: {e}")
                return
            print(f"\n  📊 完成: 搜索={stats['searched']} 拉取={stats['fetched']} "
                  f"跳过={stats['skipped']} 失败={stats['failed']}")
        else:
            # 拟人化采集：持续运行
            self._run_humanlike_loop([city] if city else [""], [keyword], [""], num)

    def _city_scene_crawl(self):
        """城市场景采集：城市 × 关键词 × 场景 批量组合"""
        print("\n  === 城市场景采集 ===")
        cities = _input_list("  采集城市列表", SCHEDULER.get("cities", ["深圳"]))
        if not cities:
            print("  ⚠ 至少指定一个城市")
            return

        keywords = _input_list("  关键词列表", DEFAULT_KEYWORDS)
        scenes = _input_list("  场景列表", DEFAULT_SCENES)
        num = _input_int("  每个组合拉取笔记数", DEFAULT_NOTES_PER_QUERY)

        total = len(cities) * len(keywords) * len(scenes)
        print(f"\n  📋 采集计划:")
        print(f"     城市: {', '.join(cities)}")
        print(f"     关键词({len(keywords)}): {', '.join(keywords[:3])}{'...' if len(keywords) > 3 else ''}")
        print(f"     场景({len(scenes)}): {', '.join(scenes[:3])}{'...' if len(scenes) > 3 else ''}")
        print(f"     每组合: {num} 条 | 总组合: {total}")
        print(f"     数据后台: {'已启用' if self.backend_client.enabled else '未启用'}")

        mode = _choose_crawl_mode()

        if _input("\n  确认开始? (y/n)", "y").lower() != 'y':
            return

        if mode == 'a':
            # 快速采集：逐城市单次执行
            print("\n  🚀 开始采集... (Ctrl+C 中断)")
            all_stats = []
            for city in cities:
                try:
                    stats = self.spider.run_batch_pipeline(city, keywords, scenes, num)
                    all_stats.extend(stats)
                except FatalError as e:
                    print(f"\n  ❌ 致命错误: {e}")
                    break
            self._print_batch_stats(all_stats)
        else:
            # 拟人化采集：持续运行
            self._run_humanlike_loop(cities, keywords, scenes, num)

    def _run_humanlike_loop(self, cities: list, keywords: list, scenes: list, num: int):
        """拟人化持续采集循环（前台运行，Ctrl+C 退出）"""
        print("\n  🚀 拟人化采集已启动... (Ctrl+C 退出)\n")
        round_num = 0
        running = True

        while running:
            round_num += 1
            logger.info(f"[持续采集] ===== 第 {round_num} 轮 =====")
            self.rate_limiter.wait_for_active_hours()

            round_stats = {"fetched": 0, "failed": 0, "skipped": 0, "comments_total": 0}

            for city in cities:
                if not running:
                    break
                for keyword in keywords:
                    if not running:
                        break
                    for scene in scenes:
                        if not running:
                            break
                        if not self.rate_limiter.is_active_hours():
                            self.rate_limiter.wait_for_active_hours()

                        try:
                            stats = self.spider.run_search_pipeline(city, keyword, scene, num)
                            for k in round_stats:
                                round_stats[k] += stats.get(k, 0)
                        except FatalError as e:
                            logger.error(f"[持续采集] 致命错误: {e}")
                            # 检查cookie状态决定是否继续
                            if self.cookie_pool.all_expired():
                                print(f"\n  ❌ 所有cookie均已过期/失效，采集终止: {e}")
                                print("  请更换cookie后重新启动")
                                running = False
                                break
                            elif self.cookie_pool.all_unavailable():
                                print(f"\n  ⚠ 所有cookie暂时不可用: {e}")
                                print("  尝试解除风控状态，等待3分钟后重试...")
                                self.cookie_pool.unblock_all()
                                _time.sleep(180)
                            else:
                                print(f"\n  ⚠ 致命错误: {e}")
                                cs = self.cookie_pool.get_stats()
                                print(f"  Cookie状态: 可用={cs['available']} 风控={cs['blocked']} 过期={cs['expired']}")
                                print("  等待2分钟后重试...")
                                _time.sleep(120)
                        except KeyboardInterrupt:
                            running = False
                            break
                        except Exception as e:
                            logger.error(f"[持续采集] 异常: {e}")

            db_stats = self.db.get_stats()
            logger.info(
                f"[持续采集] 第{round_num}轮 | "
                f"拉取={round_stats['fetched']} 跳过={round_stats['skipped']} "
                f"评论={round_stats['comments_total']} | "
                f"累计: 笔记={db_stats['总笔记数']} 评论={db_stats['评论总数']}"
            )
            print(
                f"\n  📊 第{round_num}轮 | 拉取 {round_stats['fetched']} 篇 | "
                f"累计 {db_stats['总笔记数']} 笔记 {db_stats['评论总数']} 评论"
            )

            if not running:
                break

            print("  😴 轮次休息...")
            try:
                self.rate_limiter.round_rest()
            except KeyboardInterrupt:
                running = False

        print("\n  ✅ 持续采集已停止")
        logger.info("[持续采集] 已退出")

    # ── 数据 ──────────────────────────────────────

    def _show_stats(self):
        """查看数据库统计"""
        print("\n  === 数据库统计 ===")
        self.exporter.export_summary()

    def _export_excel(self):
        """导出Excel"""
        print("\n  === 导出数据到Excel ===")
        print("  1. 导出笔记数据")
        print("  2. 导出评论数据")
        print("  3. 导出笔记+评论数据")
        sub = input("  选择 [1]: ").strip() or '1'

        city = _input("  指定城市(回车导出全部)", "")
        note_id = ""
        total = self.db.get_notes_count(city or None)

        if sub == '2':
            note_id = _input("  指定笔记ID(回车导出全部笔记的评论)", "")
            total = self.db.get_comments_count(note_id or None)

        print(f"  当前可导出数量: {total}")
        limit = _input_int("  导出数量上限（输入 0 表示全部）", min(total, 500) if total > 0 else 0)

        if sub == '2':
            path = self.exporter.export_comments_to_excel(note_id=note_id or None, limit=limit)
        elif sub == '3':
            path = self.exporter.export_notes_with_comments_to_excel(city or None, limit=limit)
        else:
            path = self.exporter.export_notes_to_excel(city or None, limit=limit)

        if path:
            print(f"\n  ✅ 已导出到: {path}")
        else:
            print("\n  ⚠ 无数据可导出")

    def _export_push_data(self):
        """导出待推送数据"""
        print("\n  === 导出待推送数据 ===")
        limit = _input_int("  导出数量上限", 100)
        path = self.exporter.export_push_queue_to_json(limit=limit)
        if path:
            print(f"\n  ✅ 已导出到: {path}")
        else:
            print("\n  ⚠ 推送队列为空")

    # ── 系统 ──────────────────────────────────────

    def _show_system_status(self):
        """Cookie池 + 限流器状态"""
        cs = self.cookie_pool.get_stats()
        print(f"\n  === Cookie池 ===")
        print(f"  总数: {cs['total']}  可用: {cs['available']}  风控: {cs['blocked']}  过期: {cs['expired']}")
        for idx, count in cs['use_counts'].items():
            if idx in cs['expired_indices']:
                st = "💀过期"
            elif idx in cs['blocked_indices']:
                st = "🚫风控"
            else:
                st = "✅可用"
            print(f"    #{idx}: {count}次 {st}")

        rs = self.rate_limiter.get_stats()
        print(f"\n  === 限流器 ===")
        print(f"  搜索: {rs['search_last_minute']}/min  详情: {rs['detail_last_minute']}/min")
        cd = rs['cooldown_remaining']
        print(f"  冷却: {'剩余 %.1fs' % cd if cd > 0 else '无'}")

    def _set_refetch_interval(self):
        """设置帖子拉取间隔"""
        print(f"\n  当前拉取间隔: {self._refetch_interval // 3600}h")
        hours = _input_int("  新间隔(小时)", self._refetch_interval // 3600)
        self._refetch_interval = hours * 3600
        import xhs_spider.config as cfg
        cfg.NOTE_REFETCH_INTERVAL = self._refetch_interval
        print(f"  ✅ 已更新为: {hours}h")

    def _backend_menu(self):
        """数据后台状态 / 手动推送"""
        print(f"\n  === 数据后台 ===")
        be = DATA_BACKEND
        print(f"  地址: {be['base_url']}")
        print(f"  推送接口: {be['push_endpoint']}")
        print(f"  已启用: {'是' if self.backend_client.enabled else '否'}")

        if self.backend_client.enabled:
            avail = self.backend_client.is_available()
            print(f"  连通性: {'✅ 可用' if avail else '❌ 不可用'}")
        else:
            print(f"  提示: 设置 BACKEND_ENABLED=true 启用")

        push_stats = self.db.get_push_queue_stats()
        print(f"  队列 - 待推送: {push_stats['need_push']}  待处理: {push_stats['pending']}  "
              f"已完成: {push_stats['done']}  失败: {push_stats['error']}")

        if not self.backend_client.enabled or push_stats['need_push'] == 0:
            return

        if _input("\n  推送待处理数据? (y/n)", "n").lower() != 'y':
            return

        limit = _input_int("  推送数量", min(push_stats['need_push'], 50))
        self._do_manual_push(limit)

    def _do_manual_push(self, limit: int):
        """手动推送数据到后台（分批，含评论，根据响应更新状态）"""
        pending = self.db.get_pending_push_notes(limit)
        if not pending:
            print("  ⚠ 无待推送数据")
            return

        total = len(pending)
        ok = 0
        fail = 0

        # 构建推送数据（笔记+评论）
        push_items = []
        for item in pending:
            comments = self.db.get_comments_by_note(item['note_id'])
            push_items.append(build_push_data(item, comments))

        # 批量推送
        results = self.backend_client.push_batch(push_items)
        for r in results:
            nid = r.get('note_id')
            if not nid:
                continue
            if r.get('status') == 'ok':
                self.db.mark_push_done(nid, r.get('msg', ''))
                ok += 1
            else:
                self.db.mark_push_error(nid, r.get('msg', '未知错误'))
                fail += 1

        print(f"  ✅ 完成: 成功={ok} 失败={fail} / 总计={total}")

    # ── 辅助 ──────────────────────────────────────

    def _print_batch_stats(self, all_stats: list):
        """打印批量采集汇总"""
        total_searched = sum(s.get('searched', 0) for s in all_stats)
        total_fetched = sum(s.get('fetched', 0) for s in all_stats)
        total_skipped = sum(s.get('skipped', 0) for s in all_stats)
        total_failed = sum(s.get('failed', 0) for s in all_stats)
        print(f"\n  📊 采集完成:")
        print(f"     搜索: {total_searched}  拉取: {total_fetched}  "
              f"跳过: {total_skipped}  失败: {total_failed}")


def main():
    """入口函数"""
    cli = XhsCLI()
    cli.run()


if __name__ == '__main__':
    main()
