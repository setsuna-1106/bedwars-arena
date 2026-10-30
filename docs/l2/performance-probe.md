# L2 临时性能探针

`examples/l2-performance-suite.py` 按 0027 的首轮 30 分钟计划，依次为标准出生开局和高负载预置各分配 900 秒监测窗口。两场均使用显式 `temporary_test` 容量、20000 tick 外部 episode 上限和同一固定脚本组；监测窗口到期只停止测量并保存中途检查点，不将对局记作截断、平局或自然结果。准备、最后一个 tick 和保存检查点可能使总墙钟时间略超计划。

高负载预置包含 12 名玩家、12 支箭、8 个 TNT 和 24 份铁资源，属于可复现压力场景，不是标准开局。探针记录阶段调用耗时、周期采样的任务／实体／消息／请求／公开引用数量、快照字节数和进程峰值 RSS；这些口径与 [容量规格](execution-limits-spec.md) 中需要的正式边界仍有差距。周期采样可能错过结构数量的瞬时峰值。可选 `--measure-work` 逐个成功完成的 tick 记录引擎工作计数及其峰值，发生故障的 tick 不计入；仪器开销和同时运行的其他任务会影响耗时，不能从一次测量反推正式上限。

两个场景各先执行 5 tick 带／不带探针的对照，核对记录完全一致。2 秒短测在中途保存的标准开局和高负载检查点均已在独立 wheel 环境验证可以恢复并继续推进。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-performance-suite.py \
  --output artifacts/l2-performance-repeat --wall-seconds 1800 --measure-work
```

首次测量在标准开局 tick 707 和高负载 tick 155 遇到同一个复活／封口故障，详见 [修复记录](respawn-round-fix.md)，原记录保留在 `artifacts/l2-performance-30min-v1/`。修复后通过匹配源码的独立 wheel 重新运行，记录位于 `artifacts/l2-performance-30min-v2/`：标准开局监测 900 秒后到达 tick 1276，未终局或截断；高负载在推进 tick 1160 时触及原临时工作上限 4096 并明确报告故障，已从 tick 1000 快照重放并复现该故障。这次未启用逐 tick 工作计数。

后续探测可用 `--limits examples/l2-temporary-limits-high-work.json --measure-work` 显式使用 16384 工作项的临时配置，配置随报告保存。两场各执行 5 tick 带／不带仪器的轨迹对照，独立分析器也核对了成功 tick 的计数；该配置只用于继续测量，并非正式容量。正式容量仍需合法边界、逐项故障和高负载验证，24 局正式墙钟预算也未因此自动确定。

在上述临时配置下，高负载补测 `artifacts/l2-high-work-probe-v2/` 的 900 秒监测完成于 tick 1576，无故障，未终局或截断；1576 个已完成 tick 的工作计数峰值为 4980，超过原临时上限 4096。最后一次采样有 341 个地面实体、399 个任务，进程峰值 RSS 约 60.3 MiB；周期采样不保证抓到这些结构的瞬时峰值。监测结束时保存了检查点，不等于完成一局或证明正式容量充足。
