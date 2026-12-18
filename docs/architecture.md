# 抖音工作台架构

抖音工作台是本机运行的创作者看板。HTTP 服务监听 `127.0.0.1`，在网页里汇总抖音、小红书和微信公众号数据。运行时用 Python 标准库、SQLite、原生 JavaScript 与 CSS。OpenCLI 浏览器适配器需要对应的浏览器会话，DeepSeek 是可选的分析服务。

小红书研究数据由 `xhs_research.py` 读取并归一化。搜索、评论和正文接入已有的估算、任务队列、报告及导出流程。公开笔记的存储编号使用 `xhs-` 前缀，搜索缓存和研究报告区分平台。账号目录、粉丝采样和评论跟进由 `platform_accounts.py` 管理。两平台在 `world.js` 中复用同一实时看板及大屏。

## 功能地图

抖音 `static/creation.js` 切页，进入时 `POST /api/creation` 的 `check` 可写入每日备选。POST 还管补参考、采用复盘和带版本校验的修改。[写稿只读 GET](../README.md#试用创作卡片)。`creation_board.py` 经 `Store` 按账号存选题、依据、验证目标和手选发布关联，收藏归 `IdeaLibrary`。`work_review.install` 注册[单条复盘](work-review.md)和目录回调，前端经 `onAdopt` 回卡。

| 区域 | 页面 | 现有能力 |
| --- | --- | --- |
| 每天 | 看板 | 账号数据总览、粉丝走势、提问、新评论、关心点、作品增长和四类报告简报。支持桌面、大屏轮换、平台切换 |
| 每天 | 评论 | 抖音评论筛选、待跟进、常用回复、逐条确认发送。小红书按笔记同步评论、查看楼中楼、试填取消和逐条确认回复 |
| 找选题 | 赛道雷达 | 关键词搜索、人工勾选候选作品、主题分布、差异化选题、人群提问和来源作品 |
| 找选题 | 对标分析 | 对照 1–5 条作品的文字稿、评论和结构，生成单条拆解与横向比较 |
| 找选题 | 大盘风向 | 按关键词篮子抽样观察大类关注度，和上一份报告比较 |
| 找选题 | 选题库 | 抖音有卡片、找参考、已发布复盘。小红书沿用研究页。均可搜索、收藏、备注、看文字稿、分析单条评论、导出 Markdown |
| 看自己 | 我的观众 | 观众画像、常问问题和回复草稿、商单与自选对比、下期选题。小红书可选择本机统计或附加 AI 归纳 |
| 看自己 | 账号数据 | 抖音粉丝走势和采集状态、小红书笔记汇总、公众号草稿及授权范围内的指标 |
| 看自己 | AI 分身 | 查看抖音 AI 分身状态和音色，按需试听 |
| 接入 | 平台接入 | 选择 OpenCLI 浏览器、读取抖音作品和小红书笔记、连接公众号 API 并读取草稿，预检和提交各平台支持的投稿 |
| 全局 | 设置、首次配置、演示 | 拟定定位、配置 DeepSeek、设置关键词、快捷键和录屏打码。演示以独立数据库和虚构数据走正常报告流程 |

## 运行调用图与依赖方向

```mermaid
flowchart TD
  App["app.js · 页面导航和本机 API"] --> PlatformUI["platforms.js · 平台交互"]
  Reports["analysis.js · 分析和报告"] --> PlatformUI
  Motion["motion.js → world.js · 大屏和动效"] --> App
  App --> HTTP["dashboard_http.py · 本机 HTTP"]
  HTTP -->|"调用注册的路由"| Server["server.py · 工作流和运行入口"]
  Server --> Demo["demo_samples.py · 虚构内容生成"]
  Server --> Accounts["platform_accounts.py · 账号和快照"]
  Server --> Snapshots["comment_snapshots.py · 作品评论快照"]
  Snapshots --> Store
  Snapshots --> Result["douyin_result.py · 官方 CLI 响应"]
  Server --> Result
  Server --> Discussion["video_discussion.py · 作品评论选样与统计"]
  Discussion --> Comment
  Server --> Audience["audience_metrics.py · 粉丝与小红书观众统计"]
  Audience --> Comment
  Server --> Comment["comment_analysis.py · 评论统计"]
  Server --> Store["storage.py · SQLite"]
  Server --> Library["idea_library.py · 选题收藏与搜索历史"]
  Library --> Store
  Library --> Refs["work_references.py · 作品标识与链接"]
  XHS --> Refs
  Cache --> Refs
  Server --> Cache["research_cache.py · 研究样本缓存"]
  Cache --> Store
  Server --> History["report_history.py · 历史、简报、导出"]
  History --> Store
  Server --> Jobs["analysis_jobs.py · 队列和报告事务"]
  Jobs -->|"使用注入的存储接口"| Store
  Accounts --> Store
  Accounts --> Bridge["platform_bridge.py · OpenCLI 进程和投稿"]
  Server --> XHS["xhs_research.py · 公开笔记搜索、正文与评论"]
  XHS --> Bridge
  Server --> Bridge
  Accounts --> Weixin["weixin_drafts.py · 微信官方接口"]
  Weixin --> Bridge
  Bridge --> Browser["opencli_*.mjs · 分平台浏览器适配器"]
  Server --> Official["douyin-open-cli · 抖音官方命令"]
  Server --> Client["deepseek_client.py · 可选归纳、用量和凭据"]
  Client --> AI["DeepSeek"]
  Client --> Values["input_values.py · 输入转换"]
  Server --> Values
```

左侧导航按钮定义页面顺序和标题。数字键、快速跳转、页面标题和分析页面的名称均从该导航读取，CI 核对报告对外名称和页面入口。

前端的平台模块由 `app.js` 注入请求、页面切换等能力，启动顺序写在 `static/index.html`。浏览器内部的其他旧页面仍共用 `app.js` 的部分全局工具。后端入口通过 `server.py` 引入相邻模块并保留 `python3 -I server.py` 启动方式。代码依赖从入口流向 HTTP、业务和基础模块。图中的 HTTP 回调、分析任务回调和存储实例均在入口注入。核心模块的 Python 导入关系由架构测试检查。

## 模块与状态所有权

| 模块 | 权威数据或职责 | 使用方 |
| --- | --- | --- |
| `storage.py` | `dashboard.db` 的表定义、加列迁移、首次常用回复、连接、事务和序列化访问 | 服务、账号快照、采集和分析 |
| `platform_accounts.py` | 当前 OpenCLI 浏览器、按浏览器分隔的目录和小红书评论、公众号 AppID 快照、小红书同步进度及回复去重 | 平台路由、抖音采集、我的观众 |
| `platform_bridge.py` | OpenCLI 启动参数、后台专窗、返回格式、投稿校验与回执 | 平台账号模块、媒体上传、抖音浏览器采集 |
| `xhs_research.py` | 小红书公开笔记标识、搜索筛选、正文与可见评论的字段转换 | 搜索、选题、报告 |
| `weixin_drafts.py` | 公众号 API 调用、草稿和指标投影、凭据读取及 Windows 加密保存 | 平台账号模块 |
| `video_discussion.py` | 公开作品评论的过滤、排序、通用及自定义主题、用量统计和公开结果 | 评论详情、AI 输入、雷达、对标、演示 |
| `comment_snapshots.py` | 抖音评论翻页、去重及进度，作品评论快照和关联 AI 总结的原子裁剪 | 单条分析、对标报告、演示数据 |
| `audience_metrics.py` | 从已读出的样本计算粉丝日增、小红书观众和评论分类字段 | 看板、评论、账号数据、我的观众 |
| `comment_analysis.py` | 主题关键词编译、评论标签、常客识别、热词和公开字段裁剪 | 评论区、关心点、平台观众分析、视频快照 |
| `server.py` | 启动装配、本机路由表、轮询、抖音官方 CLI、搜索和评论区采集、四类分析工作流、演示启动与模拟时钟 | 启动脚本及本机 HTTP 服务 |
| `demo_samples.py` | 虚构作品、搜索结果、评论、粉丝序列、示例报告内容 | 演示初始化、模拟器与演示报告；生成器不接入存储和平台 |
| `dashboard_http.py` | 回环 HTTP、静态资源、令牌和请求来源校验、JSON 与上传流分发 | 启动入口 |
| `idea_library.py` | 跨平台收藏、备注、500 条容量、搜索历史、文字稿联表与导出 | 首页、搜索、选题列表与导出、评论区元数据、演示 |
| `work_references.py` | 作品编号与链接规整 | 平台研究、缓存、收藏、服务入口 |
| `research_cache.py` | 作品资料、关键词结果、全文与搜索片段、评论页和作品提炼的缓存编码、有效期与写入 | 估算、搜索、分析执行、演示预热 |
| `report_history.py` | 报告的历史顺序、账号筛选、公开标题、简报与 Markdown 导出 | 报告路由、首页和研究工作流 |
| `analysis_jobs.py` | 分析入队、取消、并发上限、历史恢复和报告事务 | 四类分析入口、后台定期大盘分析 |
| `deepseek_client.py` | DeepSeek 凭据、请求、模型、用量、错误和费用估算 | 设置、视频评论 AI 归纳、四类分析 |
| `input_values.py` | 文本裁剪、整数转换、汉字计数单位格式化 | 研究工作流、看板指标、平台投影与演示 |
| `douyin_result.py` | 抖音官方 CLI 响应的业务状态、正文和错误文字 | 抖音采集、作品评论翻页 |
| `static/platforms.js` | 当前页平台、浏览器选择控件、读请求状态、平台投稿表单和小红书回复交互 | 页面导航、分析页 |
| `static/app.js` | 令牌、总览、导航、抖音评论、选题搜索与收藏 | 分析页、平台模块、动效 |
| `static/analysis.js` | 分析表单、任务展示、报告和设置 | 分析页、今日要点 |
| `static/index.html`、`static/style.css` | 页面区块、颜色与间距、组件样式及响应式布局 | 所有页面 |
| `static/motion.js`、`static/world.js`、`static/mask.js` | 动效、看板镜头、录屏打码 | 看板、报告、录屏 |

### 从变更找到入口

| 要改的行为 | 从哪里进入 | 跨模块契约 |
| --- | --- | --- |
| 增加报告字段或调整历史显示 | 队列的 `insert_report`、`checkpoint`、`_complete`，历史的 `list`、`brief`、`detail`、`export` | 报告编号连接读写两侧。指定类别的列表按平台及浏览器筛选，老调用者未指定类别时仍取全局历史。单份详情与导出仍按编号读取 |
| 调整一次研究的样本与费用 | 服务入口的 `an_params`、`an_estimate`、`run_analysis_report`，以及 `ResearchCache` 的领域方法 | 小红书每次请求选定一次浏览器；估算与执行共享缓存键、过期和搜索终页规则。雷达待补状态及模型用量由队列持久化 |
| 调整一件作品的评论统计 | `collect_douyin_comments`、`CommentSnapshots` 与 `video_discussion.analyze` | 采集写入快照，统计读取该快照。用户页和后台分析共享同一作品的在途采集，AI 总结与快照共同保留和裁剪 |
| 调整选题收藏、搜索记录或全文 | `IdeaLibrary.add`、`view`、`export`、`record_search` 与 `ResearchCache.save_transcript` | 收藏写入时检查容量。列表和导出共用平台筛选；收藏读取可联结文字稿，文字稿写入归缓存模块 |
| 修改平台按钮、页签与样式 | `static/index.html` 的侧边导航、`style.css`、`platforms.js` | HTML 给出页名和顺序，平台模块提供浏览器与当前页面平台。分析页只渲染当前选择对应的异步结果 |
| 修改启动、后台采集或交付检查 | 根目录的两个启动脚本、`server.main`、`static/collector.html`、`.github/workflows/offline.yml` | 启动脚本拉起本机 HTTP 服务，后台采集页由 OpenCLI 专窗打开；CI 使用 Python 3.12 和 Node 24，在 Windows、Ubuntu 运行下方[离线检查](#验证入口) |

### 数据、配置与边界

- `data/dashboard.db` 持久化评论、作品、监测历史、快照、选题库、报告和调用统计。SQLite 的 WAL 写入日志用于在后台采集时继续读数据。旧库采用加表和加列，浏览器目录、公众号指标和分析各自保留既有读取方式。
- `data/secrets.json` 或 `DEEPSEEK_API_KEY` 提供 AI 密钥。公众号凭据由 `WECHAT_APP_ID`、`WECHAT_APP_SECRET` 或本机加密文件提供。浏览器登录由 OpenCLI 扩展所在的会话维护，抖音官方 CLI 保管自己的登录。
- `DY_DASH_PORT` 配置本机监听端口，`TZFILM_OPENCLI` 显式选定 OpenCLI。抖音官方 CLI 从常用安装目录和 PATH 查找。
- 路由执行本机 Host、写入来源及页面令牌检查。回复和投稿保留用户确认，回执不明时先核对平台。采集、查询、同步和发布分别按照对应平台的能力处理。
- 服务进程持有轮询节奏和在途采集，浏览器各页持有当前选择与正在等待的请求。SQLite 保存可重启恢复的任务、快照、报告和用量。进程重开数据库时清除按旧库快照编号缓存的摘要。
- 后台采集负责自动刷新、作品采样和调用记录。分析队列负责任务进度、取消和历史恢复。任务结果和报告一次提交。赛道雷达另在最终 AI 调用前写入样本报告和本次汇总输入。发生截断、汇总错误或进程中断时，报告保留待补状态。补汇总沿用同一报告编号、采样时刻与输入，只增加本次用量。成功后清除保存的提示词。浏览器可见时，大屏和平台页按各自的周期请求本机服务。
- 点击平台读取失败时，保留最后一次完整的目录。抖音目录要与既有账号作品重合才能替换；目录、作品顺序与已选浏览器一起提交。公众号只同步草稿时沿用上次账号指标。
- 抖音待回复提醒和研究样本使用不同提问规则。前者偏重少漏回，后者偏重筛出明确问题。小红书评论缺精确到分钟的时刻，按平台能力跳过分钟级批量判断。

### 账号、评论和投稿的一致性

- `PlatformAccounts` 分别存储抖音和小红书选择的浏览器，旧库原有的共享选择只用于回退。抖音通过作品重合和账号标识核验目录，资料与粉丝写入前再核对标识。小红书同一浏览器的目录身份变化会暂停覆盖，估算、确认和任务保存沿用同一浏览器。旧历史的归属保持原样。
- `works.created` 保留原记录，新增 `published_at` 和 `publication_state` 记录目录里的发布时间与状态。旧库在第一次同步前可从已有目录取值。评论自动刷新跳过定时和未公开作品，首次成功读到空列表也算一次采样。
- `audience_metrics.comment_growth` 用同一来源的两个时间点比较。抖音取公开评论样本，小红书取笔记目录计数。最近一个样本须在一天内，两点相隔最多一天。看板标出实际跨度。小红书目录报零且仍有历史评论时，待详情确认后再清空。跨笔记按时间和首次发现时间排序后再截取大屏列表。
- `api_state` 一次读取各作品的近期历史和最近 60 个有效点。`analyze` 只复用一份分类结果。数据库重新打开、本连接写入、其他连接提交都会使缓存失效。事务中或读取期间版本变化的结果不会写入缓存。
- `platform_bridge.receive_submission` 流式计算浏览器、平台、操作、有效表单字段与素材内容的摘要。送交平台前在 `data/pending-submissions/` 写入随机提交编号，文件名用摘要，标记内不保存素材或原文。没有明确回执时保留标记，重复上传返回待核对状态。用户核对后通过 `retry_of` 确认重试，旧编号立即失效。明确成功或明确未提交后移除标记。
- 赛道雷达写入评论读取覆盖情况。没有评论依据时省略观众归纳，作者信息可复用已有作品提炼。新报告使用精简汇总格式，已有待补报告继续使用原始输入，不自动追加 AI 请求。

### OpenCLI 适配器

- `opencli_background.mjs` 准备专用采集窗口，`opencli_viewport.mjs` 提供共享视口处理。
- `opencli_creator_archive.mjs` 读取抖音作品与小红书笔记目录。抖音补充指标和浏览器回复在 `opencli_douyin_metrics.mjs`，搜索在 `opencli_douyin_search.mjs`，上传在 `opencli_douyin_upload.mjs`。
- `opencli_xhs_comments.mjs` 负责小红书评论、收件人定位、试填和回复回执。
- 发布支持抖音视频草稿和定时提交、公众号图文草稿、小红书图文草稿和投稿。公众号草稿读取走微信官方 API。

## 验证入口

```sh
node --test tests/report_views_test.mjs tests/refresh_views_test.mjs
python3 -X utf8 -I tests/repair_test.py
python3 -X utf8 -I tests/architecture_test.py
python3 -X utf8 -I tests/creation_board_test.py
python3 -X utf8 -I tests/work_review_test.py
python3 -X utf8 -I tests/xhs_research_test.py
python3 -X utf8 -I tests/offline_test.py .
python3 -X utf8 -I tests/demo_test.py .
```

架构测试递归扫描项目 Python 源码的显式导入，检查循环、依赖方向、平台状态键、SQLite 访问和业务表 SQL 的归属。测试还检查平台 API 的前端调用位置，以及页面脚本和 OpenCLI 适配器的 JavaScript 语法。离线测试使用模拟平台和临时数据库，覆盖旧库、编排、API、前端静态资源和回复保护。演示测试另启本机服务，核对请求隔离、模拟数据和启动行为。治理记录及未决项见 [架构治理进度](architecture-governance.md)。
