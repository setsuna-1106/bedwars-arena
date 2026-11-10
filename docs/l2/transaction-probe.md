# L2 事务容量短测

性能探针可用 `--measure-transactions` 逐笔记录已尝试事务的 ID、事实数和规范化 UTF-8 字节数，以及成功批次的对应峰值。事务计数包括整个监测期，成功批次可能属于后来故障的 tick，不等于完整边界数；测量失败会单独计数，不改变引擎执行。探针在两种场景各先执行 5 tick 带／不带仪器的轨迹对照；单元测试另以独立调用剖析核对峰值，并检查拒绝事务不会改变状态。

使用 [schema 4 临时配置](../../examples/l2-temporary-limits-v4.json)，标准出生开局与高负载预置并行各监测 60 秒，并同时运行工程检查。标准开局完成 349 tick、617 笔成功批次；高负载完成 216 tick、950 笔成功批次。两场均无故障，未终局或截断，没有未计量的事务。

| 场景 | 单笔新增 ID 峰值 | 单笔事实峰值 | 事实字节峰值 | 计划字节峰值 |
| --- | ---: | ---: | ---: | ---: |
| 标准开局 | 8 | 1 | 337 | 106,605 |
| 高负载预置 | 32 | 17 | 5,003 | 250,579 |

各列是分别观察到的峰值，不一定来自同一笔事务。完整计划计入处理器提供的整个执行更新，随保留历史增长；高负载是特定的可复现预置，不是所有合法状态的上界。探针额外编码事务且与其他进程并行，不能用本次 tick 数推算正式吞吐量。结果、逐次采样和检查点保存在 `artifacts/l2-transaction-probe/`。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-performance-probe.py \
  --scenario opening --wall-seconds 60 --limits examples/l2-temporary-limits-v4.json \
  --measure-work --measure-capacity --measure-transactions \
  --output artifacts/l2-transaction-probe-repeat
```

全项目检查通过 395 项测试；独立安装环境通过 12 项探针与事务限额测试；两场检查点分别重放完整前缀并恢复到 tick 350 和 217。安装包沿用上一阶段未改变的代码，wheel SHA-256 为 `82b0f3fb34391b190b534669a69eebd759f5b0ed83fe624ade562404df0df835`。短测样本不足以单独决定正式限额；仍须处理完整记录、整轮输入、几何工作及编码峰值，并综合合法边界、高负载测试和余量后才可开启标准长局。
