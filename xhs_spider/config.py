# encoding: utf-8
"""
小红书数据采集框架 - 配置模块

本模块从 .env 文件加载配置项，部分配置为必填项。

必填配置项（缺失时启动报错）:
    SEARCH_SCENES    - 搜索场景列表（逗号分隔）
    SEARCH_KEYWORDS  - 搜索关键词列表（逗号分隔）

可选配置项（有默认值）:
    SEARCH_CITIES                - 搜索城市列表，默认"深圳"
    NOTES_PER_QUERY              - 每组合拉取数量，默认20
    NOTE_REFETCH_HOURS           - 笔记重复拉取间隔（小时），默认24
    SEARCH_PROGRESS_EXPIRE_HOURS - 搜索进度过期时间（小时），默认6
    COOKIE_POOL_FILE             - Cookie池文件名，默认cookies.json
    BACKEND_ENABLED              - 是否启用数据后台，默认false
    BACKEND_URL                  - 数据后台地址，默认http://localhost:8000
    BACKEND_API_KEY              - 数据后台API密钥，默认空
    CRAWL_INTERVAL               - 采集间隔（秒），默认14400（4小时）
    BACKEND_PUSH_INTERVAL        - 推送间隔（秒），默认1800（30分钟）

配置文件位置: 项目根目录/.env
"""
import os
import sys
import json
from pathlib import Path
from loguru import logger
from dotenv import load_dotenv

# 加载 .env 文件
load_dotenv()

# ============================================================
# 项目路径
# ============================================================
PROJECT_ROOT = Path(__file__).resolve().parent.parent
DATA_DIR = PROJECT_ROOT / "datas"
DB_DIR = PROJECT_ROOT / "datas"
DB_PATH = DB_DIR / "xhs_data.db"

# ============================================================
# Cookie池配置
# ============================================================
COOKIE_POOL_FILE = PROJECT_ROOT / os.getenv("COOKIE_POOL_FILE", "cookies.json")

# ============================================================
# 限流 & 安全策略
# ============================================================
RATE_LIMIT = {
    "search_interval": [3.0, 6.0],
    "detail_interval": [2.0, 5.0],
    "page_interval": [2.0, 4.0],
    "max_search_per_minute": 15,
    "max_detail_per_minute": 20,
    "cookie_rotate_every": 10,
    "cooldown_on_block": 60,
    "comment_interval": [2.0, 4.5],
    "comment_page_interval": [1.5, 3.0],
    "max_comment_per_minute": 20,
}

# ============================================================
# 帖子拉取间隔（秒） [env: NOTE_REFETCH_HOURS]
# ============================================================
NOTE_REFETCH_INTERVAL = int(os.getenv("NOTE_REFETCH_HOURS", 24)) * 3600


# ============================================================
# 搜索策略 [env]
# SEARCH_SCENES 和 SEARCH_KEYWORDS 为必填项
# ============================================================
def _parse_env_list(key: str, fallback: str = '') -> list:
    """从环境变量解析逗号分隔的列表"""
    raw = os.getenv(key, fallback).strip()
    if not raw:
        return []
    return [item.strip() for item in raw.split(',') if item.strip()]


DEFAULT_SCENES = _parse_env_list("SEARCH_SCENES")
DEFAULT_KEYWORDS = _parse_env_list("SEARCH_KEYWORDS")

# 每个关键词组合默认拉取的笔记数量 [env: NOTES_PER_QUERY]
DEFAULT_NOTES_PER_QUERY = int(os.getenv("NOTES_PER_QUERY", 20))

# 搜索进度过期时间（秒） [env: SEARCH_PROGRESS_EXPIRE_HOURS]
SEARCH_PROGRESS_EXPIRE = int(os.getenv("SEARCH_PROGRESS_EXPIRE_HOURS", 6)) * 3600

# 搜索排序方式：0 综合, 1 最新, 2 最多点赞
DEFAULT_SORT_TYPE = 0
# 笔记类型：0 不限, 1 视频, 2 图文
DEFAULT_NOTE_TYPE = int(os.getenv("NOTE_TYPE", 2))
# 笔记时间范围：0 不限, 1 一天内, 2 一周内, 3 半年内
DEFAULT_NOTE_TIME = int(os.getenv("NOTE_TIME", 3))

# ============================================================
# 评论拉取配置
# ============================================================
COMMENT_CONFIG = {
    "max_top_comments": 100,
    "max_sub_comments": 50,
    "fetch_sub_comments": True,
}

# ============================================================
# 拟人化行为配置
# ============================================================
HUMAN_LIKE = {
    "round_rest": [120, 300],
    "micro_break_every": 5,
    "micro_break": [10, 20],
    "random_skip_rate": 0.05,
    "block_cooldown_multiplier": 2.0,
    "active_hours": (8, 23),
}

# ============================================================
# 数据后台API配置 [env]
# 本项目采集原始数据，可选推送至外部数据后台
# ============================================================
DATA_BACKEND = {
    "base_url": os.getenv("BACKEND_URL", "http://localhost:8000").rstrip("/"),
    "health_endpoint": os.getenv("BACKEND_HEALTH_EP", "/health"),
    "push_endpoint": os.getenv("BACKEND_PUSH_EP", "/push"),
    "api_key": os.getenv("BACKEND_API_KEY", ""),
    "timeout": int(os.getenv("BACKEND_TIMEOUT", 30)),
    "batch_size": int(os.getenv("BACKEND_BATCH_SIZE", 10)),
    "enabled": os.getenv("BACKEND_ENABLED", "false").lower() == "true",
}

# ============================================================
# 定时任务配置 [env]
# ============================================================
SCHEDULER = {
    "crawl_interval": int(os.getenv("CRAWL_INTERVAL", 14400)),
    "push_interval": int(os.getenv("BACKEND_PUSH_INTERVAL", 1800)),
    "cities": _parse_env_list("SEARCH_CITIES", "深圳"),
    "notes_per_query": DEFAULT_NOTES_PER_QUERY,
}


# ============================================================
# 辅助函数
# ============================================================
def load_cookie_pool() -> list:
    """从 cookie池文件 加载cookie列表"""
    cookies = []
    if COOKIE_POOL_FILE.exists():
        try:
            with open(COOKIE_POOL_FILE, 'r', encoding='utf-8') as f:
                data = json.load(f)
                if isinstance(data, list):
                    cookies = [c for c in data if c and isinstance(c, str)]
        except Exception as e:
            logger.error(f"加载cookie池文件失败: {e}")
    return cookies


def ensure_dirs():
    """确保必要的目录存在"""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DB_DIR.mkdir(parents=True, exist_ok=True)


def validate_config():
    """
    校验必填配置项，缺失时打印提示并退出
    应在程序启动时调用
    """
    errors = []
    if not DEFAULT_SCENES:
        errors.append(
            "SEARCH_SCENES 未配置！请在 .env 中设置，例如:\n"
            "  SEARCH_SCENES=公园,咖啡店,商场,餐厅,民宿"
        )
    if not DEFAULT_KEYWORDS:
        errors.append(
            "SEARCH_KEYWORDS 未配置！请在 .env 中设置，例如:\n"
            "  SEARCH_KEYWORDS=探店,打卡,推荐"
        )
    if errors:
        print("\n" + "=" * 50)
        print("  ❌ 配置错误 - 缺少必填项")
        print("=" * 50)
        for e in errors:
            print(f"\n  • {e}")
        print(f"\n  配置文件路径: {PROJECT_ROOT / '.env'}")
        print("=" * 50 + "\n")
        sys.exit(1)
