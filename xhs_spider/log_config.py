# encoding: utf-8
"""
小红书数据采集框架 - 日志配置模块
"""
import sys

from loguru import logger

from xhs_spider.config import DATA_DIR

LOG_DIR = DATA_DIR / "logs"


def setup_logger():
    """
    配置日志系统
    - 控制台：INFO级别，简洁格式
    - 文件：DEBUG级别，完整格式（含参数/结果），按天轮转
    - 错误文件：WARNING及以上，单独记录
    """
    LOG_DIR.mkdir(parents=True, exist_ok=True)

    # 移除默认handler
    logger.remove()

    # 控制台输出：INFO级别
    logger.add(
        sys.stderr,
        level="INFO",
        format="<green>{time:YYYY-MM-DD HH:mm:ss}</green> | <level>{level: <8}</level> | {message}",
        colorize=True,
    )

    # 全量日志文件：DEBUG级别，按天轮转，保留30天
    logger.add(
        str(LOG_DIR / "xhs_spider_{time:YYYY-MM-DD}.log"),
        level="DEBUG",
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {message}",
        rotation="00:00",
        retention="30 days",
        encoding="utf-8",
        enqueue=True,
    )

    # 错误日志文件：WARNING及以上，单独记录
    logger.add(
        str(LOG_DIR / "xhs_spider_error_{time:YYYY-MM-DD}.log"),
        level="WARNING",
        format="{time:YYYY-MM-DD HH:mm:ss.SSS} | {level: <8} | {name}:{function}:{line} | {message}",
        rotation="00:00",
        retention="60 days",
        encoding="utf-8",
        enqueue=True,
    )

    logger.info(f"日志系统初始化完成，日志目录: {LOG_DIR}")


class FatalError(Exception):
    """致命错误：需要中止程序（鉴权失败、IP封禁、cookie全部失效等）"""
    pass


class BlockedError(Exception):
    """风控拦截：触发频率限制、验证码等，需要冷却但不一定中止"""
    def __init__(self, message='', cookie_str: str = None):
        super().__init__(message)
        self.cookie_str = cookie_str


# 需要中止的HTTP状态码和错误特征
FATAL_INDICATORS = [
    '401', 'unauthorized', '鉴权', '登录', 'login',
    'invalid cookie', 'cookie失效', 'cookie过期',
]

# 需要冷却但可以继续的风控特征
BLOCK_INDICATORS = [
    '403', 'forbidden', 'blocked', '限制', '频繁',
    '验证', 'captcha', '风控', '人机验证',
]

# 可以跳过继续下一条的普通错误特征
SKIP_INDICATORS = [
    '404', 'not found', '已删除', '不存在', '笔记不存在',
    'timeout', '超时', 'connection',
]


def classify_error(msg: str) -> str:
    """
    对错误信息进行分类
    返回: 'fatal' | 'blocked' | 'skip' | 'unknown'
    """
    msg_lower = str(msg).lower()

    for indicator in FATAL_INDICATORS:
        if indicator in msg_lower:
            return 'fatal'

    for indicator in BLOCK_INDICATORS:
        if indicator in msg_lower:
            return 'blocked'

    for indicator in SKIP_INDICATORS:
        if indicator in msg_lower:
            return 'skip'

    return 'unknown'
