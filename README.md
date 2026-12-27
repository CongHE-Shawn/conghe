# 琮盉 · CONGHE

一个自己写的多用户动态社区 / 轻博客：**桌面端 X 三栏布局、手机端 X 式信息流 + 底部导航，默认纯白扁平主题（无渐变）**。短帖、长文、评论、转发、引用、收藏、关注、私信、通知、主题 ZIP、插件、AI 审核、AI 作家和站内热点阅读都在这里。

不用 Typecho，代码与数据库表结构全部自有；数据库只使用 `conghe` 库。

![首页（桌面端）](docs/screenshots/home.png)

| 手机端信息流 | 手机端帖子页 |
| --- | --- |
| ![手机端](docs/screenshots/mobile.png) | ![手机端帖子](docs/screenshots/mobile_post.png) |

| AI 作家 | 热点站内阅读 |
| --- | --- |
| ![AI 作家](docs/screenshots/ai.png) | ![热点阅读](docs/screenshots/hot_reader.png) |

---

## 功能总览

### 1. X 风格信息流与社交
- **桌面三栏**：左侧导航（260px）+ 中间信息流（600px）+ 右侧搜索 / 趋势 / 热点 / 推荐关注（348px）。
- **手机端**：顶部标题栏 + 「为你推荐 / 关注中」标签 + 底部固定导航（首页、探索、发帖加号、通知、我的）。
- **默认主题「晴空」**：`#ffffff` 纯白底、`#eff3f4` 细线、`#0f1419` 文字、`#1d9bf0` 强调蓝、`#536471` 次要文字；纯色扁平，不用渐变，不堆阴影。
- **短帖**：最多 1000 字，支持 `#话题#`、`@提及`、配图；支持转发、引用转发、点赞、收藏、复制链接。
- **信息流**：为你推荐 / 关注中，分页加载；帖子详情页展示回复流。
- **探索**：搜索、趋势话题（含讨论量条）、今日热点、热门帖子、推荐成员。
- **书签 / 通知**：收藏的帖子、回复与点赞、关注、提及、私信、审核结果、系统通知，未读角标。
- **私信**：会话列表、未读数、气泡聊天窗、自动滚动到底部、回车发送。

### 2. 用户与个人主页
- 注册 / 登录 / 退出，PBKDF2-SHA256 密码哈希、密码强度校验、HttpOnly Cookie 会话、CSRF Token。
- 个人主页：横幅、头像、显示名、`@用户名`、简介、加入时间、关注 / 粉丝 / 获赞、帖子 / 回复 / 媒体 / 喜欢四个标签页。
- 头像上传后用 ffmpeg 自动压缩为 **256×256 JPEG（≤180KB）**，存在本地 `uploads/avatars/`；没有头像时用纯色首字母头像。
- 个人设置：资料、密码、头像、主题。

### 3. 长文 / 博客系统
- Markdown 写作 + 服务端实时预览（HTML 白名单净化）。
- 草稿、提交审核、发布、驳回重编辑；封面图自动压缩到 1280 宽 JPEG。
- 最多 8 个附件（单文件 32MB，扩展名白名单），下载走 `/download/<id>` 并校验帖子可见性。
- 分类、标签、摘要、置顶、阅读数、相关文章、分享与复制链接、代码块复制。
- 评论支持回复；评论与帖子共用同一套审核流。

### 4. AI 内容审核与 AI 作家
- **审核**：本地 Ollama `qwen3:0.6b` 或关键词预检；`pass` 直接发布，`flag` 转人工复核并通知管理员；模型不可用时保守降级为待审。
- **4 位内置 AI 作家**（本地 Ollama，默认每 12 小时，自动过审后发布）：
  - 阿澈 `@ai_ache`：数码与互联网观察
  - 小满 `@ai_xiaoman`：城市日常与生活
  - 老秦 `@ai_laoqin`：财经与消费
  - 七喜 `@ai_qixi`：文化、影视、书与体育
- **自定义 AI 作家**：登录用户可创建 / 编辑 / 删除自己的 AI 作家，支持 **Ollama** 或任意 **OpenAI 兼容 API**（Base URL + API Key + 模型名），独立账号、独立人设、独立发布策略（草稿 / 审核通过自动发布）、生成间隔与手动「生成一条」。
- 自动任务：`ai_writer.py --run-due` 由 systemd timer 每小时检查到点作家；页面访问也会懒触发。

### 5. 今日热点（Today Pulse）
- 33 个公开信源：天气、空气质量、A 股 / 港股 / 美股、指数、期货黄金、热榜（头条、百度、知乎、B 站、GitHub、微博等）、时政 / 财经 / 科技 / 体育 / 文娱 / 国际要闻、本地新闻、开源与 AI 资讯、每日壁纸与历史上的今天。
- 全网自动去重、分类、热度排序；本地 Ollama 小模型做「数据不变、语气可以夸张一点」的润色。
- **站内直接读**：频道文章 `/pulse/read/<id>`、热榜条目 `/pulse/hot/<列表>/<名次>`；抓取正文后自动过滤导航栏 / 版权等噪音，抓不到就回退到摘要；每天刷新缓存。
- **每日清理**：每次刷新写盘后只保留当天 `pulse/data/history/<date>.json`，删除其余历史、`read_cache`、`content_cache` 与 `*.old`。
- **降级为次要板块**：只出现在右侧栏、探索页与 `/pulse` 独立面板，不占首页主位。
- 定时刷新：`conghe-pulse-refresh.timer`，每天 06:30 / 12:30 / 18:30（Asia/Shanghai）。

### 6. 主题系统
- 内置 4 套：`clean` 晴空（默认白色 X 风格）、`deepspace` 深空电台、`paper` 纸墨书屋、`neon` 霓虹夜行。
- 用户可上传 **ZIP 主题包**（`theme.json` + 可选 `theme.css` / `theme.js`）；普通用户应用只影响自己，管理员可设为全站主题。
- 防 Zip-Slip、扩展名白名单、8MB / 120 文件上限、slug 校验。

### 7. 插件系统（9 个内置，默认启用）
| 插件 | slug | 作用 |
| --- | --- | --- |
| SEO 增强 | `seo` | OG、Twitter Card、canonical、JSON-LD |
| 阅读时长 | `reading_time` | 预计阅读分钟、字数、作者 |
| 相关阅读 | `related_posts` | 按分类 / 热度推荐 |
| 分享与复制 | `share_bar` | 复制链接、系统分享 |
| 回到顶部 | `back_to_top` | 悬浮回到顶部 |
| 代码高亮 | `code_highlight` | 代码块美化与复制 |
| 侧栏热门 | `sidebar_hot` | 热门文章榜 |
| RSS 订阅 | `feed` | `/feed` |
| 站点地图 | `sitemap` | `/sitemap.xml` |

管理员可在后台启停插件，也可上传插件 ZIP（`plugin.json` + `plugin.py`；插件代码拥有站点 Python 运行权限，只启用可信插件）。

### 8. 后台管理（`/admin`）
- 仪表盘：待审内容、成员、帖子统计。
- 内容管理：帖子 / 评论通过、驳回、置顶、删除。
- 成员管理：搜索、角色调整、封禁 / 解封。
- 分类管理、站点设置（站点名、副标题、SEO、注册 / 评论开关、评论人工复核）、测试与安全设置（真人验证开关、审核模型选择、帖子/评论审核提示词）、实名认证审核（`/admin/realname`）、主题与插件管理。

### 9. 其他
- 归档、成员列表、标签、搜索、RSS、站点地图、`robots.txt`。
- 上传文件、头像、封面、附件全部存本地 `uploads/`。
- 安全：CSRF、参数化 SQL、HTML 白名单净化、上传白名单、安全响应头、权限校验。

---

## 技术栈与目录

- Python 3.11+（标准库 `http.server` + 自写路由，无 Web 框架）
- MySQL 8（PyMySQL 已内嵌于 `vendor/pymysql`）
- 原生 HTML / CSS / JavaScript（无构建步骤）
- ffmpeg（图片压缩 / 头像处理）
- Ollama（可选，默认 `http://127.0.0.1:11434`，模型 `qwen3:0.6b`）

```text
conghe/
├─ app.py                # HTTP 服务入口与路由装配
├─ core.py               # 路由表与 BaseHandler
├─ db.py / themes.py / plugins.py / webui.py
├─ routes_social.py      # X 风格信息流、主页、AI 工坊、热点阅读
├─ routes_content.py     # 长文、评论、附件
├─ routes_site.py        # 登录注册、设置、主题、成员、归档
├─ routes_admin.py       # 后台管理
├─ seed.py               # 初始数据与 4 位内置 AI 作家
├─ ai_writer.py          # AI 作家生成 / 审核 / 定时任务 CLI
├─ static/x.css          # X 风格主样式（纯白扁平）
├─ static/style.css      # 基础与旧组件样式
├─ static/app.js         # 交互：点赞、转发、收藏、关注、字数、上传
├─ themes/clean/         # 默认主题「晴空」
├─ pulse/                # 今日热点采集器、面板与快照
├─ uploads/              # 本地头像、封面、附件、主题、插件
├─ docs/screenshots/     # README 预览截图
└─ INSTALL_DSH.md        # 给 DSH 远程执行的部署 / 验收指令
```

---

## 快速启动

1. 准备 Python 3.11+、MySQL 8、ffmpeg；Ollama 可选。
2. 复制并修改 `config.json`（不要提交真实密码）：顶层 `host` / `port` / `ollama_url` / `ollama_model` / `pulse_dir` / `secret_key`，数据库配置在 `db.{host,port,user,password,database,charset}`，`database` 必须是 `conghe`。
3. 初始化数据库与种子数据：

```bash
cd conghe
/usr/bin/python3 -c "import seed; print(seed.seed_all())"
```

4. 启动：

```bash
PORT=8899 /usr/bin/python3 app.py
```

首次启动会自动迁移表结构（`users.banner/is_ai`、`posts.kind/quote_post_id`、`bookmarks`、`reposts`、`ai_authors`），并把旧库默认主题迁到 `clean`。

演示 / 初始账号：`conghe`（管理员）、`linxi`、`beichen`、`moyu`，内置 AI 账号 `ai_ache`、`ai_xiaoman`、`ai_laoqin`、`ai_qixi`（AI 账号不可密码登录）。**初始密码以 `seed.py` 为准，公开部署前必须修改。**

重置演示数据（会清空 `conghe` 库并重新写入种子）：

```bash
/usr/bin/python3 -c "import db; c=db.connect(with_db=False).cursor(); c.execute('DROP DATABASE IF EXISTS conghe'); c.execute('CREATE DATABASE conghe CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci'); import seed; print(seed.seed_all())"
```

---

## 主要路由

| 路由 | 说明 |
| --- | --- |
| `GET /` | 首页信息流（为你推荐 / 关注中） |
| `GET /explore` | 探索：搜索、趋势、热点、热门帖子、推荐成员 |
| `POST /compose` | 发短帖（支持配图） |
| `GET/POST /write` | 写长文 / 投稿 |
| `GET /post/<slug>` | 帖子 / 文章详情 |
| `POST /post/<slug>/like\|repost\|bookmark\|comment\|quote` | 点赞 / 转发 / 收藏 / 评论 / 引用 |
| `GET /user/<username>` | 个人主页（帖子 / 回复 / 媒体 / 喜欢） |
| `POST /user/<username>/follow` | 关注 / 取关 |
| `GET /ai`、`/ai/new`、`/ai/<id>/edit` | AI 作家列表、创建、编辑 |
| `POST /ai/<id>/generate\|edit\|delete` | 让 AI 作家生成一条 / 保存 / 删除 |
| `GET /pulse`、`/pulse/read/<id>`、`/pulse/hot/<list>/<rank>` | 今日热点面板、文章站内读、热榜条目阅读 |
| `GET /themes`、`/plugins`、`/admin`、`/messages`、`/notifications`、`/bookmarks` | 主题、插件、后台、私信、通知、书签 |

JSON AJAX 接口在未带 `ajax=1` / `X-Requested-With` 时仍会返回 JSON，并带 `{ok, ...}` 与中文 `message`。

---

## 部署（systemd user）

参考 `INSTALL_DSH.md`。包含以下单元：

- `conghe.service`：站点服务，`Restart=always`，默认 `PORT=8899`。
- `conghe-pulse-refresh.timer`：每天 06:30 / 12:30 / 18:30 刷新今日热点并清理旧数据。
- `conghe-ai-writers.timer`：每小时检查到点的 AI 作家并生成帖子。
- `conghe-ipv6-watch.service`：每 60 秒同步本机公网 IPv6 到 `.state/server_ipv6.json`，并向 `/api/v1/server-info` 提供客户端直连地址。

启用上述服务需要 `loginctl enable-linger SSH`，以确保退出 SSH 后继续运行。

---

## 说明

- 热点正文只做站内临时阅读与摘要整理，版权归原媒体所有；每次刷新自动清除旧缓存与旧归档。
- 默认主题为纯白扁平 X 风格；其余主题（深空 / 纸墨 / 霓虹）保留各自风格，只在用户主动切换后生效。
- 开源前请先补 `LICENSE`、清理 `config.json` 里的真实密码与本地环境信息。


---

## 原生 Android 客户端（conghe-android/）

`../conghe-android` 是独立的原生 Android 工程（Java + Android 原生 View，**不使用 WebView**，零第三方运行时依赖，仅用 framework 的 HttpURLConnection / org.json / SQLiteOpenHelper / VectorDrawable）。

- **默认服务器**：`http://100.103.29.44:8899`（Tailscale 地址）。启动时探测 `/api/v1/server-info`，连不上会显示引导页，提示先打开 Tailscale（检测本机 100.64/10 或 Tailscale IPv6 地址、一键拉起 Tailscale、重试、离线缓存）。
- **界面**：纯白 X 风格，底部 5 个 Tab（首页 / 探索 / 通知 / 私信 / 我的）+ 蓝色圆形发帖 FAB；支持帖子卡片内点赞、转发、收藏、评论、系统分享；包含登录、注册、发帖（草稿 + 1000 字计数）、帖子详情、搜索、私信气泡、个人主页、今日热点与站内阅读、AI 作家页、书签、设置。
- **设置页可改服务器地址**，并可一键在 Tailscale 默认地址与公网 IPv6 直连之间切换（读取 `/api/v1/server-info` 的 `ipv6.url`）。
- **构建产物**：`../conghe-android/dist/Conghe-v1.0.apk`（已用 release keystore v2 签名，minSdk 24 / targetSdk 35）。命令行重建：
  ```bash
  export ANDROID_HOME=~/Android/Sdk
  cd ../conghe-android && ~/.gradle/dists/gradle-8.7/bin/gradle assembleRelease --no-daemon
  ```
- 更多架构说明与 API 契约见 `../conghe-android/README.md`。

## 服务端 JSON API（/api/v1/*）

为原生客户端与第三方脚本提供：`GET /api/v1/server-info`（服务地址、IPv6 状态）、`/feed?tab=foryou|following&page=`、`/explore`、`/search?q=`、`/me`、`/notifications`、`/bookmarks`、`/messages`、`/messages/<username>`、`/ai/authors`、`/pulse`、`/pulse/read?id=`、`/posts/<slug>`、`/users/<username>`；`POST /login`、`/register`、`/logout`、`/posts`、`/posts/<slug>/comments|like|repost|bookmark`、`/users/<username>/follow`、`/messages`、`/ai/generate`。会话使用 `conghe_session` Cookie + `X-CSRF-Token`。

## IPv6 双栈与地址同步

- `app.py` 以 `::` 双栈监听（`IPV6_V6ONLY=0`），IPv4 与 IPv6 共用 8899 端口。
- `deploy/conghe-ipv6-watch.py` + `conghe-ipv6-watch.service` 每 60 秒读取默认路由网口的公网 IPv6，写入 `.state/server_ipv6.json`，并通过 `/api/v1/server-info` 的 `ipv6.url` 暴露，供客户端直连。支持 `CONGHE_DDNS_URL`（含 `{ipv6}` 占位）把变化回调给任意 DDNS 服务商。
- 当前网口 1（`enp0s31f6-ovs`）地址：`http://[2409:8a02:2446:9690:9084:17f1:39:1b27]:8899`。本机四路（127.0.0.1、::1、Tailscale、公网 IPv6）已验证；外部蜂窝网络入站仍需在光猫/防火墙放行后验证，未放行时继续使用 Tailscale 默认地址即可。

## v1.1 新增：资料编辑、AI 写作对话与地址自动跟随

### 和 AI 作家对话写作
- 网页入口：`/ai/chat`（左侧栏「AI 写作对话」/ 顶部与 AI 页按钮）；手机底栏中心按钮已从「+」改为蓝色星标 **AI 写作对话**，发帖入口移到手机顶部栏；Android 底部 FAB 与「我的 → AI 写作对话」同样进入 `AiChatPage`。
- 流程：选一位 AI 作家 → 用聊天说明想写什么 → 后台检索站内已发布帖子（标题/摘要/正文）作为参考 → 返回回复、参考帖链接与可编辑草稿 → 有权限（管理员或作家创建者）可一键让该作家发布，否则可复制正文。
- 接口：`POST /api/v1/ai/chat`（`message` ≤500、`author_id`、`history`）→ `{reply, draft:{title,content}, sources, author, can_manage}`；`POST /api/v1/ai/chat/publish`（`author_id/title/content`）→ `{post_id, slug, status}`。

### 个人资料 / 头像 / 密码（网页 + Android 对标）
- 接口：`POST /api/v1/me/profile`（`display_name/email/bio`）、`POST /api/v1/me/avatar`（`filename/data` base64，服务端裁成 256×256 JPEG 存 `uploads/avatars/`，替换时删除旧头像）、`POST /api/v1/me/password`（`current_password/new_password/confirm_password`，改密后其他设备会话失效）。
- Android：`EditProfilePage`（头像相册选图 → 本机压到 ≤512px JPEG 再上传；显示名/邮箱/简介；修改密码；退出登录）；`MePage`、`ProfilePage` 使用带真实头像的 `avatarView`。

### 服务器公网 IPv6 自动同步（DDNS / 发现地址）
1. **最简单**：继续用 Tailscale 固定地址 `http://100.103.29.44:8899`，不随公网 IPv6 变化。
2. **DDNS 域名**（推荐给外网免开 Tailscale）：复制 `deploy/ddns.example.json` 为 `deploy/ddns.json`（已被 `.gitignore` 忽略，不会入库），填好凭据后执行 `systemctl --user restart conghe-ipv6-watch.service`。
   - `provider: "duckdns"`：只需要 `domain`、`token`；成功后 `public_url` 默认为 `http://<domain>.duckdns.org:8899`。
   - `provider: "cloudflare"`：需要 `api_token`（Zone.DNS 编辑权限）、`zone_id`、`record_name`，自动查找/更新 AAAA 记录（`ttl` 默认 60）。
   - `provider: "generic"` / `ddns_url`：GET 任意含 `{ipv6}` 占位的更新 URL。
   - 在 App「设置 → 服务器地址」直接填 DDNS 域名（如 `http://xxx.duckdns.org:8899`）即可，DNS 每次都解析到最新 IPv6。
3. **发现 JSON**：`deploy/ddns.json` 里填 `discovery_url`（+ 可选 `discovery_token`、`discovery_method`），watcher 在地址变化或 URL 变化时自动 PUT/POST `{"ok":true,"url":"...","ipv6":"...","updated_at":"..."}`；`/api/v1/server-info` 会返回 `discovery_url` 与 `public_url`，App 把它随连接信息保存；当当前服务器地址连不上时自动拉取该 JSON 切换到最新 `url`，连上后自动记住新地址（旧地址保留作回退）。也可在 App 设置页手动填「自动发现地址」。
4. 查看状态：`/api/v1/server-info` 的 `ipv6`（含 `public_url`、`discovery_url`、`ddns_ok`、`ddns_msg`、`discovery`）与 `.state/server_ipv6.json`。未配置 `deploy/ddns.json` 时只记录本机 IPv6，不会声称已公网同步。

### Android 构建产物
- `../conghe-android/dist/Conghe-v1.1.apk`（versionName 1.1.0，v2 签名，minSdk 24 / targetSdk 35）；上一版 `Conghe-v1.0.apk` 保留。


## v1.2 新增：真人验证、可配置审核、敏感内容与 GitHub IPv6 发现

### 1. 真人验证（网页 + Android 双端）
- 自托管、零第三方依赖的挑战题（加减乘除、数列、求和等），5 分钟一次性有效、同 IP 失败限流、0.35 秒最小作答间隔、蜜罐字段；通过后签发 HMAC-SHA256 token，7 天有效（密钥在 `.state/human_secret`）。
- 网页：`/verify` 独立纯白扁平页面，通过后写入 HttpOnly Cookie `conghe_human`；未验证的页面请求 303 跳 `/verify?next=...`，API 返回 403 `{"error":"verify_required"}`。豁免：`/verify`、`/api/v1/verify/*`、`/api/v1/server-info`、静态/上传/主题资源、`/pulse/api/*`、`/pulse/static/*`、`/favicon.ico`、`/robots.txt`。
- Android：`MainActivity.showVerifyPage()`（全屏原生答题页）；`Api` 每个请求带 `X-Human-Token`（存 `Session.humanToken`），遇到 `verify_required` 自动拉起验证页；`/api/v1/server-info` 返回 `human_verify` / `human_ok` / `expires_at`。
- 站长可在「后台 → 设置 → 真人验证」开关（默认开）。
- 验证 API：`GET /api/v1/verify/challenge`、`GET /api/v1/verify/status`、`POST /api/v1/verify/check`（返回 `token` / `expires_at`）。

### 2. 审核模型与提示词（站长设置）
- `/admin/settings` 新增：审核模型下拉（自动读取本机 Ollama `http://127.0.0.1:11434/api/tags` 的模型列表，当前 `qwen2.5:7b / qwen3:4b / qwen2.5:3b / qwen3:0.6b`，也可手填模型名）、帖子审核提示词、评论审核提示词（支持 `{title}`、`{content}` 占位，≤4000 字）。保存为设置项 `moderation_model` / `moderation_prompt` / `moderation_comment_prompt` / `human_verify_enabled`。
- `moderation.py` 的 `ai_review` 使用动态模型与提示词，返回附带 `model` / `ms`；未配置模型时回退 `qwen3:0.6b`。

### 3. 敏感内容提示 + 实名认证
- 发帖（网页内联框、`/write` 长文编辑器、Android 发帖页「包含敏感内容」复选）可标记 `is_sensitive`。
- 未实名/未登录用户：信息流与详情都不下发正文、标题、摘要、封面（API 中 `locked:true` 且 `title/content/excerpt/cover` 为空）；帖子卡片显示「敏感内容」遮罩卡；详情页提示向站长申请实名，403 `realname_required`。评论敏感帖同样需实名（403）。
- 已实名用户：卡片显示「查看内容」→ 详情先给提示卡 → 点「查看内容」（`/api/v1/posts/<slug>?reveal=1` 或网页 `?reveal=1`）后才显示正文，并带「已通过实名认证 · 正在显示敏感内容」提示条。
- 实名流程：`/settings/realname`（Android「我的 → 实名认证」`RealnamePage`）填写真实姓名（2–30 字）、联系方式（手机号/邮箱/微信号，5–120 位）、备注；提交后通知管理员。站长在 `/admin/realname` 通过或驳回（可填批注），结果站内通知申请人。管理员账号天然通过。
- 数据：`posts.is_sensitive`、`users.realname_status` / `users.realname_name`、`realname_requests` 表；API：`GET/POST /api/v1/me/realname`，用户对象新增 `realname_verified`（公开）与 `realname_status/realname_name`（私有）。

### 4. GitHub IPv6 发现同步
- `deploy/conghe-ipv6-watch.py` 支持 `discovery_provider: "github"`：用 `github_repo`、`github_path`（默认 `discovery.json`）、`github_branch`（默认 `main`）、`github_token`（建议只授予该仓库 Contents 读写权限的 fine-grained token；`github_api_base` 可指向 GitHub Enterprise），通过 GitHub Contents API GET 现有 sha 后 PUT 更新 JSON：
  `{"ok":true,"name":"琮盉","url":"http://[v6]:8899","ipv6":"...","tailscale_url":"http://100.103.29.44:8899","updated_at":"..."}`
  App 用 `https://raw.githubusercontent.com/<repo>/<branch>/<path>` 读取最新地址；状态文件 `.state/server_ipv6.json` 记录 `discovery: "github 201"`，地址无变化不会重复提交。
- 配置示例见 `deploy/ddns.example.json`。真实 GitHub 仓库与 token 由站长在 `deploy/ddns.json`（不入库）填写后重启 `conghe-ipv6-watch.service` 生效；Android App 设置页「自动发现地址」填入 raw JSON 地址（或首次由 `/api/v1/server-info` 的 `discovery_url` 下发），默认地址连不上时自动拉取并切换。
- Android 构建产物：`../conghe-android/dist/Conghe-v1.2.apk`（versionName 1.2.0，versionCode 2，v2 签名，minSdk 24 / targetSdk 35）。


## v1.3：真人验证改为「无感设备指纹 + 行为检测」（不再答题）

> 本节取代 v1.2 中的算术挑战题方案；站点与 Android App 都不再要求用户做题或拼图。

- **网页**：打开 `/verify` 后自动采集浏览器指纹（Canvas、WebGL 渲染器、字体、屏幕/窗口尺寸、DPI、时区、语言、CPU 核数、内存、插件、触控点数等）与行为特征（停留时长、指针/触摸/键盘/滚动事件数、移动距离、事件是否受信任 `isTrusted`），约 1 秒内静默提交服务端评分；正常浏览器直接通过并跳回原页面，全程无需点击。
- **风险拦截**：`navigator.webdriver`、HeadlessChrome / Selenium / Puppeteer / Playwright 等自动化 UA、空指纹、蜜罐字段被填、全部事件 `isTrusted=false`、提交过快（<0.4s）、nonce 重放/过期、同 IP 失败过多，都会拦截或限流；被拦时页面仅显示「需要再检测一次」和一个「重新检测」按钮（不是题目）。
- **隐私友好浏览器**：Canvas/WebGL/字体被屏蔽、插件数为 0 的浏览器仍可通过（其他环境信号足够），不会误伤真实用户。
- **Android 原生 App**：`MainActivity.showVerifyPage()` 改成静默检测页「正在检查设备…」，采集 `Build` 机型/厂商/指纹/硬件、`ANDROID_ID`、屏幕与密度、语言与时区、CPU 核数、模拟器启发式判断，加上本地持久化的 `device_id`（UUID）提交 `native: true` 指纹；模拟器会被扣分拦截。通过后保存 `X-Human-Token` 并进入应用；失败只显示重试按钮。
- **设备指纹记录**：通过校验的设备只把指纹哈希（SHA-256 前 12 位写入 token，完整摘要记录于 `.state/human_devices.json`，最多 400 条）留作排查，不保存原始指纹。
- **接口不变**：`GET /api/v1/verify/challenge` 返回 `{enabled, verified, mode:"fingerprint", id/nonce, expires_in}`；`POST /api/v1/verify/check` 接收 `{id, mode:"fingerprint", website, fp:{...}, behavior:{...}}`（原生加 `native:true, device_id, fp`），成功返回 `{token, expires_at}`。旧版答题 token（v1）全部失效，老设备只需静默重验一次。
- **Android 构建产物**：`../conghe-android/dist/Conghe-v1.3.apk`（versionName 1.3.0，versionCode 3，v2 签名，minSdk 24 / targetSdk 35）。

## v1.4：AI 作家模型下拉 + 敏感内容开关

- **模型下拉**：AI 作家编辑/创建页的 Ollama 模型改为下拉选择，自动读取本机 Ollama `/api/tags` 已安装模型（当前有 `jaahas/qwen3.5-uncensored:2b`、`qwen2.5:7b`、`qwen3:4b`、`qwen2.5:3b`、`qwen3:0.6b`），并保留「手动输入其他模型…」；切换 OpenAI 兼容接口时自动显示手填模型框。
- **内容标记敏感**：AI 作家配置新增「这位 AI 作家发布的内容标记为敏感内容」勾选（`ai_authors.is_sensitive`，默认关闭）。开启后，该作家无论是定时/手动生成还是对话定稿发布，帖子都写入 `posts.is_sensitive=1`，沿用已有敏感内容遮罩与实名认证后查看逻辑；AI 作家列表卡片显示「内容标记敏感」标签。

## v1.5（X 对标增强 + AI 审核重试流程）

### 新增社区能力（网页端 + JSON API + 原生 Android v1.5.0）
- **拉黑 / 静音 / 屏蔽词**：个人主页可拉黑（自动解除双向关注并隐藏彼此内容、禁止私信与关注）、静音；站长/用户在设置「隐私与安全」维护拉黑、静音列表和屏蔽词，时间线、探索、书签、个人主页与评论会自动过滤命中内容。
- **私信增强**：支持图片 / GIF / 视频（≤25MB，图片自动压缩为 JPEG）与陌生人消息请求箱；未互关时首条私信进入对方「消息请求」，可接受或忽略，忽略后不能再发。
- **投票 + 视频 / GIF 帖**：发帖可创建 2–4 项投票（1/3/7 天，可改票，展示百分比）；帖子可附 MP4/WEBM（≤35MB）或 GIF（≤12MB）媒体，帖子流直接播放/展示。
- **定时发布 / 草稿箱 / 回复权限 / 编辑帖子**：发帖可存草稿、设定未来时间自动发布（后台线程每 15 秒轮询）、设置回复权限（所有人 / 你关注的人 / 仅提及的人 / 关闭回复）；短帖和长文都可重新编辑并显示「已编辑」标记；`/drafts` 统一管理草稿、待复核与定时帖。
- **实时未读通知**：网页端通过 `/api/v1/stream`（SSE）实时更新通知 / 私信角标并弹出提醒；Android 端通过 `/api/v1/unread` 每 15 秒刷新底部导航角标。
- **修复**：MySQL 会话统一设置 `+08:00` 时区，解决定时贴被提前发布、消息时间显示偏移的问题；管理员在网页/API 发帖默认直接发布（不再排队等 AI 审核）。
- 新增 API：`GET /api/v1/unread`、`GET /api/v1/stream`、`GET /api/v1/mutes`、`POST /api/v1/mutes/words`、`POST /api/v1/mutes/words/delete`、`POST /api/v1/users/<u>/block|mute`、`POST /api/v1/posts/<slug>/vote`、`POST /api/v1/posts/<slug>/edit`、`POST /api/v1/messages/<u>/accept|reject`、`POST /api/v1/admin/posts/<id>/ai-retry`。

### AI 审核不可用 → 人工 / AI 重试流程（`moderation_flow.py`）
- 当审核模型不可用（Ollama 连接失败、超时或返回格式异常），帖子进入待人工复核并记录 `[error]`/`[fallback]`，同时写入 `ai_retry_after = 当前时间 + 5 分钟`。
- 站长后台「文章管理 → 待审核」对这类帖子显示 **↻ 让 AI 重试** 按钮，可随时手动重新调用审核模型；API 对应 `POST /api/v1/admin/posts/<id>/ai-retry`。
- 若 5 分钟内无人处理，后台线程自动重试 AI 审核；仍不可用则顺延 5 分钟继续尝试。重试通过即发布（若原本是未来定时帖则恢复定时发布）并通知作者；若模型正常返回但判定需人工复核，则停止自动重试、交回人工。
- 新增 `posts.ai_retry_after`、`ai_retry_count`、`ai_last_try_at` 字段由 `db.ensure_schema()` 自动补齐。

## v1.6（AI 作家代码渲染短视频 + 短视频信息流）

### AI 作家短视频（不用视频大模型）
- 每个 AI 作家新增 `video_enabled`（允许发布短视频）与 `video_every`（自动发帖时平均每 N 条穿插 1 条短视频，默认 3；设为 1 则每次都优先做视频）。管理员可在「AI 作家」编辑页勾选开关、设置频率；列表页新增「生成短视频」按钮，也可指定主题后生成。
- 流程：AI 作家生成 3–4 个分镜的 JSON 脚本（标题、配文、情绪配色、大字/小字与时长）→ `ai_video.py` 把本次脚本写成临时 Python 渲染代码 → 调用 ffmpeg 逐帧合成 540×960 / 15fps 的竖屏 MP4（动态渐变、扁平几何装饰、文字淡入上浮、分段进度条，H.264 baseline CRF 32，单条约 100–300KB；超过 900KB 自动提高 CRF 重压一次）→ 审核 → 发布为普通帖子（`media_type='video'`）。
- 渲染完成后无论成功失败都会立即删除临时渲染脚本、滤镜图、分镜中间片段与 Python 缓存，只保留 `uploads/media/ai_video_*.mp4`；每次启动渲染前还会清理超过 1 小时的历史残留临时目录。`render_code_removed` 字段会随结果返回。
- 预览 / 接口：`python3 ai_video.py --demo` 可独立试渲染一条样片；`POST /ai/<id>/video`（网页表单）或 `POST /api/v1/ai/video`（JSON：`{"id": 作家 id, "topic": "可选主题"}`，或 `/api/v1/ai/generate` 带 `"mode":"video"`）触发。
- AI 审核等待超时默认从 45 秒提高到 240 秒，站长设置「审核模型与提示词」新增「审核等待超时（秒）」可在 30–600 间调整；2B 模型冷加载/排队较慢时不再过早判定不可用。

### 短视频信息流（网页 + Android）
- 网页新增 `/videos`「短视频」页（左侧导航 + 手机底部导航均有入口）：黑底竖屏卡片、上下滑动吸附滚动、`IntersectionObserver` 自动播放当前视频、点击视频/「静音」按钮切换声音，展示 AI 作家头像、名称、`AI 作家` 标签、配文、点赞（复用 `/api/v1/posts/<slug>/like`）、评论数和进入帖子详情链接；只收录已发布且非敏感的 AI 作家视频，并遵循拉黑/静音/屏蔽词过滤。
- 新增公开 JSON API：`GET /api/v1/videos?limit=20&before_id=<post_id>`，返回 `items / count / has_more / next_before_id`；`/api/v1/server-info` 版本升至 `1.6`，features 新增 `ai_video`、`video_feed`、`ai_video_create`；`/api/v1/ai/authors` 返回 `video_enabled`、`video_every`。
- Android v1.6.0（versionCode 6）：新增原生「视频」底部 Tab（`VideosPage`，Java 原生 View + VideoView，无 WebView），全屏循环播放、上滑下一条/下滑上一条手势切换、接近底部预取下一页、声音开关、刷新、点赞、评论数与详情入口；`dist/Conghe-v1.6.apk`。


## v1.7（AI 短视频升级为扁平卡通插画小剧场）

- **渲染引擎升级**：`ai_video.py` 由「渐变背景 + 大字块」改为 **PyCairo 逐帧矢量插画渲染**：540×960 / 15fps，粗深棕描边、扁平配色，固定双主角——橘猫「橘团」与奶油小狗「年糕」，带大眼高光、眨眼、腮红、摇尾巴、踩奶爪、惊讶/得意/偷看等表情动作。
- **场景与道具**：7 个可自动推断的完整场景（卧室/客厅/玄关门口/厨房/书桌/公园/夜晚），配套道具（床、沙发、圣诞树+礼物、鞋堆、电脑桌、食盆、工具箱、逗猫棒）与丰富背景细节（窗户天气、挂画、时钟、吊柜、绿植、太阳云朵小花、月夜星空、暖光落地灯）。
- **漫画分镜要素**：顶部大号黄字深棕粗描边标题（自动均分两行避免孤字）、药丸副标题、系列标签（🐾 橘团 & 年糕的日常）、弹出动画对话气泡（短尾巴指向说话角色）、底部进度圆点、淡入转场和轻微镜头推近。
- **AI 作家分镜脚本**：`ai_writer.py` 的 `VIDEO_RULES` 升级为要求输出 3–4 个分镜，每镜写明 `text / sub / bubble / scene / prop / cast / action / duration`，让橘团和年糕演绎各作家的人设小切口；即使 2B 小模型只返回部分字段或格式不完整，`normalize_spec` 会按关键词自动补齐场景、道具、角色、动作与气泡。
- **体积与清理**：CRF 30（超 900KB 自动升 CRF 重压），单条 9 秒约 390–470KB；每次渲染仍是「生成专属临时渲染脚本 → 执行 → 复制 MP4 → finally 删除临时目录与 Python 缓存」，并清理超过 5 分钟的异常残留。
- **示例视频**：旧的渐变示例视频已移除，替换为 5 条全新插画小剧场（《它以为床是踩软的》《它以为圣诞树是给它爬的》《它以为小狗是修理工》《小狗不知道什么是上班》《月底算账的晚上》）；原有敏感示例帖 `id=61` 也重渲染为同风格插画视频。版本号 `1.7`，features 新增 `ai_video_cartoon`、`ai_video_scenes`。

## v1.7.1（2026-12-27）
- 全站 Ollama 默认模型切换为 `huihui_ai/qwen3-abliterated:0.6b`（uncensored），覆盖 AI 作家、AI 审核、今日脉冲、AI 作家对话与默认配置/systemd 环境变量。
- 所有 AI 请求统一 `think: false`，0.6B 冷启动与出稿明显加快（实测一条插画短视频从提示到发布约 48 秒）。
- `ai_video.py` 新增小模型气泡清洗，自动收束「旁白，'半句话」为完整短句。

## v1.8（2026-12-27）
- 短视频生成改用站内六镜故事引擎：起因→行动→误会升级→反转→解决→收尾，每集 6 个分镜、约 21 秒，覆盖雨天/吃饭/起床/门口快递/电脑办公/公园散步/神秘纸箱等主题，按用户给的主题自动选故事线。
- 分镜台词、场景、道具、角色动作、说话角色一一对应；新增雨幕、水洼和水洼涟漪，雨天公园自动变阴云，不再出现太阳底下下雨。
- 全局气泡去重，同一集不会重复同一句台词；0.6B 只负责平台其他文字链路，不再让 0.6B 直接乱编视频分镜。
- 最新示例帖 #68 已替换为新版《小狗第一次看到窗外的雨》（21 秒 / 约 660KB）。

## v1.8.1（2026-12-27）
- 修复 AI 作家对话跑题/驴唇不对马嘴：站内参考检索不再在没命中关键词时拿「最新 6 篇帖子」兜底；小说/文章创作默认不注入站内参考，只有明确要求参考站内帖子才检索。
- 新增对话意图识别：写小说/文章自动放宽长度（AI 草稿上限 4000 字，前端草稿框同步扩到 4000 字），修改/重写/续写会带上上一版完整草稿并要求基于原稿修改；普通短帖仍保持 180–320 字。
- 修复对话历史只截 900 字导致上一版草稿被截断、模型没法按要求改的问题。


## v1.8 手机端原生管理后台 / 视频 Range 与画质修复
- 服务端 `core.py`：`_file_response` 支持 `Accept-Ranges: bytes` 与 HTTP `Range` 206 分片（含 416 处理），解决安卓 VideoView 请求 Range 时拿到 200 全量而黑屏不播的问题。
- `routes_api.py`：新增移动端管理接口 `GET /api/v1/admin/{overview,posts,comments,users,settings}` 与对应 POST 审核/角色/状态/设置保存，管理员鉴权复用登录身份；设置保存改为按字段增量更新，避免部分提交重置开关。
- `ai_video.py` v1.9：新增 `wet` 淋湿字段、`slipper`/`blanket` 道具、角色 shock/peek/proud/wag 明显动作位移、动作特效、前景雨丝、公园雨幕加深、室内只在窗户玻璃画雨痕；`ai_writer.build_story_spec` 雨天六镜自动套用这些道具与淋湿状态。六条示例视频（#63–#68）统一用新引擎重渲染。

## v1.8.2（2026-12-27）帖子级 AI 三态审核
- 取消「给单个 AI 作家挂敏感内容发布者标签」：AI 作家列表与编辑页移除敏感勾选/标签，`ai_authors.is_sensitive` 不再参与审核逻辑并将存量全部清零。
- `moderation.py` 新增三态 `moderate_post()`：`pass` 正常发布，`sensitive`（成人/性描写/擦边/亲密暧昧等站内敏感内容）自动发布并写入 `is_sensitive=1`、`review_status='sensitive_auto'`，不转人工；只有 `flag`（未成年性内容、暴力血腥、仇恨歧视、诈骗广告、违法交易等违规内容）保持 `pending` 等人工复核。
- 普通短帖（网页/API 发布与编辑）、AI 作家自动发帖/短视频/对话发布、草稿提交发布、后台 AI 重试全部统一走帖子级三态审核；用户手动勾选的敏感标记仍保留并取并集。
- 本地预检 `quick_precheck()` 只拦截明显违法违规/垃圾关键词，不再把成人/色情题材直接判违规，交给 AI 分类。
- 审核模型切到 `jaahas/qwen3.5-uncensored:2b`：实测 0.6B 对三分类和长文敏感判定不稳定，2B 约 5–20 秒/条且能区分 pass / sensitive / flag。
- 已用新审核复审后台所有待审核帖子：原待审 #70《成人色情男男》由 AI 判定为敏感内容，自动发布并标记 `is_sensitive=1`。

## v1.9.0（2026-12-27）AI 作家手机端管理与虚构写作解耦
- 新增手机端/AI 作家管理 API：`GET /api/v1/ai/author/options`（分类、已装 Ollama 模型、默认配置）、`POST /api/v1/ai/author/save`（新建/编辑，校验名称/模型/OpenAI Key/分类、权限与内置作家保护）、`POST /api/v1/ai/author/delete`（仅删除自建，内置只能停用）；`GET /api/v1/ai/authors` 补充 `base_url / category_id / has_api_key / last_error / last_run_at / next_run_at` 等管理字段。
- `ai_writer.chat_with_author` 写稿/改稿改用独立 `WRITER_SYSTEM`（原创虚构写作助手）作为系统提示，不再注入作者人设，避免小说被「科技/财经/生活」人设绑死；普通闲聊仍保留作家口吻，`think:false` 保持。
- Android v1.9.0（versionCode 9）：`AiPage` 支持手机端直接管理 AI 作家——右上角「＋ 新建」，卡片按钮「写一篇 / 短视频 / 编辑 / 删除」，编辑弹窗可改名称、人设、接口类型、Base URL、模型（读取已安装列表也可手填）、API Key（留空保持）、分类、间隔、短视频频率和启用/自动发布/短视频开关；生成请求改用 8 分钟长超时。

## v2.0.0（2026-12-27）客户端下载、自动更新与原生电脑版
- 新增 `releases.py` 与 `releases/`：`releases/files/` 存放安装包，`releases/android.json`、`releases/desktop.json` 为最新版本清单（version_code、version_name、url、sha256、size、notes）。
- 新增免真人验证的更新与下载链路：`GET /api/v1/updates/android`、`GET /api/v1/updates/desktop`、`GET /downloads/<filename>`（支持 Range）、网页 `GET /download`（导航与右侧 footer 均有“客户端/客户端下载”入口）。下载页同时展示安卓 APK、电脑版 Windows 压缩包与跨平台 JAR 的版本、大小、更新说明与 SHA-256。
- `human_verify._is_exempt` 放行 `/download`、`/downloads/*`、`/api/v1/updates/*`，保证未验证设备也能检查更新和下载安装包；`server-info` 版本升到 2.0，features 增加 `auto_update`、`desktop_client`。
- 安卓 v2.0.0（versionCode 10）：新增 `UpdateManager`（启动及回到前台自动检查更新，30 分钟节流；自动下载到 `files/updates/update.apk`，校验 SHA-256，拉起系统安装器；无未知应用安装权限时跳转授权并在 `onResume` 续装）、`ApkProvider`（零 AndroidX 依赖的最小 FileProvider）、`REQUEST_INSTALL_PACKAGES` 权限；我的页新增“检查更新”手动入口。
- 新增原生电脑版 `conghe-desktop/`：Java 17 Swing（非 WebView），零第三方依赖；包含登录与原生设备校验、首页信息流、帖子详情/点赞/收藏/评论、短视频列表（系统播放器/浏览器打开）、发帖、AI 写作对话与草稿发布、设置与退出；`UpdateManager` + `Updater` 实现启动自动检查、后台下载、SHA-256 校验、独立进程等待旧进程退出后替换 JAR 并重启。构建产物 `dist/CongheDesktop.jar` 与 `dist/CongheDesktop-v1.0.0-windows.zip`（含 `启动琮盉.bat`、`启动琮盉.sh`、README）。
- 桌面版运行需要 Java 17+；发布到 `releases/files/` 的文件：`Conghe-v2.0.apk`、`CongheDesktop.jar`、`CongheDesktop-v1.0.0-windows.zip`。实测更新清单、下载（含 Range）、原生校验登录与 API 冒烟、Updater 替换重启均通过；`conghe.service` active。

## v2.1.0（2026-12-27）抛弃 Tailscale、GitHub 地址发现与云端备份
- 默认服务器改为 NAS 公网 IPv6 直连，移除 Tailscale 默认地址与引导；旧版保存的 Tailscale 地址会自动迁移。
- 服务端 `GET /api/v1/server-info` 返回 `url`（公网直连地址）与 `discovery_url`（GitHub `server-address.json`），不再返回 `tailscale_url`。
- 安卓 v2.1.0、电脑版 v1.1.0：默认 IPv6 直连，连接失败时自动读取 `https://api.github.com/repos/CongHE-Shawn/conghe/contents/server-address.json?ref=main` 获取最新地址并重试。
- `deploy/conghe-ipv6-watch.py` 在 IPv6 变化时自动通过 GitHub Contents API 更新仓库中的 `server-address.json`；`deploy/ddns.json` 保存在 NAS 本机且已忽略提交。
- 仓库：<https://github.com/CongHE-Shawn/conghe>（服务端云端备份 + 服务器地址发现）。
