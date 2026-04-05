# encoding: utf-8
"""
小红书数据采集系统 - 定时任务入口

使用:
    python xhs_scheduler.py          # 持续运行
    python xhs_scheduler.py --once   # 单次执行

配置: .env + cookies.json
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from dotenv import load_dotenv

load_dotenv()

from xhs_spider.scheduler import XhsScheduler


def main():
    scheduler = XhsScheduler()

    if len(sys.argv) > 1 and sys.argv[1] == '--once':
        # 单次执行模式
        scheduler.run_once()
    else:
        # 持续运行模式
        scheduler.start()


if __name__ == '__main__':
    main()
