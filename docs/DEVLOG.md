# 开发日志

## 2026-12-18

### 目标
- 按用户确认的方案启动 `report-console` 项目：独立仓库、D 盘、Git + GitHub 公开仓库、语义化版本、中文文档。
- 交付 v0.1.0 核心控制台，覆盖日程、日报内容、收件人、自选/日历/数据源的配置入口、日志、手动运行、测试邮件。

### 完成
- 在 `D:\report-console` 建立仓库骨架并复制手机端已有脚本（`scripts/market-digest`、`scripts/market-signal`、`phone`）。
- 新增 `config/schedule.json`、`config/report.json`、示例配置 `config/brief.example.json`、`config/console.example.json`、SMTP/LLM 示例。
- 重写 `phone/dsh_scheduler.py`：调度时间、开关和日报参数改为从 `schedule.json` / `report.json` 读取；保留状态文件、重试、补发和文件锁逻辑；新增 `--check` 用于检查即将到期的任务。
- `phone/dsh-tick.sh` 增加控制台服务看门狗：服务不在时在 Ubuntu proot 内启动 `console/server.py`。
- 实现 `app/server.py`（Python 标准库 HTTP 服务）：
  - PIN 登录、HttpOnly 会话 Cookie、密钥掩码
  - `GET /api/status` 聚合版本、电量、网络摘要、调度器状态
  - 配置读写接口与校验、自动备份（`logs/config-backups/`）
  - 日志尾部查看、手动运行（占用调度锁）、测试邮件
- 实现 `app/static`：手机优先的页面，包含总览、日程、日报内容、收件人、自选与提醒、数据源、AI 与安全、日志；含 PWA manifest 和图标。
- 对日报/简报脚本做配套修改：新闻源支持 `enabled: false`；邮件发件显示名与 Cc/Bcc；每日简报按 `modules` 开关显示模块。
- 本地冒烟测试：
  - 登录/登出、401 保护、配置读写与回滚、JSON 校验均通过；
  - 修复了 `logout` 不读取请求体导致同一连接后续请求 501 的问题；
  - 修复了 Windows 下 `fcntl` 不可用导致服务无法启动的问题（仅本地开发环境需要兼容）。

### 遇到的问题与决策
- 本地 Windows 测试环境缺少 `fcntl`：在 `server.py` 中做可选导入；Linux/手机环境仍使用文件锁。
- `VERSION` 文件由 Windows PowerShell 写入带 BOM，导致服务启动打印异常：读取版本时使用 `utf-8-sig`。
- 为保证公开仓库不泄露私人信息，将实际 `brief.json`、`console.json`、`mail.json`、`llm.json` 排除在 Git 之外；仓库只保留示例。

### 部署与发布记录（2026-12-18 23:57 / 2026-12-19 00:07）
- 把 `console/`、更新后的脚本、`config/schedule.json`、`config/report.json` 部署到手机 `/root/dsh-report`；手机独立 `config/console.json` 设置了随机 PIN（不在仓库中）。
- 用 `adb forward tcp:8787 tcp:8787` 验证：`/api/ping`、登录、`/api/status`、`/api/brief`、`/api/schedule`、日志、静态首页均正常。
- 通过控制台 API 给手机 `brief.json` 补上 `modules` 字段，并保存日程；`/api/run` 手动运行网络探针成功（rc=0）；`/api/test-mail` 发送测试邮件成功。
- tick 中用 Termux:API 的 `termux-battery-status` 生成 `~/battery.json`，控制台总览已能显示 100% / 29.4°C / CHARGING。
- 修复 `/api/run` 把脚本路径传成 list 的 bug；修复 logout 不读取请求体的 keep-alive 501；修复本地 Windows 兼容。
- 已同步 `phone/dsh-tick.sh` 看门狗：控制台服务不在时自动在 Ubuntu proot 内启动 `console/server.py`。
- 通过 GitHub CLI 设备授权登录 `lin2909` 后，创建公开仓库 <https://github.com/lin2909/report-console>，推送 `main` 与 `v0.1.0` 标签，并创建 GitHub Release v0.1.0。
- v0.2 计划：自选/日历/数据源可视化表格编辑器、模板与实时预览、AI 自然语言配置、AI 主编、多渠道通知。

（后续每次开发在此追加日期小节。）
