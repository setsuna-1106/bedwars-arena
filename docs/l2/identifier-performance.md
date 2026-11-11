# L2 状态标识符校验优化

受控高负载场景启用剖析时，从 tick 25 推进到 45 的 20 次决策中，完整 L2 状态校验调用了 326 次。标识符控制字符检查和地图实例 ID 的重复校验是其中可见的开销；剖析会显著改变运行时间，不作为实际吞吐量。

普通字符串的控制字符检查改为预编译表达式；字符串子类仍按原有迭代方式检查。L2 实例 ID 若已经匹配固定 `i` 加 16 位小写十六进制格式，就无需再重复检查通用标识符格式；其他输入保留原有校验及错误处理。实例分配范围、重复、队列和对象引用等世界相关检查仍逐次执行。

对旧高负载检查点的 tick 1576 世界状态进行只读夹具测试，并显式使用 schema 17 临时容量；该文件没有被迁移或恢复为对局。优化前后各运行 50 次校验，去掉首次冷缓存后，49 次的平均耗时分别为 25.59 ms 和 23.53 ms，中位耗时为 24.93 ms 和 23.22 ms，状态哈希一致。两次没有隔离系统负载，仅说明该夹具上的单函数结果。

标准开局分别使用 schema 1 与 [schema 17 临时容量](../../examples/l2-temporary-limits-v17.json) 做 100 tick 逐帧对照；两种配置下，世界状态、队伍公开引用、12 席观察哈希、输入回执、事件和终局标记均一致。schema 17 下分别单次运行的 Runner 推进耗时为 15.81 秒和 13.50 秒，不能据此外推完整标准局速度。可使用 [对照脚本](../../examples/l2-boundary-benchmark.py) 显式选择相同容量：

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-boundary-benchmark.py \
  --limits examples/l2-temporary-limits-v17.json --ticks 100 \
  --output artifacts/l2-identifier-optimization/repeat.json
```

独立 Python 3.12.14 wheel 环境在仓库外通过 65 项相关测试；使用该包运行的 5 tick 诊断按短外部上限截断，并从 tick 0 完整重放。wheel SHA-256 为 `53909543e3bc88d5fcfbf07dc79b3b9a09a316eb9861cb349caf5d0655ec263e`，包代码 SHA-256 为 `fcef9e804bc218cfb66ad796878e9b6f4233199b565d6098f99b4d735c5c8733`，结果保留在 `artifacts/l2-identifier-optimization/`。正式容量和完整标准局仍未验收。

全项目 `scripts/check.py` 通过 517 项测试，并完成语法、元数据、JSON、本地链接、安装后 CLI 及 L1/L2 定义检查。
