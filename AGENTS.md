# 抖音工作台

本机创作者看板。用 Python 标准库、SQLite 和原生网页资源，通过抖音官方 CLI、OpenCLI 和微信官方 API 接入平台。

- 本地演示用 `python3 -I server.py --demo`。用 `python3 -I tests/architecture_test.py` 检查模块边界。核对业务行为用 `python3 -I tests/offline_test.py .`、`python3 -I tests/demo_test.py .` 和 `python3 -I tests/xhs_research_test.py`。报告页面的异步读取用 `node --test tests/report_views_test.mjs`。
- 修改收藏、缓存、评论、报告或平台接入时，按[架构地图](docs/architecture.md)中的模块分工和接口处理。
- 数据兼容沿用旧库加表或加列。保留本机访问、令牌、用户确认和回执不明时的处理。离线验证使用临时数据库与模拟平台。
- 跨模块架构变更更新 [架构地图](docs/architecture.md) 和 [治理进度](docs/architecture-governance.md)。
