# L2 授权观察几何工作量：受控测试版

执行限额 schema 6 继承 schema 5，新增显式 `observation_geometry_work_per_round`，仍只支持 `purpose: temporary_test`。开轮时从同一个完整世界边界构造四队公开引用，并一次性生成十二席各自获准的观察；可见单元、实体、视线、玩家候选、商店距离和相关状态校验计入本轮独立计数器。每次 `observe` 返回该玩家观察的独立副本，重复读取不重复消耗预算，也不能修改其他席位的结果。终局／截断观察使用同样方法但关闭动作。

开轮计算超限时，在接受任何策略动作之前停止引擎、保留原完整边界，并可从记录重放故障。封口快照恢复时重新构造同一共同观察帧，不保存计数器或策略不可见的跨局状态。测试在已有公开引用和新生成终局引用两种情景下，对照限额恰好达到需求的恢复；同时检查 schema 5 延迟观察与 schema 6 提前观察逐席一致、返回值隔离、旧 schema 保持原有行为。运行中会同时持有缓存帧和 Runner 取得的观察副本，这一开销尚未纳入正式内存容量。

使用 [schema 6 临时配置](../../examples/l2-temporary-limits-v6.json) 并行各监测约 20 秒，标准开局完成 117 tick、高负载预置完成 50 tick，均无故障、未终局或截断；成功开轮的观察几何工作量峰值分别为 66,987 和 77,941，同期世界推进几何峰值分别为 132,978 和 261,981。仪器和并行测试影响耗时，各项峰值也不一定来自同一轮，不作为正式配置上限。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-performance-probe.py \
  --scenario opening --wall-seconds 20 --limits examples/l2-temporary-limits-v6.json \
  --measure-work --measure-world-geometry --measure-observation-geometry \
  --output artifacts/l2-observation-geometry-repeat
```

该限制覆盖常规开轮与终局帧的已接入几何工作，不覆盖辅助目标解析、所有直接几何循环、回放编码和记录总量；仍须补齐这些边界并形成有依据的正式容量配置，才能启动完整标准局。

两组检查点在独立安装环境重放完整前缀后分别恢复至 tick 118 和 51；全项目检查通过 417 项测试，独立 Python 3.12.14 wheel 环境通过 63 项观察几何、世界几何、探针、Runner、可见性和训练编码测试。旧 schema 1 的 100 tick 标准开局与上一版本逐帧一致。wheel SHA-256 为 `275b5de41b5994987a4715fa28466d33c1bedb7711d1716a313f6ad171c3b5df`，包代码 SHA-256 为 `13a97e83c803168b95a071161444671c48f9dd3406aaa06a33ad4623067e49b7`。
