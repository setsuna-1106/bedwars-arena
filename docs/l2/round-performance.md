# 轮次边界复制优化

开启和封口决策轮时，内部候选只复制会变化的状态路径；完整世界公开边界和策略观察仍保持独立。若校验失败，轮次、历史和已发布状态均不改变。测试分别对 L1 引擎、L2 引擎和不推进 tick 的 L2 边界注入开启／封口校验失败，检查失败前后及成功发布后的旧状态；现有观察隔离测试也继续执行。

在高负载补测 tick 1576 的状态夹具上，包含开启轮次、12 个空动作包及封口的流程顺序执行各 5 次：优化前平均 196.89 ms，优化后平均 178.21 ms，完整状态和回执的哈希一致。该夹具只用于校验和性能对照，不是迁移或继续旧检查点。实际标准出生开局的 100 个 tick 在优化前后逐项比较完整状态、公开引用、12 席观察哈希、输入、事件和终局标志，全部一致。测量受环境负载影响，不应当作整局加速比；对照结果保留在 `artifacts/l2-round-comparison/`。

全项目检查通过 326 项测试；独立 wheel 在仓库外通过 14 项 L1 世界和 L2 边界隔离测试。wheel SHA-256 为 `bfbcfa847703754c34352cc01d3a5cfa3c619164ef3ef155117601321ec4efd0`，包代码 SHA-256 为 `23ccd17376c50ed7924d775e15277d1876914ee9bd7af0cd0f8c82ad52d17fc2`，安装包和环境保留在 `artifacts/l2-round-performance/`。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-round-benchmark.py \
  --checkpoint artifacts/l2-high-work-probe-v2/checkpoint.json \
  --output artifacts/l2-round-comparison/repeat.json --iterations 5
```

正式容量和完整标准局仍待验证；旧记录仍需使用与其匹配的 wheel 恢复和重放。
