# L2 边界校验优化

边界校验仍检查玩家和地面物是否有地面支撑。地面是整数单位格，新的查询只检查与身体矩形可能相交的格子；仅在边界接触时仍不算支撑。定时任务按类型和截止 tick 分组后，仍逐项比较载荷并排除取消的任务。缺少有效到期任务、无支撑或其他非法状态仍会被拒绝。

测试用固定种子的随机矩形和整数边界情况对照原有矩形相交判断，并检查已取消的地面物到期任务不能冒充有效计划。实际脚本开局的 100 个 tick 在优化前后逐项比较了完整状态、公开引用、12 席观察哈希、输入、事件和终局标志，全部一致；两个运行的记录位于 `artifacts/l2-validation-comparison/`。

全项目检查通过 323 项测试；独立 Python 3.12.14 wheel 环境在仓库外通过 15 项边界及地面资源测试。wheel SHA-256 为 `13e9e3b746c7894b4407f49b09f7d88ccb5fbac1d74bbb2946ea53686624216e`，包代码 SHA-256 为 `83060607e295d54dd867a7c8f1a17d0661c2613ab8760dca6c0d185d83aa8343`；wheel 与环境保留在 `artifacts/l2-validation-performance/`。

在高负载补测 tick 1576 的状态夹具上，顺序执行各 10 次校验：优化前平均 75.01 ms，优化后平均 52.04 ms。夹具包含 341 个实体、399 个任务、1716 条消息和 577 条请求；两次使用相同状态哈希。它只作为已验证的输入状态，不是迁移旧检查点或继续旧局。测量不隔离系统负载，只说明此夹具的校验开销，不能推算全局或整局加速比。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-validation-benchmark.py \
  --checkpoint artifacts/l2-high-work-probe-v2/checkpoint.json \
  --output artifacts/l2-validation-comparison/repeat.json --iterations 10
```

此前记录仍须使用与之匹配的 wheel 重放。正式执行容量、完整标准局和长局性能尚待验证。
