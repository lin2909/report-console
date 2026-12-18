# report-console

一个跑在手机（Termux + proot Ubuntu）上的个人「日报控制台」：用手机浏览器管理行情日报、周报、每日简报、网络探针、自选阈值提醒和收件人，不需要打开电脑。

仓库：<https://github.com/lin2909/report-console>

> 版本：v0.1.0（首个 MVP）  
> 路线图：见 [docs/REQUIREMENTS.md](docs/REQUIREMENTS.md)  
> 架构：见 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md)  
> 开发日志：见 [docs/DEVLOG.md](docs/DEVLOG.md)

## v0.1.0 已包含

- 手机本地 Web 控制台（PWA manifest，可添加到手机主屏幕）
- PIN 登录；配置写入前自动备份，最多保留 15 份
- **总览**：版本、手机电量/温度、网络探针摘要、调度器状态、手动运行记录
- **日程**：可视化修改归档/早报/午报/信号/周报/网络探针/自选检查的时间与开关；修改日报窗口、条数、置信度、标题
- **日报内容**：每日简报模块开关、天气位置、日历 ICS 地址
- **收件人**：SMTP、发件人、多个 To/Cc/Bcc、发送测试邮件
- **自选与提醒**：带校验的 JSON 编辑器（`watchlist.json`、`reminders.json`）
- **数据源**：带校验的 JSON 编辑器（新闻源、影响规则、全局排除词）
- **AI 与安全**：模型 Base URL / 模型名 / API Key（回显掩码）、修改控制台 PIN
- **日志**：调度器、任务输出、日报、归档、信号、周报、探针、提醒等日志尾部查看
- **立即运行**：手动运行归档、日报、午报、信号、周报、探针、自选检查

尚未完成（v0.2+ 计划）：自选/日历的可视化表格编辑器、数据源可视化表格、AI 自然语言改配置、AI 主编、事件追踪、多收件人版本、多渠道通知、手机系统日历读取。

## 仓库结构

```text
app/                控制台后端（Python 标准库 HTTP 服务）与前端静态资源
scripts/            手机端运行的日报/信号/探针脚本（Python）
phone/              Termux 侧调度器、tick、cron 模板
config/             默认配置模板（真实配置在手机，不进 Git）
docs/               需求、架构、开发日志
tests/              单元测试
```

## 本地运行（电脑开发/测试）

要求 Python 3.11+（无需第三方包即可启动服务；发送测试邮件时才需要 `requests`）。

```bash
# 1) 准备一个测试根目录，避免直接改动真实配置
#    Windows: 复制 scripts/、config/ 到 .test-root/，并创建 .test-root/config/console.json
# 2) 启动
REPORT_ROOT=/path/to/.test-root python app/server.py --host 127.0.0.1 --port 8787
```

`config/console.json`（示例见 `config/console.example.json`）里 `pin` 为空时不需要登录；设置 PIN 后必须登录。

主要环境变量：

- `REPORT_ROOT`：日报项目根目录（手机上是 `/root/dsh-report`）
- `TERMUX_HOME`：Termux 家目录（手机上是 `/data/data/com.termux/files/home`，用于读取调度器状态和日志）

## 手机上的部署结构（当前实际环境）

- Termux 家目录：`/data/data/com.termux/files/home`，放 `dsh-tick.sh`、`dsh_scheduler.py` 等
- Ubuntu 根文件系统：`/root/dsh-report`，放 `scripts/`、`config/`、`data/`、`logs/`、`.venv/`、`console/`
- 控制台服务在 Ubuntu 内运行：`.venv/bin/python /root/dsh-report/console/server.py`，默认监听 `0.0.0.0:8787`
- 手机浏览器访问 `http://127.0.0.1:8787`；同一局域网设备用手机 Wi-Fi 地址加 `:8787` 访问
- `phone/dsh-tick.sh` 会在每次 tick 检查控制台服务不在时拉起它

**安全**：控制台默认监听局域网，务必设置 PIN；不要在路由器上把 8787 端口映射到公网。如已暴露，请立即停止并更换 PIN/密钥。真实的 `config/brief.json`、`config/console.json`、`scripts/news-digest/mail.json`、`scripts/market-digest/llm.json` 已被 `.gitignore` 排除，**不要提交**。

## 版本管理

- 主分支 `main` 保持可部署；功能分支合并后打语义化版本标签
- 每个版本维护 `CHANGELOG.md`、`docs/REQUIREMENTS.md`、`docs/DEVLOG.md`
- 发布前在手机跑一轮冒烟测试；上一版部署包保留以便回滚
- 每个设置修改都会由控制台自动备份旧配置到 `logs/config-backups/`

## 许可

暂未添加 LICENSE；在添加前默认保留所有权利。
