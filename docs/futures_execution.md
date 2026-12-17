# 期货回测、因子挖掘与归档

## 掘金回测

正式配置须在 [主 Agent 终审](#研究时间划分) 通过后独立运行掘金。下列短期试点命令使用旧配置，仅供接口联调。

默认使用六个交易场所的真实月份代码。先按[数据准备指南](futures_data_preparation.md)同步日线。项目从 Windows 普通凭据 FuturesQuant/GM 读取凭据，用户名为已有策略 ID，密码为机器绑定的 Token。也可以在启动进程前设置 GM_TOKEN 和 GM_STRATEGY_ID。程序不会把这两个值写进配置或归档。

~~~powershell
python -m quantaalpha.futures -c configs/futures.yaml --gm-backtest
python -m quantaalpha.futures -c configs/futures.yaml --agent --run-id research01
python -m quantaalpha.futures -c configs/futures.yaml --gm-backtest --winner-run research01
~~~

第一条回测配置中的固定表达式。第二条只运行开发集挖掘。第三条读取已完成任务的胜出表达式，核对配置、输入摘要、代码版本和依赖。每次运行使用独立目录。两阶段也可合并为 --pipeline。

最终训练只用验证截止日前已知的标签。掘金子进程只处理测试段分数，按当日模拟账户净资产、可用资金与实有持仓生成整数手委托。默认初始资金 1,000 万元，佣金比例和滑点比例均为 0.0001。使用 MODE_BACKTEST、ADJUST_NONE 和 backtest_match_mode=0。19 点提交委托，最后一个交易日只记录权益。以掘金完成回调的 pnl_ratio 为区间收益，期末仓位按引擎口径计价。

核价以回报时间对应的信号日寻找下一交易日开盘价，按买卖方向计入滑点。同时按信号日、合约、方向和开平核对手数，并用末日权益复算收益。未核实成交、手数或权益不符、发生拒单时，manifest 的 execution_verified 为 false。日线停牌、无成交和流动性不足均可能导致价格无法复核，应查原始流水。order_intents.parquet 只描述固定权益下的静态计划，实际委托见 gm_orders.json。

## 本地逐日结算诊断

仅对另行提供真实分时段报价与历史规则的配置使用 --simulate。掘金日线快照只供研究和掘金回测。

模拟在信号之后的首个配置时段处理委托，按成交价格、合约乘数和整数手数记账。夜盘归属日由交易日历定义。每个交易日按首次发布的正式结算价盯市，按当时生效的历史规则计算费用和保证金。期末净值使用累计结算权益计算，毛净值使用同一成交序列扣费前、扣滑点前的盈亏，现金基准收益为零。开发验证和封存测试各自以配置的初始资金开始。 [财政部《期货和衍生品法》第三十九至四十一条](https://jdjc.mof.gov.cn/fgzd/202205/t20220518_3811215.htm)

| 输入或配置 | 用途 |
| --- | --- |
| `openings.available_buy_lots`、`available_sell_lots` | 可选的两个方向开盘可用手数。缺项时使用 `execution.opening_lot_limit`，两者都给出时取较小值 |
| `openings.upper_limit`、`lower_limit` | 可选的时点有效价限。开盘成交价按 tick 和滑点修正后超出价限时拒单。可用性同时受 `can_buy`、`can_sell` 和报价发布时间约束 |
| `execution.quote_timeout_seconds`、`slippage_ticks` | 从计划开盘时间起可接受首条开盘报价的秒数，以及每手在成交价中计入的滑点 tick 数 |
| `execution.close_priority`、`fee_multiplier` | `yesterday_first` 或 `today_first` 决定平仓顺序，费用系数作用于历史快照中的按手费或按额费 |
| `execution.allow_cash_delivery`、`data.cash_settlements` | 显式允许持到现金交割。结算表须包含 `exchange, contract_code, trade_date, settlement_price, available_at, source`。可在历史规则中配置 `delivery_fee` 和 `delivery_fee_basis` |

方向换月先平旧仓，再按平仓比例与资金上限推进新仓。跨期新开需要两腿报价同时可用，并保持整数手配比。订单缺报价、方向不可成交或触及涨跌停时，可在订单表查看原因。临期和保证金不足触发减仓，未退出的到期持仓写入风控表。实物交割以配置内持仓截止日及可用时段管理退出。现金交割走公开结算价，正常日结算价不能替代交割结算价。持仓缺少正式日结算时，该次回放报错并保留已发布的准备结果。 [上海国际能源交易中心结算细则](https://www.shfe.com.cn/regulation/ineregulation/businessmethods/settlement/202606/t20260622_832188.html)

每日对账式为 `净盈亏 = 毛盈亏 − 滑点 − 手续费 = 多头净盈亏 + 空头净盈亏`，`期末权益 = 上期权益 + 净盈亏`，`可用资金 = 期末权益 − 保证金 − 冻结资金`。开盘委托使用当时可成交部分，剩余手数到期，因此日终冻结资金为零。产物按元、手记账，所有实际输入的价格、乘数和费率应与适用历史规则一致。

## Agent、因子库与复现

### 半自动挖掘

正式配置只支持主 Agent 与 WorkBuddy 分工。正式权限和复核顺序见[研究时间划分](#研究时间划分)。以下单模型、历史参考、前十名选择和自动回测规则仅适用于试点。

`configs/futures.yaml` 默认启用 `agent.mode: semi_auto`。旧配置未指定模式时沿用 `single`。在研究台选择「QuantaAlpha 挖掘」后可以切换，网页启动只做开发筛选。需要最终回测时，选择已通过的任务再单独启动掘金。CLI 的 `--pipeline` 会在通过后自动回测。

主模型支持 Chat Completions 和 Responses 两种协议。填写供应商的基础地址（例如 `https://example.com/v1`）及模型 ID，客户端会拼接 `/chat/completions` 或 `/responses`。远端需 HTTPS，本机可用 HTTP。保存设置不会调用模型。Windows 凭据名为 `FuturesQuant/Supervisor`。同地址更换模型时可以留空沿用已保存的密钥，换地址须提供新密钥。也可在进程环境或项目根目录 `.env` 配置 `FQ_SUPERVISOR_BASE_URL`、`FQ_SUPERVISOR_MODEL` 和 `FQ_SUPERVISOR_API_KEY`，协议 `FQ_SUPERVISOR_PROTOCOL` 取 `chat` 或 `responses`。使用环境配置时请配齐整组，网页不覆盖这组设置。

WorkBuddy 使用本机 7864 端口，依次读取 `FUTURESQUANT_WORKBUDDY_KEY` 和 Windows 凭据 `FuturesQuant/WorkBuddy/127.0.0.1:7864`。两端凭据独立。模型可能收到研究方向、报告节选、字段、历史开发结论、候选表达式及开发验证摘要。运行前请确认材料适合提交给所选服务。

1. 主 Agent 给出机制、竞争解释、证伪条件和各方向任务。参考同一快照中最多四条既往开发决策，排除验证截止日更晚的记录。
2. AlphaAgentLoop 保留五步流程。WorkBuddy 生成表达式、归纳验证结果并执行变异和交叉。本地训练配置因子基准和各组候选。`agent.review_after_round` 指定中期审查轮次，主 Agent 可继续、调整方向或叫停。
3. 终审只看开发集。按评价指标取最多十组候选，附前后半段表现、同样本基准差值及预测相关性。少于 `agent.min_validation_days` 个有效日不能入选，默认 5 天，少于 20 天标注短样本。这些是工程筛选参数，不足以证明长期有效。主 Agent 可批准一组或全部拒绝。只有获批的开发候选才进入共享期货因子库。拒绝、叫停和全部不达标时任务返回 `stopped`。

主模型调用和 Token 预算分别由 `supervisor_max_calls` 和 `supervisor_max_tokens` 控制。执行端使用 `max_calls` 和 `worker_max_tokens`。研究台「本次预算」可临时覆盖。请求前按 UTF-8 字节数加消息余量估计输入并预留输出，响应后优先使用供应商返回的总 Token，用量缺失时保留估算值。实际收费以供应商为准。请求失败或预算不足时保存为 `paused`，不自动重试或切换供应商。

在「研究进度」选择暂停的任务，按需提高累计预算后点「续跑任务」。也可使用以下命令。新目录会重建开发流程，复用检查点中校验通过的成功模型响应，保留原始目录和累计开销。模型、地址、方向、数据、代码和非预算配置需保持一致。切换模型请新建任务。检查点 `.research-checkpoint.json` 含研究响应，请保存在本机。

```powershell
& .\.venv\Scripts\python.exe -m quantaalpha.futures -c configs/futures.yaml --agent --resume-from <暂停任务ID>
```

### 单模型与因子归档

`agent.mode: single` 时可用 `workbuddy`、`llm` 或 `fixed`。WorkBuddy 单模型的每条轨迹通常使用三次调用，变异和交叉各增加一次，多方向规划另需一次。固定模式在掘金配置下只评价配置基线及逐项剔除候选。

横截面以开发验证日均 RankIC 排序，时序和跨期以平均品种内相关性排序。候选评价不调用掘金收益回测。agent.report 可指向本机 PDF、Markdown 或文本文件。agent.seed_library 可指向原版 all_factors_library.json，重新计算可用公式，忽略旧代码、旧得分和旧行情缓存。无法使用的公式记录在报告中。每次挖掘通过原版 FactorLibraryManager 归档各轨迹选出的因子。

期货因子面板和评价缓存分开存放在输出目录的 `.cache`，按输入内容、市场、频率、换月、代码与依赖版本等绑定。评价额外绑定标签、模型、策略、报价、撮合和费用参数。Agent 使用期货专用的 `factor_library.sqlite3` 保存胜出表达式、样本范围、数据与规则版本、缓存键和历史评估，按因子身份和 `run_id` 去重。每轮的候选与状态保存在 `agent_progress.json`，最终选择及指标保存在 `agent_report.json`。

## Web 与归档

### 研究时间划分

研究台默认读取 `configs/futures.formal.yaml`。四个手柄控制训练开始、训练截止、验证截止和测试截止。支持拖动、键盘方向键和日期输入。开始日和截止日均含当天，从配置中的 `formal.warmup_start` 起至训练开始日前的行情仅预热指标。计划按日历保留，实际样本按交易日计数。斜纹区对应尚无行情的日期。每次选择一个预测周期，切换后需重新选择匹配的候选或续跑任务。

- 选择「因子诊断」可离线检查基准。模型每隔 21 个交易日扩展训练一次。每折只采用前一段结束前已退出且已公开的标签，填补与标准化只根据当折训练样本估计。
- 「QuantaAlpha 挖掘」在同一验证集上反复生成和筛选候选。主 Agent 查看排名最高且满足有效天数要求的候选，结合分板块表现和相对基准的同样本 Rank IC 增量进行终审。通过后将表达式、参数和日期写入 `frozen_plan.json`。暂停后通过校验的任务可使用检查点续跑。
- `.formal-audit.sqlite3` 在结果目录记录研究、终审、冻结和测试访问。旧版正式配置的两段验证合并到原复核截止日，测试开始日不变。历史记录保留原日期，仅供查阅。此前参加过试点、开发或复核的时段不能再用于独立测试。审计仅覆盖项目内留存的记录。
- 「掘金收益回测」只接受已批准且参数未改动的冻结方案。测试区间必须已经结束、行情完整且未用于开发或复核。允许追加新行情，冻结前历史、源码和依赖需一致。最终模型用验证集结束时可用的历史样本按冻结参数拟合一次，测试全程不调参。启动测试会登记访问，即使任务随后中断也不会自动解封重试。冻结后的 3–6 个月是建议观察期，研究台不会自动开启模拟交易。

浏览器按配置记住选择。每个任务归档 `config.json`、`manifest.json`，模型任务另存 `folds.json`。原 YAML 保持不变。试点配置 `configs/futures.yaml` 使用原四个交易日手柄，试点诊断可能计算测试期指标，请仅用作短期接口验证。

Web 接口 `POST /api/v1/futures/start` 的 `researchWindow` 对应四个日期字段 `start_date`、`train_end`、`validation_end`、`test_end` 和可选的整数 `horizon`。`profileSha256` 取自配置接口返回的 `configSha256`。不传区间时沿用 YAML。命令行示例如下。

~~~powershell
python -m quantaalpha.futures -c configs/futures.formal.yaml --research --research-window 2018-01-01 2022-12-31 2026-04-30 2027-04-30 --horizon 5
~~~

### 联动启动

Windows 下将 `FuturesQuant` 和 `workbuddy-manager` 放在同一父目录，保留两个项目各自的 `.venv`。研究台需要 Node.js 和下方的前后端依赖。WorkBuddy 需要支持本机嵌入的 Manager 版本，以及已配置的 `upstream/wb2api.exe` 和 `upstream/config.json`。在 `workbuddy-manager/.env` 设置 `WB_FUTURESQUANT_EMBED=1`，改动后重启 Manager。

在 FuturesQuant 根目录执行 `.\start-web.ps1`。脚本会检查代理上游（7863）、管理服务（7864）、研究后端（8000）和前端（3000），复用已就绪的服务，启动日志位于 `data/logs/web/`。

打开 [WorkBuddy 管理页](http://127.0.0.1:3000/#workbuddy)。嵌入仅允许 `http://127.0.0.1:3000`，使用 `localhost` 时请切换到上述地址。管理页沿用原登录，可全屏或独立打开。页面显示「上游未连接」时可继续使用管理页排查代理。若管理服务离线，页面会在可见时每 30 秒重试，也可以点击「重新连接」。

### 单独启动研究台

从项目根目录打开两个 PowerShell 终端，分别执行下面两组命令。论文 PDF 提取与模型模式另需项目的文档和模型依赖。

```powershell
$py = '.\.venv\Scripts\python.exe'
uv pip install --python $py -r requirements/futures.txt -r frontend-v2/backend/requirements.txt
$env:BACKEND_HOST = '127.0.0.1'
& $py frontend-v2/backend/app.py
```

```powershell
Set-Location frontend-v2
npm.cmd install
npm.cmd run dev -- --host 127.0.0.1
```

访问 [本地期货研究台](http://127.0.0.1:3000/)。可先同步行情并自动加载新配置，同步后默认进入 QuantaAlpha 挖掘，完成后自动选中对应的掘金回测候选，手动点击启动。接口 `POST /api/v1/futures/start` 必须提供 `mode`，可选 `configPath`，默认为 `configs/futures.formal.yaml`。sync 需要 start 和 end，agent 可传 direction，gm 可传 winnerRun。运行期间按 taskId 查询，完成后按 run_id 查看产物。

| 归档路径 | 内容 |
| --- | --- |
| `manifest.json`、`config.json` | 任务状态、有效配置、数据和规则版本、输入文件摘要、源代码及依赖版本、随机种子 |
| `contract_candidates.parquet`、`universe.parquet`、`coverage.csv` | 合约资格、目标合约及换月原因、各交易所逐日覆盖 |
| `predictions.parquet`、`order_intents.parquet` | 模型预测与静态账户产生的订单意向 |
| `simulation_orders.parquet`、`simulation_fills.parquet`、`simulation_positions.parquet` | 按结算账户生成的实际模拟委托、成交流水和期末持仓 |
| `settlement.parquet`、`simulation_equity.parquet`、`simulation_contract_pnl.parquet` | 逐日结算、权益与基准序列、分合约多空净盈亏 |
| `simulation_risk_events.parquet`、`simulation_report.json` | 风控事件、执行统计和开发验证与封存测试分段结果 |
| gm_report.json、gm_equity.json | 掘金指标、逐笔核价统计与每日账户权益 |
| gm_orders.json、gm_fills.json | 掘金委托和成交回报 |
| all_factors_library.json、trajectory_pool.json、evolution_state.json | 原版因子库、轨迹与阶段状态 |
