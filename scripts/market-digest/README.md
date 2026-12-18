# market-digest — 全领域热点 + AI 逐条标注股票

> 2026-12-15 起日常运行已迁到 Redmi K30 Ultra 手机（Termux + Ubuntu，见 [phone-server](../../phone-server/README.md)）。
> 本文保留 PC 版（PowerShell）说明；Python 版入口为 `market_digest.py` / `archive_news.py`，Windows 的
> `DSH-NewsArchive`、`DSH-NewsReportAM`、`DSH-NewsReportNoon` 计划任务已禁用。

覆盖时政民生、军事、国际、科技、财经、农业、医疗、商品八个板块，每条新闻由大模型判断「利好/利空 + 相关 A 股代码 + 逻辑」，每天 08:00 发邮件。

## 用法

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\market-digest\market-digest.ps1          # 抓取并保存
... -Mail                                                                                    # 抓取并发送
... -PerSection 10                                                                           # 每板块最多条数
... -NoSave                                                                                  # 只打印
```

## 数据源（16 个）

| 板块 | 源 |
|---|---|
| 时政/民生 | 央视新闻、中新网滚动、观察者网 |
| 军事 | 中国军网 |
| 国际 | 中新网国际 |
| 科技 | IT之家、工信部 |
| 财经 | 东方财富快讯、新浪财经 7×24、央行、证监会 |
| 农业 | 农业农村部 |
| 医疗 | 国家医保局 |
| 商品 | 金投网、OilPrice |

## AI 标注怎么工作

1. 抓到新闻后，把标题列表一次性发给大模型（`llm.json` 里的 baseUrl/model/apiKey）
2. 要求返回结构化事件：`{i, event, dir, sectors, stocks, confidence, reason}`
3. `event` 限定为：政策、订单、并购、业绩、产能、监管、事故、宏观、情绪、其他
4. 提取所有 6 位代码，调东财行情接口查**当日涨跌幅**，附在代码后面
5. 再调 `validate.py`（腾讯行情接口，PC/手机都能直连）拉量比 / 换手率 / 60 日涨幅，生成「验证」结论
6. 模型判定为「无关」的不显示；API 失败时回退到关键词规则

邮件版式：

- **顶部「仓位刻度」条**：读 `data\market-signal.csv` 的赔率分数，换算成建议仓位上限（≥80 满仓 / 60–80 七八成 / 40–60 五六成 / 20–40 三四成 / <20 一两成）；数据超过 5 天会标注「已过期」；读不到就不显示。
- **顶部「⭐ 重点速览」框**：把所有 `置信度 > 0.6` 的条目单独挑出来放在邮件最上方（含正文因每板块 10 条上限而未展示、只出现在汇总表里的条目），按置信度从高到低排列；
- 每条新闻带序号、标题加粗，正文与汇总表里的置信度一律 > 0.6 时**绿色加粗**（`#1a9c4b`），≤ 0.6 显示灰色；
- 正文按板块分组，末尾是全量「影响汇总」表。

预览邮件（不抓取、不调 LLM、不发信）：

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\market-digest\market-digest.ps1 `
  -PreviewReport logs\reports\market-20261210-0802.md -HtmlOut preview\mail.html
```

加 `-Mail` 则把这份预览渲染结果当测试邮件发出（主题带「测试」前缀）。

输出示例：

```
→ 利好｜事件：订单｜中国中车(601766 +1.50%)、时代新材(600458 -0.20%)｜置信度 0.7｜板块：轨交｜CR450 定型带动订单
```

括号里的涨跌幅是用来判断**消息是否已被消化**的：绝对值 ≥ 3% 说明当天已经异动，追高要谨慎。

## 成本

每次约 60 条新闻、2–3k tokens。按 deepseek-chat 计费，一天几分钱。

## 验证结论怎么读

| 条件 | 结论 |
|---|---|
| 量比 ≥ 1.5 且涨 ≥ 3% | 放量上涨，资金抢筹 |
| 量比 ≥ 1.5 且跌 ≤ -3% | 放量下跌，抛压重 |
| 量比 ≤ 0.7 | 缩量，无资金响应 |
| 60 日涨幅 ≥ 30% | 位置偏高，注意回撤 |

手机网络下东财接口不可达，因此 `validate.py` 已从 AkShare 改为腾讯行情接口（`qt.gtimg.cn` 的快照 + K 线），
量比、换手率、60 日涨幅都能取到；AkShare 只作为腾讯接口完全不可用时的兜底。

## 已知风险

- **代码由模型生成，可能不准**（板块选对了但个股选偏、代码张冠李戴）；
- 方向判断是模型观点，同一新闻可以有两种解读；
- 全部内容仅供信息参考，不构成投资建议。

## 定时任务

| 任务 | 频率 | 作用 | 消耗 |
|---|---|---|---|
| `DSH-NewsArchive` | 每小时（:05） | 抓 16 个源写入 SQLite，按标题去重 | 0 token |
| `DSH-NewsReportAM` | 每天 08:00 | 标注过去 12h 新条目、发邮件 | 一次 LLM |
| `DSH-NewsReportNoon` | 每天 12:00 | 同上 | 一次 LLM |

三个任务的动作都是 `wscript.exe //B scripts\run-hidden.vbs <脚本>`，用隐藏方式启动 PowerShell，不会弹控制台窗口（见工作区 README「定时任务为什么不再弹窗」）。

```powershell
schtasks /query /tn "DSH-NewsArchive"
schtasks /end /tn "DSH-NewsArchive"
schtasks /delete /tn "DSH-NewsReportAM" /f
```

## 存档库

`data\news.db`（SQLite），字段：标题、来源、板块、链接、首次/最后出现时间、事件、方向、代码、置信度、是否已标注。

- 每小时抓取按标题哈希去重，同一条新闻只入库一次，重复出现只更新 `last_seen`
- 已标注的条目不会重复送 LLM，避免重复计费
- 报告只取「过去 12 小时、未标注」的条目，因此**短暂出现过的新闻不会丢**

命令行查看：

```powershell
python scripts\market-digest\db.py stats
python scripts\market-digest\db.py pending 12 20
```

## 置信度过滤

`-MinConfidence 0.4`（默认）：低于 0.4 或没有标注的条目不进入报告；若过滤后为空，**不生成报告也不发邮件**。

## 输出位置

- 报告：`logs\reports\market-YYYYMMDD-HHmm.md`
- 日志：`logs\market-digest.log`
- 邮件：（收件人见 scripts/news-digest/mail.json 的 to 字段）（配置在 `..\news-digest\mail.json`）

