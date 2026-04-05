# XHS Data Spider — 小红书数据采集框架

[![License: MIT](https://img.shields.io/badge/License-MIT-yellow.svg)](https://opensource.org/licenses/MIT)

基于 [cv-cat/Spider_XHS](https://github.com/cv-cat/Spider_XHS) 二次开发，在其小红书 API 基础上扩展了 **结构化数据采集框架**，支持关键词搜索、笔记详情+评论全量拉取、本地结构化存储、数据导出及可选的数据后台推送。

> **致谢**：感谢 [cv-cat](https://github.com/cv-cat) 提供的 Spider_XHS 项目，本框架复用了其 `apis/` 和 `xhs_utils/` 模块。

---

## 功能特性

- **关键词采集** — 输入关键词即可搜索并拉取笔记详情+全部评论
- **城市场景采集** — 城市 × 关键词 × 场景 批量组合采集
- **采集模式选择** — 每次采集可选「快速采集」（单次执行）或「拟人化采集」（持续运行）
- **智能搜索策略** — 自动翻页、去重、搜索进度记忆、多排序方式轮换
- **安全策略** — Cookie池轮换、滑动窗口限流、风控冷却、随机延迟
- **Cookie治理** — 区分 Cookie 过期/失效 与 风控拦截，失效自动禁用，风控冷却后恢复
- **结构化存储** — 统一保存笔记、评论、搜索记录、推送队列等本地数据
- **数据导出** — 笔记/评论导出为 Excel，待推送数据导出为 JSON
- **数据后台推送** — 可选推送至外部 HTTP API，支持分批推送+数据版本号增量推送
- **定时任务** — 支持持续运行和单次执行（`--once`），适配 cron 调度

---

## 🎨效果图
### 首页
![image](./assests/index.png)
### 关键词搜索
![image](./assests/keyword-search.png)
### 导出
![image](./assests/export.png)
### 导出excel结果
![image](./assests/export-result.png)

## 项目结构

```
Spider_XHS/
├── xhs_spider/               # 数据采集框架（核心模块）
│   ├── config.py             # 配置管理（从 .env 加载）
│   ├── db.py                 # SQLite 数据库（笔记/评论/推送队列/搜索记录）
│   ├── spider.py             # 爬虫核心（搜索+详情+评论 Pipeline）
│   ├── data_parser.py        # 数据结构化与文本清洗
│   ├── backend_client.py     # 数据后台推送客户端
│   ├── exporter.py           # 数据导出（Excel / JSON）
│   ├── cli.py                # 交互控制台
│   ├── scheduler.py          # 定时任务调度器
│   ├── cookie_pool.py        # Cookie 池（线程安全，轮换+风控标记）
│   ├── rate_limiter.py       # 限流器（随机延迟+滑动窗口+冷却）
│   └── log_config.py         # 日志配置
├── migrations/               # 数据库迁移脚本
├── apis/                     # 小红书 API 封装（来自上游 Spider_XHS）
├── xhs_utils/                # 工具函数（来自上游 Spider_XHS）
├── xhs_main.py               # 交互控制台入口
├── xhs_scheduler.py          # 定时任务入口
├── start.bat                 # Windows 启动脚本
├── start.sh                  # Linux 启动脚本
├── .env                      # 环境变量配置
└── datas/                    # 数据目录（自动创建）
    ├── xhs_data.db           # SQLite 数据库
    ├── logs/                 # 日志文件
    └── export_*.xlsx         # 导出文件
```

---

## 快速开始

### 1. 环境要求

- Python 3.7+
- Node.js 18+

### 2. 安装依赖

```bash
pip install -r requirements.txt
npm install
```

### 3. 配置

编辑项目根目录的 `.env` 文件：

```env
# ===== 必填 =====
SEARCH_SCENES=公园,咖啡店,商场,餐厅,民宿
SEARCH_KEYWORDS=探店,打卡,推荐

# ===== 可选 =====
SEARCH_CITIES=广州,深圳
NOTES_PER_QUERY=20
NOTE_REFETCH_HOURS=24
COOKIE_POOL_FILE=cookies.json
BACKEND_ENABLED=false
BACKEND_URL=http://localhost:8000
```

配置 Cookie（选其一）：
- **方式一**：在 `.env` 中设置 `COOKIES='你的cookie'`
- **方式二**（推荐）：创建 `cookies.json`，支持多 Cookie 轮换

```json
[
  "cookie_string_1",
  "cookie_string_2"
]
```

> Cookie 获取方式：浏览器 F12 → 网络 → 找到任意小红书请求 → 复制 Cookie 头

### 4. 启动

**Windows:**
```bash
start.bat
```
> 必要情况下，需要在powershell中执行 `$env:PYTHONUTF8=1`，再运行脚本

**Linux:**
```bash
chmod +x start.sh
./start.sh
```

**直接运行:**
```bash
python xhs_main.py
```

---

## 使用说明

### 交互控制台菜单

```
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
```

### 采集方式

每次选择采集后，会进一步确认：

- **快速采集** — 执行一次，完成后返回菜单
- **拟人化采集** — 前台持续运行，模拟真人浏览行为，Ctrl+C 退出

### 定时任务

```bash
# 持续运行模式（长期驻留，按 CRAWL_INTERVAL 间隔循环采集）
python xhs_scheduler.py

# 单次执行模式（适合 cron 调度）
python xhs_scheduler.py --once
```

---

## 数据库说明

框架默认使用 SQLite，本地数据库文件位于：

```text
datas/xhs_data.db
```

### 核心表

- `notes`：笔记主表，保存笔记正文、互动数据、城市、搜索关键词、原始响应等
- `comments`：评论表，保存一级评论和二级评论，`parent_comment_id` 为空表示一级评论
- `push_queue`：待推送队列表，记录推送状态、版本号、失败原因
- `search_records`：搜索记录表，保存搜索词、排序方式、翻页进度和统计信息

### 查看数据库

可以使用任意 SQLite 工具打开，例如：

```bash
sqlite3 datas/xhs_data.db
```

常用查询示例：

```sql
SELECT COUNT(*) FROM notes;
SELECT COUNT(*) FROM comments;
SELECT city, COUNT(*) FROM notes GROUP BY city ORDER BY COUNT(*) DESC;
SELECT status, COUNT(*) FROM push_queue GROUP BY status;
SELECT note_id, title, comment_count FROM notes ORDER BY fetch_time DESC LIMIT 20;
```

### 评论层级说明

- `comments.parent_comment_id = ''`：一级评论
- `comments.parent_comment_id != ''`：二级评论

导出到 Excel 时：

- 单独导出评论会带上 `父评论ID` 和 `评论层级`
- 导出“笔记+评论”会生成两个工作表：`笔记数据` 和 `评论数据`
- 导出数量支持输入 `0` 表示全部，导出逻辑采用流式写入以降低大数据量时的内存占用

### 备份建议

- 建议定期备份 `datas/xhs_data.db`
- 若需要迁移或排障，也可一并保留 `datas/logs/` 下的日志文件

---

## 数据后台对接

框架支持将采集的笔记及评论数据批量推送至外部 HTTP API 做进一步处理。

### 启用

```env
BACKEND_ENABLED=true
BACKEND_URL=http://localhost:8000
BACKEND_API_KEY=your_api_key
```

### 推送机制

- **分批推送** — 按 `BACKEND_BATCH_SIZE`（默认 10）分批
- **增量推送** — 基于数据版本号（`data_version` / `push_version`），同一笔记数据更新后会自动重新推送
- **自动 + 手动** — 定时任务自动推送，交互菜单支持手动触发

### 接口约定

```json
POST /push
请求体:
{
    "items": [
        {
            "note_id": "xxx",
            "city": "深圳",
            "query_keyword": "探店",
            "title": "笔记标题",
            "content": "完整正文",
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

响应体:
{
    "success": true,
    "data": [
        { "note_id": "xxx", "status": "ok" },
        { "note_id": "yyy", "status": "error", "msg": "..." }
    ]
}
```

详细数据结构见 `xhs_spider/backend_client.py` 文件头部注释。

---

## 安全策略

| 策略 | 默认值 |
|------|--------|
| 搜索间隔 | 3-6 秒随机 |
| 详情间隔 | 2-5 秒随机 |
| 评论间隔 | 2-4.5 秒随机 |
| 搜索频率上限 | 15 次/分钟 |
| 详情频率上限 | 20 次/分钟 |
| Cookie 轮换 | 每 10 次请求 |
| Cookie 失效处理 | 自动标记为过期并永久禁用 |
| 风控处理 | 自动冷却、临时禁用并轮换 |
| 活跃时段 | 8:00-23:00 |

---

## 开源合规与安全建议

- 本项目为基于上游 `cv-cat/Spider_XHS` 的二次开发版本，公开发布时建议继续保留上游仓库链接、作者署名和必要致谢说明。
- 若你准备将当前分支单独开源，请在发布前再次核对上游项目的授权范围，并为你的仓库补充明确的 `LICENSE` 文件与二次开发声明。
- 当前仓库根目录尚未包含 `LICENSE` 文件；若要公开发布，建议先补齐许可证文本，再决定是否允许他人复制、修改和分发。
- 当前框架聚焦于 **数据采集、结构化存储、导出与可选推送**，不建议在公开版文档中加入任何账号注入、自动发布、绕过校验或批量操控平台内容的说明。
- 请勿在仓库中提交以下敏感内容：`cookies.json`、`.env` 中的真实 Cookie、`BACKEND_API_KEY`、生产环境数据库导出、包含隐私数据的日志文件。
- 提交 Issue、日志或报错截图时，请先脱敏处理账号、Cookie、请求头、接口地址、手机号、群二维码等信息。
- 若项目用于公开演示或分发，建议在 `README`、仓库首页与发布页同步保留“仅供学习交流、遵守法律法规与平台规则”的限制说明。

## 联系方式与交流

- **问题反馈**：建议优先使用仓库 `Issues` 提交 Bug、报错日志和复现步骤。
- **代码协作**：功能建议或修复可通过 `Pull Request` 提交，便于公开审阅与留痕。
- **安全问题**：若涉及账号、Cookie、接口密钥或隐私数据，建议通过维护者私有邮箱或仓库安全联系方式沟通，不要直接公开在 Issue 中。
- **交流群**：开源版本建议优先使用 GitHub Discussions / Issues 作为公开交流渠道；后续看情况补充微信群、QQ群、Telegram 等。

---

## 致谢

本项目基于 [cv-cat/Spider_XHS](https://github.com/cv-cat/Spider_XHS) 二次开发，感谢原作者提供的小红书 API 封装。

## 免责声明

本项目仅供学习交流使用。请遵守相关法律法规和平台服务协议，不得将采集数据用于任何违法违规用途。使用本项目造成的一切后果由使用者自行承担。
