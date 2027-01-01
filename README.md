# m6

命中码候选池预测（lottery-pool-forecast）：从历史「杀码」名次数据，用走查 + 保形校准预测某期最可能开奖的最小号码池。

- 入口：`sh sh/run.sh <predict|verify|reflow|trace|compare|preflow|round> -p A-B [-v C-D]`
- 引擎：`tools/pool_forecast.py`（纯 Python，无第三方依赖）
- 接手请看：[交接文档](docs/handover/HANDOVER-P7-2027-01-01-lottery-pool-forecast.md)
