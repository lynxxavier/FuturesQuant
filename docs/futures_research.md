# 全市场期货因子研究和组合目标

研究流程生成时点对齐的因子、收益标签、预测分数和订单意向。

## 运行

按 [数据准备指南](futures_data_preparation.md) 配好历史合约、日线、交易日历和规则。补齐 `data.openings` 的时段开盘报价，并在 `research` 设定实际日期范围内递增的 `train_end`、`validation_end` 与 `test_end`。默认 training.model 为 qlib。每折把可用的训练样本放入内存中的 DatasetH，通过 Qlib 0.9.7 的 LGBModel 准备训练集，使用 LightGBM 训练，再由 LGBModel 预测。可选 lightgbm 或 ridge。

```powershell
python launcher.py mine --config-path configs/futures.yaml --research
python -m quantaalpha.backtest.run_backtest -c configs/futures.yaml --research
```

[正式配置](futures_execution.md#研究时间划分)的因子诊断只生成验证集指标。主 Agent 依据验证结果终审，冻结后由掘金独立计算测试集收益。以下试点示例允许额外生成测试报告。Web 使用 `POST /api/v1/futures/start`，请求示例为 `{"configPath":"configs/futures.yaml","mode":"research"}`。

## 因子字段与计算

日线还提供 $open、$high、$low。原版 function_lib 中的滚动算子按标的计算，期货端要求完整窗口。另支持 TS_MAX、TS_MIN、TS_MEDIAN、TS_VAR、TS_RANK、TS_ZSCORE、TS_ARGMAX、TS_ARGMIN、TS_SKEW、TS_KURT、TS_MAD、TS_PCTCHANGE、TS_CORR、TS_COVARIANCE、EMA、WMA、DECAYLINEAR、SIGN、SQRT、EXP 和 FLOOR。只允许注册函数与非负滞后，不能执行模型返回的 Python 代码。

在 `factors.expressions` 中配置因子名及表达式。默认计算趋势、波动率、持仓量变化、流动性和期限结构。可用基础变量见产物 `factor_fields.json`。支持加减乘除、`DELAY`、`DELTA`、`TS_SUM`、`TS_MEAN`、`TS_STD`、`RANK`、`GROUP_RANK`、`ABS` 和 `LOG`。

```yaml
factors:
  min_cross_section: 3
  min_valid_factors: 2
  expressions:
    momentum: TS_SUM($return, 20)
    oi_rank: RANK(TS_MEAN($oi_change, 5))
    curve_in_group: GROUP_RANK($term_structure)
```

方向策略以品种为观察对象，跨期策略以合约对为观察对象。单合约研究可用 `build_factors(universe, config, grain="contract")` 单独计算。横截面排序只使用当日合格样本。分组排序默认用交易所，可通过 `portfolio.product_groups` 指定板块。滚动窗口要求足够的有效观察，缺行情和窗口不足保留缺值。研究开始日前的行情可以用于窗口预热，训练和报告使用配置的研究范围。

如有历史现货、库存或仓单数据，可用 `data.fundamentals` 配置 CSV 或 Parquet，列为 `exchange, product, trade_date, field, value, unit, available_at, source`。每个变量按品种、交易日和发布时间匹配。`spot_price` 的单位等于相应合约报价单位时，计算 `spot_basis = (spot_price - settlement) / abs(settlement)`。当天尚未发布的观察和版本修订保留为缺值或使用当时已发布的版本。

## 开盘收益标签与滚动训练

`data.openings` 支持 CSV 和 Parquet。必填列为 `exchange, contract_code, trade_date, session, quote_at, open_price, can_buy, can_sell, available_at, source`。`session` 与交易日历中的时段键对应。`quote_at` 是开盘报价所属时间，`available_at` 是该记录的历史发布时间。每一合约时段采用首次发布版本。`can_buy` 与 `can_sell` 都成立时纳入对称毛收益标签。无报价或无法交易的样本保留原因及可用的时点信息。开盘报价用于衡量标签，目标手数使用信号时点的结算价。

设定 `research.label_horizon_days` 后，按计划开盘入场，在指定数量的交易区间后开盘退出。方向策略持有期间如有换月，按两张合约各自持有区间的价差乘乘数计算毛盈亏，再除以入场绝对名义金额。跨期策略持有固定合约对，按 `near_lots` 与 `far_lots` 对两腿毛盈亏求和，再除以入场合计绝对名义金额。跨越临期限制、缺开盘价、开盘不可交易或日历不足分别记录。

每折开发验证使用扩展训练窗口。标签的结算和首次发布时间必须早于该折训练截止时间。开发指标和模型只用退出交易日处于开发区间的标签，夜盘按交易日归属判断。缺失值填补和缩放从该折训练数据估计。可选配置 `training.ridge_alpha_grid` 或 `training.boosting_round_grid` 进行开发验证比较。横截面策略按日均 RankIC 选参数，时序与跨期策略按平均品种内相关性选参数，指标不可用时比较绝对误差。`development_selection.json` 记录候选指标与单因子方向诊断。最终模型在验证截止日后的北京时间零点封存，整个测试段使用同一个模型。 [LightGBM 参数文档](https://lightgbm.readthedocs.io/en/stable/Parameters.html)

## 全市场组合与订单意向

`portfolio.strategy` 支持横截面 `cross_sectional`、时间序列 `time_series` 和跨期 `calendar_spread`。横截面从当天合格池首尾选多空。时序根据信号正负及 `min_score` 决定方向。跨期将信号转成按配置比例联动的近远月手数。资金与敞口上限均可配置，规模按整数手向下取整。

每手名义金额为已知结算价绝对值乘合约乘数，保证金估计采用当时已知的适用费率。组合复核总名义、净名义、单品种、分组、合约限仓、保证金占用与新开仓可用资金。持仓反向时先产生原方向平仓意向，再产生新方向开仓意向。跨期以组合单位调整两腿，整腿比例保持固定。阶段产物的 `execute_at` 是计划执行时段，`orders` 表达意向。

默认以 `portfolio.initial_equity` 对每个决策日独立规划，并标记 `independent_fixed_equity`。需要用已知持仓与资金推算平仓、换向和换手时，可向 `plan_portfolios` 传入逐日 `AccountSnapshot(equity, available_cash, positions)`。`positions` 是按合约记录的带方向手数。使用 `--simulate`，可按实际模拟成交与结算后的账户资金继续生成委托。 [期货撮合与归档指南](futures_execution.md)

## 运行产物

| 产物 | 内容 |
| --- | --- |
| `features.parquet`, `factor_fields.json` | 因子值、样本索引、因子覆盖、字段单位与分组口径 |
| `labels.parquet` | 入场、退出、发布时间、换月路径、毛收益与缺失原因 |
| `predictions.parquet`, `folds.json`, `models.json` | 验证及可选测试分数、训练截止、剔除样本量、预处理与模型 |
| `validation_report.json`, `development_selection.json` | 验证指标、参数对比与单因子方向 |
| `test_report.json` | 封存测试报告，由回测研究入口生成 |
| `targets.parquet`, `order_intents.parquet`, `portfolio_budgets.parquet` | 目标手数、订单意向、保证金和敞口约束 |
