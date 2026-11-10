# L2 完整对局快照限额：受控测试版

执行限额 schema 7 继承 schema 6，新增显式 `match_snapshot_utf8_bytes`，仍仅支持 `purpose: temporary_test`。它限制一次完整对局边界快照的规范化 JSON UTF-8 字节数，包含世界与运行版本、队伍公开引用和 episode 配置。检查借用引擎私有完整边界计算大小，成功后才生成独立副本；超限停止引擎。恢复时也检查输入快照，旧 schema 不隐式增加该限制。

若世界已推进、Runner 在记录新边界时发现快照超限，Runner 保存上一完整边界及已收集输入，标记 `recording` 故障，并保留实际 tick、自然终局与截断标志。验证器可从起点或中途索引重放这些输入、再次推进并复现确定性的快照超限；它会核对故障与实际结果，但不会把未记录的故障 tick 事实宣称为已逐项核对。其他记录阶段故障仍不能自动复现。

测试核对中文快照的准确字节临界值、超限恢复拒绝与状态隔离，覆盖从中途索引复现故障、同 tick 截断，以及受控场景中的自然胜者。宽松 schema 6/7 的状态、观察、回执和事件一致；旧 schema 1 的 100 tick 标准开局与上一版本逐帧一致。

使用 [schema 7 临时配置](../../examples/l2-temporary-limits-v7.json) 并行各监测约 20 秒，标准开局到 tick 116、高负载预置到 tick 50，均无故障、未终局或截断。快照限额仅约束单份完整对局边界，不限制 Runner 累计保存的多份快照、输入或帧，也不限制整个记录文件；状态及单个允许的载荷仍需在内存中存在。因此这不是正式容量或完整标准局验收。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-performance-probe.py \
  --scenario opening --wall-seconds 20 --limits examples/l2-temporary-limits-v7.json \
  --measure-work --measure-world-geometry --measure-observation-geometry \
  --output artifacts/l2-snapshot-limit-repeat
```

两组检查点在独立安装环境重放完整前缀后分别恢复至 tick 117 和 51；全项目检查通过 423 项测试，独立 Python 3.12.14 wheel 环境通过 52 项快照、观察几何、世界几何、Runner 和终局测试。wheel SHA-256 为 `77e8fec7f9df9dfccc64919151be401b2330ed966dfa8e102baf35dc423d5145`，包代码 SHA-256 为 `685d802aacb18cfec9a3d2b952d8ca0988489e3a6839d46189e25966d877ab6a`。
