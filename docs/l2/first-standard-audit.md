# L2 单局标准试验结果审计

[单局审计工具](../../examples/l2-standard-trial-report.py) 读取已经完成并由驱动重放的试验，检查运行时、正式容量、规则定义、脚本身份、标准初始边界、终局及从零重放计数；分别汇总玩家归属破床、事件种类、策略决策／启动／结束故障和替换包。它不启动对局，也不将单局计作 24 局矩阵中的案例。

试验完成后须使用该记录的原环境，输出到新文件。例如当前首局完成后可运行：

```sh
OPENBLAS_NUM_THREADS=1 artifacts/l2-formal-capacity-v2/isolated/bin/python \
  examples/l2-standard-trial-report.py artifacts/l2-standard-first-formal-resume-t9000-v1 \
  --output artifacts/l2-standard-first-formal-resume-t9000-v1-audit.json
```

工具只接受已写出 `record_verified` 的记录；进行中的检查点不能冒充结果。短诊断会标明截断，不能通过标准局验收。事件和策略统计来自实际记录，报告同时测量终局边界的容量用量和 trace 文件大小，不把文件大小当作进程内存。`world_seconds` 是对局推进耗时，`export_and_replay_seconds` 包括记录导出和驱动从零重放。若记录由检查点续接，`world_seconds` 只计本次输出目录开始后的推进，不含先前尝试及续接前的重建耗时，`resume_from` 会列出来源。

后续版本的试验驱动在重放期间按 `--progress-every` 写出 `replaying`：`tick` 仍是已结束的对局边界，`replay_tick` 是已通过逐帧比较的时刻，`replay_checked_ticks` 是本次重放已检查的帧数。它们只表示帧级进度；即使到达最后一帧，最终边界、摘要及文件哈希也须检查完成并写出 `record_verified` 才算通过。恢复检查点前的前缀校验仍不输出该进度；首局的冻结旧驱动也没有这些字段。

首局使用的旧驱动保存了从零重放结果，但没有在摘要中绑定 trace 文件哈希。默认审计因此明确标记 `legacy-driver-replay-without-bound-hash`，并计算审计时文件的哈希；这个哈希只能标识当时文件，不能反证它与驱动重放时的文件逐字节相同。需要再次独立验证当前文件时，可加 `--full-replay`，工具在重放前后核对当前哈希；完整重放可能耗时很长。较新的驱动会保存重放前后的 trace 哈希，默认审计核对该哈希。哈希只是本地一致性证据，不是防篡改签名。

该工具已使用当前开发环境的短记录及首局冻结环境的 3 tick 诊断测试；诊断局在 tick 3 外部截断并独立重放，不是标准局或自然胜负。测试覆盖缺少完成标记、种子不符、事件统计不符、哈希不符、旧版哈希限制及独立重放。[首局](first-standard-result.md)已经完成并使用原环境审计；24 局矩阵预算仍待确定。
