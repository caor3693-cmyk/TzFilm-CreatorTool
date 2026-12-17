# 抖音工作台

本机创作者看板。用 Python 标准库、SQLite 和原生网页资源，通过抖音官方 CLI、OpenCLI 和微信官方 API 接入平台。

- 本地演示用 `python3 -I server.py --demo`。按改动范围运行[离线验证](docs/architecture.md#验证入口)，完整命令与 [CI 工作流](.github/workflows/offline.yml) 对照。
- 修改收藏、缓存、评论、报告或平台接入时，按[架构地图](docs/architecture.md)中的模块分工和接口处理。
- 数据兼容沿用旧库加表或加列。保留本机访问、令牌、用户确认和回执不明时的处理。离线验证使用临时数据库与模拟平台。
- 跨模块架构变更更新 [架构地图](docs/architecture.md) 和 [治理进度](docs/architecture-governance.md)。
