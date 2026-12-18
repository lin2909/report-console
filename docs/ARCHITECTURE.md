# 架构说明

## 1. 总体结构

```text
手机浏览器 / 同 Wi-Fi 浏览器
        │ HTTP 8787
        ▼
app/server.py（手机 Ubuntu proot 内，Python 标准库 HTTP）
        │ 读写
        ├── /root/dsh-report/config/*.json        运行配置
        ├── /root/dsh-report/scripts/*/*.json     数据源、SMTP、LLM
        ├── /root/dsh-report/logs/                业务日志与配置备份
        └── /root/dsh-report/data/                新闻库、探针、行情、利率

Termux（原生 Python）
  dsh-tick.sh  ← cron 每 5 分钟 + Termux JobScheduler 1001 每 15 分钟
      ├─ 维持 wake lock / crond / runsvdir
      ├─ 拉起 console/server.py（若不在线）
      └─ dsh_scheduler.py
             ├─ 读 config/schedule.json、config/report.json
             ├─ 读 dsh-schedule-state.json
             └─ proot-distro login ubuntu -- .venv/bin/python scripts/...
```

## 2. 配置数据流

- 控制台只读写 JSON 文件，不直接改业务逻辑：
  - `config/schedule.json`：每个任务是否启用、时间/间隔；调度器每次 tick 读取
  - `config/report.json`：日报/周报参数（条数、窗口、置信度、标题、是否发信）
  - `config/brief.json`：简报模块开关、天气位置、日历源；`scripts/market-digest/brieflib.py` 读取
  - `config/watchlist.json`：自选和阈值；`watchlib.py` 与 `brieflib.py` 读取
  - `config/reminders.json`：日程提醒；`brieflib.py` 读取
  - `scripts/market-digest/config.json`：新闻源、影响规则、排除词；`reportlib.py` 读取
  - `scripts/news-digest/mail.json`：SMTP 与收件人；`reportlib.send_mail_html` 读取
  - `scripts/market-digest/llm.json`：LLM 配置；日报标注和周报综述读取
  - `config/console.json`：控制台 PIN、会话密钥、监听地址端口
- 控制台写入前校验关键字段，并在 `logs/config-backups/` 备份旧文件（每文件保留 15 份）。
- 敏感字段回显策略：`mail.json` 的 `code`、`llm.json` 的 `apiKey` 不在 GET 中回显；POST 留空则保留旧值。

## 3. 调度器

- `phone/dsh_scheduler.py` 在 Termux 原生 Python 运行，只用标准库。
- 两个触发源都调用 `dsh-tick.sh`：
  - cron：`*/5 * * * *`，Termux 进程存活时提供准点触发
  - Android JobScheduler 任务 1001（Termux:API 注册，15 分钟周期，`persisted`）：Termux 被杀或重启后由系统拉起
- `dsh_scheduler.py` 用 `~/.dsh-scheduler.lock` 做 `flock` 防重；控制台手动运行也占用同一把锁，避免和定时任务重叠。
- 状态文件 `~/dsh-schedule-state.json` 记录最近执行日期/小时/时间戳和重试次数。
- 错过处理：
  - 早报和午报同时过期时，跳过早报，只补午报
  - 归档只补当前小时
  - 失败最多重试 3 次后放弃本次窗口
- 调度配置读取路径：`$PREFIX/var/lib/proot-distro/containers/ubuntu/rootfs/root/dsh-report/config/{schedule,report}.json`。

## 4. 控制台服务器

- `app/server.py`：`ThreadingHTTPServer`，无第三方依赖；静态文件来自 `app/static/`。
- 认证：`POST /api/login` 校验 `console.json` 的 PIN，成功后设置 HttpOnly `rc_session` Cookie；Cookie 值由 `session_secret` HMAC 生成；PIN 为空则不鉴权。
- 主要接口：
  - `GET /api/ping`（公开）
  - `POST /api/login`、`POST /api/logout`
  - `GET /api/status`
  - `GET/POST /api/schedule`、`/api/report`、`/api/brief`
  - `GET/POST /api/recipients`、`/api/llm`、`/api/watchlist`、`/api/reminders`、`/api/sources`
  - `GET/POST /api/console`（只允许改 PIN）
  - `GET /api/logs?name=...&lines=...`（白名单日志）
  - `GET/POST /api/run`（手动运行允许的任务）
  - `POST /api/test-mail`
- 手动运行：在控制台进程内 `subprocess.Popen` 调用对应 Python 脚本，输出写入 `logs/manual-*.log`，并占用调度锁；不依赖额外守护。
- 控制台自身由 `dsh-tick.sh` 拉起；崩溃后最多等到下一次 tick（cron 5 分钟 / JobScheduler 15 分钟）。

## 5. 前端

- 单页应用：`app/static/index.html`、`style.css`、`app.js`，无构建步骤。
- 移动优先；顶部 tab 切换；所有保存动作调用 REST API。
- 初始结构编辑：

| 页面 | 控件 |
|---|---|
| 总览 | 状态卡片、立即运行按钮、运行记录 |
| 日程 | 任务时间/开关表单、报告参数表单 |
| 日报内容 | 简报模块勾选、天气位置、日历地址 |
| 收件人 | SMTP/发件人/收件人表单、测试邮件 |
| 自选与提醒 | JSON 编辑器（带校验和格式化） |
| 数据源 | JSON 编辑器 |
| AI 与安全 | 模型配置、PIN 修改 |
| 日志 | 日志选择器与尾部查看 |

## 6. 安全与限制

- 设备未 root；控制台仅在局域网使用，不暴露公网；建议配合 Tailscale 而不是端口映射。
- Android 12 已停止安全更新；控制台 PIN 与 SMTP/API Key 在本机明文存储，仅靠终端访问权限保护。
- 手机电池 24×7 满电有老化/鼓包风险，建议使用充电上限或智能插座。
- 网络探针监控的是手机自身网络与依赖服务，不直接监控 PC 本地代理。
- 日历目前支持 reminders.json / ICS 文件 / ICS URL；直接读取手机系统日历需要原生 Android 组件，后续版本再做。

## 7. 版本管理

- Git + GitHub 公开仓库；`main` 保持可部署；功能分支合并后打语义化版本标签。
- 每个版本：`CHANGELOG.md`、GitHub Release、`docs/REQUIREMENTS.md` 状态更新、`docs/DEVLOG.md` 记录。
- 手机端保留上一版部署包，可回滚；真实配置与密钥不进 Git。
