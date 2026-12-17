# 全市场期货数据准备

使用 [正式期货配置](../configs/futures.formal.yaml) 校验历史合约数据、应用历史规则并生成每日可交易品种池和目标合约映射。

执行后续的因子、标签、模型和组合规划见 [期货研究指南](futures_research.md)。

## 掘金日线

登录掘金终端并配置[本机凭据](futures_execution.md)。只同步数据时无需策略 ID。

正式配置按季度下载并缓存六个交易所的历史数据，使用实际交割年份区分郑商所重复代码，回测时恢复掘金原始代码。异常 OHLC 记录保留在 `excluded_ohlc.parquet`，对应价格不进入选约和成交。`snapshot.json` 分别统计未返回日线和排除的异常记录。示例截止日可换成已结束的交易日。同步生成新配置并保留研究划分。

~~~powershell
python -m quantaalpha.futures -c configs/futures.formal.yaml --gm-sync --start 2017-01-01 --end 2026-11-30
~~~

以下按比例划分和指定品种的选项仅适用于试点。

~~~powershell
python -m quantaalpha.futures -c configs/futures.yaml --gm-sync --start 2026-01-05 --end 2026-03-31
~~~

默认按配置中的交易所逐日读取 get_symbols 的历史期货快照，排除连续代码，对实际月份合约批量读取不复权日线。以 get_trading_dates_by_year 提供的交易日构建日频索引。输出位于 data/gm 下的独立目录，控制台返回新配置路径。--snapshot-dir 可指定尚不存在的目录。--products SHFE.RB,DCE.I 仅用于小范围试跑。默认按交易日约 60%、20%、20% 切分，可以用 --splits 2026-02-26 2026-03-13 指定训练和验证的最后交易日。

snapshot.json 记录范围、缺失日线数、未覆盖交易所和时间假设。日线开盘价可能来自前一晚，日历表中的 00 点是交易日索引。日线、保证金和开盘价统一假定在当日 18 点可用，日历假定预先已知。缺失日线不做前值填充。采用最近已知合约保证金、配置佣金、退市日及换月缓冲，无法从这些数据重建逐时段行情、历史限仓、交割规则或完整交易所费率。试点遇到跨十年复用代码时须分段同步。

## 手动数据入口

将四张历史表放到配置指向的位置。表支持 CSV 和 Parquet，相对路径以 YAML 文件所在目录为基准。使用 CSV 时修改配置中的后缀。

```powershell
python -m quantaalpha.futures -c configs/futures.yaml
python launcher.py mine --config-path configs/futures.yaml
python -m quantaalpha.backtest.run_backtest -c configs/futures.yaml
```

现有 Python 环境可按 [项目依赖](../requirements.txt) 安装。只跑期货数据准备时，可以使用下面的依赖组合。PyArrow 26 开始要求 NumPy 2.x，因此在项目的 NumPy 1.x 环境中使用 PyArrow 26 之前的版本。 [Apache Arrow 26 兼容性说明](https://arrow.apache.org/blog/2026/10/08/26.0.0-release/)

```powershell
python -m pip install "numpy>=1.24,<2" "pandas>=1.5,<3" "pyarrow>=14.0.1,<26" "PyYAML>=6.0" python-dotenv
```

Web 使用 `POST /api/v1/futures/start`，请求示例为 `{"configPath":"configs/futures.yaml","mode":"prepare"}`。

## 输入表

所有表都提供 `exchange`、`available_at` 与 `source`。时间按 ISO 8601 写入，带 UTC 偏移，如 `2024-01-05T18:00:00+08:00`。`available_at` 表示该行字段和版本对策略真实可用的时间。更正记录保留原列键并使用新的可用时间。同一个键和可用时间的重复行可去重，字段有冲突的记录会被拒绝。

| 表 | 其余必填字段 | 可选字段和格式 |
| --- | --- | --- |
| `contracts` | `product, contract_code, delivery_month, listed_on, last_trade_date, delivery_type, multiplier, tick_size, quote_unit` | `vendor_code` 可保留原代码。交割月用 `YYYY-MM`，交割方式用 `physical` 或 `cash` |
| `bars` | `contract_code, trade_date, open, high, low, close, settlement, prev_settlement, upper_limit, lower_limit, volume, open_interest, turnover, status` | `status` 取 `trading`、`halted` 或 `no_trade`。价格、成交量、持仓量和成交额的缺项留空。成交量与持仓量以手为单位 |
| `sessions` | `product, trade_date, session, session_type, start_at, end_at` | `session_type` 取 `day` 或 `night`。取消时段时用 `is_open=false` 并附发布时间。品种专用日历可以覆盖交易所通用日历 |
| `rules` | `product, valid_from, valid_until, margin_rate, open_fee, close_fee, close_today_fee, open_fee_basis, close_fee_basis, close_today_fee_basis` | `contract_code` 默认 `*`。`last_position_date` 和 `position_limit` 可留空。单腿费率用 `per_lot` 元/手或 `notional_rate` 小数费率，保证金率用小数 |

交易所代码为 `SHFE`、`INE`、`DCE`、`CZCE`、`GFEX`、`CFFEX`。合约代码要在同一交易所的整个历史范围内唯一。遇到循环使用的供应商短代码，按真实交割年月转换为唯一代码，在主表保留原代码，并让行情和规则引用统一代码。

夜盘的 `trade_date` 按交易日历填写， `start_at` 可以落在前一个工作日。`sessions.product=*` 为通用日历。如果某一品种提供了专用日历，应完整覆盖它的历史和验证窗口后的已知时段。日线的 `available_at` 至少落在所属交易日全部已知时段结束之后。选约需要截止时点已知的下一交易日时段，以及足够的临期缓冲交易日。

规则在 `valid_from` 至 `valid_until` 闭区间内生效，`valid_until` 留空表示开放区间。匹配时依次使用合约级、品种级和交易所级快照，当前层级中选择生效时间最近且可用的版本。通用交易所规则的 `product` 和 `contract_code` 均为 `*`。空白 `last_position_date` 使用合约最后交易日作为边界，再检查配置要求的提前换月天数。

## 全市场选约与产物

默认在每个交易日北京时间 19:00 锁定信息。`next_open` 选下一个交易日当时已知、且在信号之后开始的第一个时段，`day_open` 选择下一可用的日盘时段。方向策略每天每个品种生成一行。候选按持仓量、成交量、交割月和合约代码排序。现约仍合格时，领先的新合约需为更远月份、达到配置的相对持仓量门槛并连续确认。现约失去资格时，从当日剩余的合格合约重新选择。近远月依据交割月份，流动性第一和第二依据持仓量与成交量排名。

同合约的连续收益使用当天信号序列对应合约的当日与上一个交易日收盘价，分母取上个收盘价绝对值。首日、缺行情或分母为零时保留缺值。换月映射同时保留 `previous_target`、`target_contract`、目标交易日、执行时段和触发原因。后续执行模块可以据此对照实际成交。

每个 `run_id` 对应独立目录。`manifest.json` 记录状态、配置 SHA256、源文件 SHA256 与覆盖统计，`config.json` 记录解析后的配置。其余文件可以直接用 pandas 或支持 Parquet 的工具读取。

| 文件 | 用途 |
| --- | --- |
| `contract_candidates.parquet` | 每日合约资格、可用时点、成交量与持仓量、历史规则及排除原因 |
| `universe.parquet` | 品种目标合约、近远月、流动性排序、换月时点和连续收益 |
| `coverage.csv` | 每日各交易所的输入合约、时点已知行情、合格合约、合格品种和规则缺口统计 |
