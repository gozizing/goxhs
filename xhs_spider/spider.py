# encoding: utf-8
"""
小红书数据采集框架 - 爬虫核心模块
搜索 + 详情拉取 + 评论采集 + 入库 + 加入推送队列

异常分级:
  - FatalError: 鉴权失败/cookie全部失效/IP封禁 → 中止
  - BlockedError: 风控拦截 → 冷却+轮换cookie
  - 普通HTTP失败 → 跳过当前笔记
"""
import json
import traceback

from loguru import logger

from apis.xhs_pc_apis import XHS_Apis
from xhs_spider.config import (
    RATE_LIMIT, NOTE_REFETCH_INTERVAL, COMMENT_CONFIG,
    DEFAULT_NOTES_PER_QUERY, DEFAULT_NOTE_TYPE, DEFAULT_NOTE_TIME,
)
from xhs_spider.cookie_pool import CookiePool
from xhs_spider.data_parser import parse_note, parse_comments_batch
from xhs_spider.db import XhsDB
from xhs_spider.log_config import FatalError, BlockedError, classify_error
from xhs_spider.rate_limiter import RateLimiter
from xhs_utils.data_util import handle_note_info


class XhsSpider:
    """
    小红书数据爬虫
    Pipeline: 搜索 → 笔记列表 → 拉取详情+评论 → 结构化 → 存库 → 加入推送队列
    """

    def __init__(self, cookie_pool: CookiePool, db: XhsDB,
                 rate_limiter: RateLimiter = None, **kwargs):
        self.xhs_apis = XHS_Apis()
        self.cookie_pool = cookie_pool
        self.db = db
        self.rate_limiter = rate_limiter or RateLimiter()
        self._request_count = 0
        self._stopped = False
        self._consecutive_blocks = 0  # 连续风控计数

    def stop(self):
        """外部调用停止爬虫"""
        self._stopped = True
        logger.info("[爬虫] 收到停止信号")

    def _get_cookie(self) -> str:
        """获取cookie，按配置频率轮换"""
        cookie = self.cookie_pool.get()
        if cookie is None:
            if self.cookie_pool.all_expired():
                raise FatalError("所有cookie均已过期/失效，请更换cookie后重试")
            raise FatalError("所有cookie均不可用（过期或风控中），请等待冷却或更换cookie")
        self._request_count += 1
        if self._request_count % RATE_LIMIT["cookie_rotate_every"] == 0:
            self.cookie_pool.rotate()
            logger.debug(f"[Cookie] 第{self._request_count}次请求，轮换cookie")
        return cookie

    def _normalize_error_message(self, msg: str, res_json=None) -> str:
        reason = str(msg).strip() if msg is not None else ''

        if reason in ("", "None"):
            reason = "接口返回失败，但未提供明确错误信息"

        if reason in ("'msg'", '"msg"', 'msg'):
            reason = "接口返回结构缺少 msg 字段，可能是接口响应格式发生变化"

        if isinstance(res_json, dict) and reason == "接口返回失败，但未提供明确错误信息":
            for key in ("msg", "message", "error_msg", "error_message", "detail", "error"):
                value = res_json.get(key)
                if value not in (None, ''):
                    reason = str(value)
                    break

        return reason

    def _summarize_response(self, res_json) -> str:
        if res_json is None:
            return "res_json=None"
        if not isinstance(res_json, dict):
            return f"res_json_type={type(res_json).__name__}"

        summary = {}
        for key in ("success", "code", "msg", "message"):
            if key in res_json:
                summary[key] = res_json.get(key)

        data = res_json.get("data")
        if isinstance(data, dict):
            summary["data_keys"] = list(data.keys())[:10]
            if isinstance(data.get("items"), list):
                summary["items_count"] = len(data.get("items", []))
            if isinstance(data.get("comments"), list):
                summary["comments_count"] = len(data.get("comments", []))
            if "has_more" in data:
                summary["has_more"] = data.get("has_more")

        return json.dumps(summary, ensure_ascii=False, default=str)

    def _check_response_error(self, success: bool, msg: str, context: str = '',
                               res_json=None, cookie_str: str = None):
        """
        统一检查API响应，根据错误类型抛出对应异常
        - FatalError: 鉴权/cookie失效 → 标记cookie过期 + 中止（或轮换继续）
        - BlockedError: 风控拦截 → 由调用方决定冷却重试
        - 普通失败 → 返回原因字符串（调用方跳过）
        """
        if success:
            return ''

        reason = self._normalize_error_message(msg, res_json)
        error_type = classify_error(reason)
        log_prefix = f"[{context}]" if context else ""

        if error_type == 'fatal':
            # 标记当前cookie为过期/失效
            if cookie_str:
                self.cookie_pool.mark_expired(cookie_str)
                self.cookie_pool.rotate()
                logger.error(
                    f"{log_prefix} 致命错误: {reason} → 该cookie已标记为过期"
                )
            else:
                logger.error(f"{log_prefix} 致命错误: {reason}")
            if res_json is not None:
                logger.debug(f"{log_prefix} 失败响应摘要: {self._summarize_response(res_json)}")
            # 检查是否还有可用cookie
            if self.cookie_pool.all_expired():
                raise FatalError(f"所有cookie均已过期，最后一个错误: {reason}")
            if self.cookie_pool.all_unavailable():
                raise FatalError(f"所有cookie均不可用，最后一个错误: {reason}")
            # 还有可用cookie，抛出FatalError让调用方决定是否继续
            raise FatalError(f"{context}: {reason}（该cookie已禁用，剩余可用: {self.cookie_pool.available_count}）")

        if error_type == 'blocked':
            logger.warning(f"{log_prefix} 风控拦截: {reason}")
            if res_json is not None:
                logger.debug(f"{log_prefix} 失败响应摘要: {self._summarize_response(res_json)}")
            raise BlockedError(f"{context} 风控拦截: {reason}", cookie_str=cookie_str)

        return reason

    def search_notes(self, city: str, keyword: str, scene: str = '',
                     num: int = None, sort_type: int = None,
                     note_type: int = None, note_time: int = None,
                     proxies: dict = None) -> list:
        """
        搜索指定城市+关键词的笔记
        智能搜索策略：
        - 自动选择最优排序方式（优先未用过的，其次还有更多结果的）
        - 从上次翻到的页码继续，避免重复搜索
        - 搜索结果前置去重，过滤已入库的note_id
        - 记录搜索进度，供下次使用
        返回搜索结果列表（仅新笔记）
        抛出 FatalError 时调用方应中止
        """
        query = f"{city} {keyword}"
        if scene:
            query = f"{city} {keyword} {scene}"

        num = num or DEFAULT_NOTES_PER_QUERY
        note_type = note_type if note_type is not None else DEFAULT_NOTE_TYPE
        note_time = note_time if note_time is not None else DEFAULT_NOTE_TIME

        # 智能选择排序方式：如果调用方没指定，自动选最优
        if sort_type is None:
            sort_type = self.db.get_best_sort_type_for_query(query)
            sort_names = {0: "综合", 1: "最新", 2: "最热"}
            logger.info(f"[搜索] 自动选择排序: {sort_names.get(sort_type, sort_type)}")

        # 智能起始页码：从上次翻到的页码继续
        start_page = self.db.get_start_page_for_query(query, sort_type)
        if start_page > 1:
            logger.info(f"[搜索] 从第{start_page}页继续（上次已翻到第{start_page - 1}页）")

        logger.info(f"[搜索] 关键词: '{query}', 目标数量: {num}, 排序: {sort_type}, 起始页: {start_page}")
        logger.debug(f"[搜索] 参数: sort_type={sort_type}, note_type={note_type}, note_time={note_time}")

        # 记录搜索任务
        record_id = self.db.add_search_record(city, keyword, scene, query, sort_type)

        all_notes = []
        new_notes = []  # 仅新笔记（未入库的）
        page = start_page
        max_page = start_page
        has_more = True
        block_retries = 0
        max_block_retries = 3
        consecutive_empty_pages = 0  # 连续无新笔记的页数
        max_empty_pages = 3  # 连续N页无新笔记则停止

        while len(new_notes) < num and not self._stopped:
            self.rate_limiter.wait_for_search()
            cookie = self._get_cookie()

            logger.debug(f"[搜索] 请求第{page}页, cookie长度={len(cookie)}")

            try:
                success, msg, res_json = self.xhs_apis.search_note(
                    query, cookie, page, sort_type, note_type, note_time,
                    proxies=proxies
                )

                # 记录原始返回摘要
                if res_json:
                    data = res_json.get("data", {})
                    logger.debug(
                        f"[搜索] 原始返回: success={success}, "
                        f"has_more={data.get('has_more')}, "
                        f"items_count={len(data.get('items', []))}"
                    )
                else:
                    logger.debug(f"[搜索] 原始返回: success={success}, msg={msg}, res_json=None")

                reason = self._check_response_error(success, str(msg), '搜索', res_json, cookie)

                if not success:
                    logger.warning(f"[搜索] 第{page}页失败，停止本次翻页。原因: {reason}")
                    logger.debug(f"[搜索] 第{page}页失败响应摘要: {self._summarize_response(res_json)}")
                    break

                if "items" not in res_json.get("data", {}):
                    logger.info("[搜索] 无更多结果，结束翻页")
                    has_more = False
                    break

                items = res_json["data"]["items"]
                notes = [item for item in items if item.get('model_type') == 'note']
                all_notes.extend(notes)
                max_page = page

                # 前置去重：过滤已入库的note_id
                page_note_ids = [n.get('id', '') for n in notes if n.get('id')]
                new_ids = self.db.filter_new_note_ids(page_note_ids)
                page_new_notes = [n for n in notes if n.get('id') in new_ids]
                new_notes.extend(page_new_notes)

                # 重置风控计数
                block_retries = 0
                self._consecutive_blocks = 0

                dup_count = len(notes) - len(page_new_notes)
                logger.info(
                    f"[搜索] 第{page}页: {len(notes)}条(新{len(page_new_notes)}/重复{dup_count}) "
                    f"累计新笔记 {len(new_notes)}/{num}"
                )

                # 跟踪连续无新笔记页数
                if len(page_new_notes) == 0:
                    consecutive_empty_pages += 1
                    if consecutive_empty_pages >= max_empty_pages:
                        logger.info(
                            f"[搜索] 连续{consecutive_empty_pages}页无新笔记，"
                            f"停止当前排序方式(sort_type={sort_type})"
                        )
                        has_more = False  # 标记为无更多有效结果，避免下次还从这里继续
                        break
                else:
                    consecutive_empty_pages = 0

                if not res_json["data"].get("has_more", False):
                    logger.info("[搜索] 已无更多结果")
                    has_more = False
                    break

                page += 1
                self.rate_limiter.wait_for_page()

            except FatalError:
                self.db.update_search_record(record_id, len(new_notes), 'fatal_error')
                raise

            except BlockedError:
                block_retries += 1
                self._consecutive_blocks += 1
                logger.warning(
                    f"[搜索] 风控拦截 (连续第{block_retries}次/{max_block_retries}), "
                    f"触发冷却+cookie轮换"
                )
                self._handle_block(cookie)

                if block_retries >= max_block_retries:
                    logger.error(f"[搜索] 连续{max_block_retries}次风控，中止本次搜索")
                    self.db.update_search_record(record_id, len(new_notes), 'blocked')
                    break

                if self._consecutive_blocks >= max_block_retries * 2:
                    raise FatalError(f"连续{self._consecutive_blocks}次风控，所有cookie可能已失效")

                continue

            except Exception as e:
                logger.error(f"[搜索] 非预期异常: {e}\n{traceback.format_exc()}")
                break

        # 截断到需要的数量
        if len(new_notes) > num:
            new_notes = new_notes[:num]

        # 保存搜索进度
        self.db.update_search_progress(
            query, sort_type, max_page, has_more,
            total_found=len(all_notes), new_found=len(new_notes)
        )

        self.db.update_search_record(record_id, len(new_notes), 'done')
        logger.info(
            f"[搜索] 完成: query='{query}', 排序={sort_type}, "
            f"翻页={start_page}-{max_page}, "
            f"总计={len(all_notes)}, 新笔记={len(new_notes)}/{num}"
        )
        return new_notes

    def fetch_note_detail(self, note_id: str, xsec_token: str,
                          city: str = '', keyword: str = '',
                          proxies: dict = None) -> dict:
        """
        拉取单个笔记详情 + 全部评论（含二级），打包推送AI
        返回: note_info dict 或 None(跳过/失败)
        抛出: FatalError(需中止), BlockedError(需冷却)
        """
        # 检查是否需要拉取
        if not self.db.should_fetch_detail(note_id, NOTE_REFETCH_INTERVAL):
            logger.debug(f"[详情] {note_id} 在 {NOTE_REFETCH_INTERVAL}s 内已拉取，跳过")
            return self.db.get_note(note_id)

        self.rate_limiter.wait_for_detail()
        cookie = self._get_cookie()
        note_url = f"https://www.xiaohongshu.com/explore/{note_id}?xsec_token={xsec_token}"

        logger.debug(f"[详情] 请求: note_id={note_id}, url={note_url}")

        success, msg, res_json = self.xhs_apis.get_note_info(note_url, cookie, proxies)

        # 记录原始返回
        if res_json:
            logger.debug(
                f"[详情] {note_id} 原始返回: success={success}, data_keys={list(res_json.get('data', {}).keys())}")
        else:
            logger.debug(f"[详情] {note_id} 原始返回: success={success}, msg={msg}")

        reason = self._check_response_error(success, str(msg), f'详情 {note_id}', res_json, cookie)

        if not success:
            logger.warning(f"[详情] {note_id} 跳过。原因: {reason}")
            logger.debug(f"[详情] {note_id} 失败响应摘要: {self._summarize_response(res_json)}")
            return None

        # 解析原始数据
        note_data = res_json['data']['items'][0]
        note_data['url'] = note_url
        note_info = handle_note_info(note_data)

        logger.debug(
            f"[详情] {note_id} 解析: title='{note_info.get('title', '')[:50]}', "
            f"type={note_info.get('note_type')}, tags={note_info.get('tags', [])[:5]}"
        )

        # 结构化解析
        parsed = parse_note(note_info, city, keyword)

        # 合并解析结果到note_info
        note_info['city'] = parsed['city']
        note_info['query_keyword'] = parsed['query_keyword']

        # 存入数据库
        self.db.upsert_note(note_info)
        self.db.update_note_detail_fetch_time(note_id)

        # 重置连续风控计数
        self._consecutive_blocks = 0
        self.rate_limiter.reset_block_count()

        # ---- 拉取全部评论（含二级评论）----
        comments_count = 0
        all_comments_parsed = []
        try:
            comments_count, all_comments_parsed = self.fetch_note_comments(
                note_id, xsec_token, proxies
            )
        except (FatalError, BlockedError):
            raise
        except Exception as e:
            logger.warning(f"[详情] {note_id} 评论拉取异常(不影响笔记): {e}")

        # ---- 加入推送队列 ----
        self.db.enqueue_for_push(note_id)

        logger.info(
            f"[详情] {note_id} OK | "
            f"'{note_info.get('title', '')[:30]}' | "
            f"评论: {comments_count}条"
        )
        return note_info

    def fetch_note_comments(self, note_id: str, xsec_token: str,
                            proxies: dict = None) -> tuple:
        """
        拉取笔记的全部评论（一级+二级）
        返回: (总评论数, 全部评论解析列表)
        """
        self.rate_limiter.wait_for_comment()
        cookie = self._get_cookie()

        logger.debug(f"[评论] 开始拉取一级评论: note_id={note_id}")

        # Step 1: 拉取全部一级评论
        success, msg, comments_raw = self.xhs_apis.get_note_all_out_comment(
            note_id, xsec_token, cookie, proxies
        )

        if not success:
            reason = self._check_response_error(success, str(msg), f'评论 {note_id}',
                                                        cookie_str=cookie)
            if not success:
                logger.warning(f"[评论] {note_id} 一级评论拉取失败，已跳过评论采集。原因: {reason}")
                return 0, []

        if not comments_raw:
            logger.debug(f"[评论] {note_id} 无评论")
            return 0, []

        # 截断到最大一级评论数
        max_top = COMMENT_CONFIG.get("max_top_comments", 100)
        if len(comments_raw) > max_top:
            logger.debug(f"[评论] {note_id} 一级评论 {len(comments_raw)} 条，截断到 {max_top}")
            comments_raw = comments_raw[:max_top]

        logger.debug(f"[评论] {note_id} 一级评论: {len(comments_raw)} 条")

        # Step 2: 拉取二级评论（如果配置启用）
        if COMMENT_CONFIG.get("fetch_sub_comments", True):
            max_sub = COMMENT_CONFIG.get("max_sub_comments", 50)
            for i, comment in enumerate(comments_raw):
                if comment.get('sub_comment_has_more', False):
                    try:
                        self.rate_limiter.wait_for_comment_page()
                        cookie = self._get_cookie()
                        success, msg, updated_comment = self.xhs_apis.get_note_all_inner_comment(
                            comment, xsec_token, cookie, proxies
                        )
                        if success and updated_comment:
                            # 截断二级评论
                            subs = updated_comment.get('sub_comments', [])
                            if len(subs) > max_sub:
                                updated_comment['sub_comments'] = subs[:max_sub]
                            comments_raw[i] = updated_comment
                            logger.debug(
                                f"[评论] {note_id} 第{i + 1}条一级评论的二级评论: "
                                f"{len(updated_comment.get('sub_comments', []))} 条"
                            )
                        else:
                            reason = self._check_response_error(success, str(msg), f'二级评论 {note_id}',
                                                                    cookie_str=cookie)
                            logger.warning(
                                f"[评论] {note_id} 第{i + 1}条一级评论的二级评论拉取失败，"
                                f"已跳过该楼中楼。原因: {reason}"
                            )
                    except (FatalError, BlockedError):
                        raise
                    except Exception as e:
                        logger.warning(f"[评论] {note_id} 第{i + 1}条二级评论拉取异常(跳过): {e}")

        # Step 3: 解析全部评论（展平一级+二级）
        all_parsed = parse_comments_batch(comments_raw, note_id)

        logger.debug(f"[评论] {note_id} 解析完成: 总评论={len(all_parsed)}")

        if all_parsed:
            self.db.upsert_comments_batch(all_parsed)

        return len(all_parsed), all_parsed

    def run_search_pipeline(self, city: str, keyword: str, scene: str = '',
                            num: int = None, proxies: dict = None) -> dict:
        """
        完整Pipeline: 搜索 → 拉取详情 → 结构化 → 存库
        返回统计结果
        抛出 FatalError 时调用方应中止
        """
        self._stopped = False
        stats = {
            "city": city,
            "keyword": keyword,
            "scene": scene,
            "searched": 0,
            "fetched": 0,
            "skipped": 0,
            "failed": 0,
            "comments_total": 0,
        }

        logger.info(f"[Pipeline] 开始: city={city}, keyword={keyword}, scene={scene}, num={num}")

        # Step 1: 搜索（FatalError会向上传播）
        search_results = self.search_notes(city, keyword, scene, num, proxies=proxies)
        stats["searched"] = len(search_results)

        if not search_results:
            logger.warning(f"[Pipeline] 未搜索到新笔记: {city} {keyword} {scene}")
            return stats

        # Step 2: 逐个拉取详情+评论
        block_retries = 0
        max_block_retries = 3

        for i, note in enumerate(search_results):
            if self._stopped:
                logger.info("[Pipeline] 收到停止信号，中止详情拉取")
                break

            note_id = note.get('id', '')
            xsec_token = note.get('xsec_token', '')

            if not note_id or not xsec_token:
                logger.warning(f"[Pipeline] 第{i + 1}条缺少note_id或xsec_token，跳过")
                stats["failed"] += 1
                continue

            # 拟人化随机跳过
            if self.rate_limiter.should_random_skip():
                stats["skipped"] += 1
                continue

            logger.info(f"[Pipeline] 进度 {i + 1}/{len(search_results)}: {note_id}")

            # 检查是否需要拉取
            if not self.db.should_fetch_detail(note_id, NOTE_REFETCH_INTERVAL):
                stats["skipped"] += 1
                logger.info(f"[Pipeline] {note_id} 跳过（近期已拉取）")
                continue

            try:
                result = self.fetch_note_detail(note_id, xsec_token, city, keyword, proxies)
                if result:
                    stats["fetched"] += 1
                    block_retries = 0
                    # 统计评论
                    c_count = self.db.get_comments_count(note_id)
                    stats["comments_total"] += c_count
                    # 拟人化休息
                    self.rate_limiter.maybe_micro_break()
                else:
                    stats["failed"] += 1
                    logger.debug(f"[Pipeline] {note_id} 详情返回None，计入失败")

            except FatalError:
                raise

            except BlockedError as be:
                block_retries += 1
                stats["failed"] += 1
                logger.warning(f"[Pipeline] {note_id} 风控拦截 (连续{block_retries}次)")
                self._handle_block(be.cookie_str or '')

                if block_retries >= max_block_retries:
                    logger.error(f"[Pipeline] 连续{max_block_retries}次风控，中止本轮Pipeline")
                    break

            except Exception as e:
                stats["failed"] += 1
                logger.error(f"[Pipeline] {note_id} 非预期异常(跳过): {e}\n{traceback.format_exc()}")
                continue

        logger.info(
            f"[Pipeline] 完成: {city} {keyword} {scene} | "
            f"搜索={stats['searched']} 拉取={stats['fetched']} "
            f"跳过={stats['skipped']} 失败={stats['failed']} "
            f"评论={stats['comments_total']}"
        )
        return stats

    def run_batch_pipeline(self, city: str, keywords: list = None,
                           scenes: list = None, num_per_query: int = None,
                           proxies: dict = None) -> list:
        """
        批量Pipeline: 多个关键词+场景组合
        FatalError 时中止所有组合
        """
        from xhs_spider.config import DEFAULT_KEYWORDS, DEFAULT_SCENES

        keywords = keywords or DEFAULT_KEYWORDS[:3]
        scenes = scenes or DEFAULT_SCENES[:3]

        all_stats = []
        total_combinations = len(keywords) * len(scenes)
        current = 0

        logger.info(
            f"[批量] 开始: city={city}, keywords={keywords}, "
            f"scenes={scenes}, num_per_query={num_per_query}, 总组合={total_combinations}"
        )

        for keyword in keywords:
            for scene in scenes:
                if self._stopped:
                    logger.info("[批量] 收到停止信号")
                    break
                current += 1
                logger.info(f"[批量] === 组合 {current}/{total_combinations}: {city} {keyword} {scene} ===")
                try:
                    stats = self.run_search_pipeline(city, keyword, scene, num_per_query, proxies)
                    all_stats.append(stats)
                except FatalError as e:
                    logger.error(f"[批量] 致命错误，中止所有采集: {e}")
                    raise  # 向上传播

        logger.info(f"[批量] 全部完成: {len(all_stats)}/{total_combinations} 个组合")
        return all_stats

    def _handle_block(self, cookie_str: str):
        """处理风控：标记cookie + 冷却 + 轮换"""
        if cookie_str:
            self.cookie_pool.mark_blocked(cookie_str)
        self.cookie_pool.rotate()
        self.rate_limiter.trigger_cooldown()
        stats = self.cookie_pool.get_stats()
        logger.warning(
            f"[风控] 触发冷却+轮换 | "
            f"可用={stats['available']}, 风控={stats['blocked']}, 过期={stats['expired']}"
        )
        # 所有cookie不可用时抛出致命错误
        if self.cookie_pool.all_unavailable():
            raise FatalError("所有cookie均不可用（过期或风控中），采集中止")
