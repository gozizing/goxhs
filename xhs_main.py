# encoding: utf-8
"""
小红书数据采集系统 - 交互控制台入口

使用: python xhs_main.py
配置: .env + cookies.json
"""
import sys
import os

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from xhs_spider.cli import main

if __name__ == '__main__':
    main()
