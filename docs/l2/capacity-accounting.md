# L2 容量计数与字节采样

内部 `measure_l2_capacity` 接收可信的完整对局快照，分别统计待执行任务、意图、外部请求、已见消息、请求记录、轮次历史、动作结局、包错误、取消标记、诊断、各类实体和各队公开引用；同时按玩家区分待发布反馈数量与已保留的反馈历史。它是只读测量，不验证快照真实性，也不恢复或迁移旧记录；这些全知计数不能交给策略作为观察。

字节使用排序键、紧凑分隔符、非 ASCII 原文的规范化 UTF-8 JSON；快照、各 execution 集合、各队公开引用和 Runner 的轮次／帧／外部输入／索引快照集合分别计数。不同集合可能重叠，不能相加当作总内存；记录集合字节也不等于最终 trace 或进程 RSS。逐玩家反馈与记录输入字节的后续补充见 [字节口径](capacity-bytes.md)；视野／碰撞工作量和最终 trace 的正式限额仍需单独实现和验证。

性能探针可以显式启用 `--measure-capacity`；它只在采样边界统计，会增加运行开销，也可能错过瞬时结构峰值。`--measure-work` 另行记录每个成功完成 tick 的引擎工作计数：

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-performance-probe.py \
  --scenario opening --wall-seconds 3 --sample-every 2 --measure-work --measure-capacity \
  --output artifacts/l2-capacity-probe-repeat
```

一次 3 秒普通开局短测在 tick 20 停止监测，未终局、未截断、无故障；最后快照为 216959 字节，20 条轮次记录编码为 79528 字节，20 个成功 tick 的工作计数峰值为 257。它不是完整对局或正式容量验收。可对已保存检查点仅作结构计数，例如：

```sh
venv/bin/python examples/l2-capacity-report.py \
  --checkpoint artifacts/l2-high-work-probe-v2/checkpoint.json \
  --output artifacts/l2-capacity-accounting/repeat.json
```

该历史检查点 tick 1576 的快照为 1285445 字节，已见消息 1716 条、请求记录 577 条、动作结局 362 条、地面实体 341 个；报告保留在 `artifacts/l2-capacity-accounting/high-load-report.json`。其运行环境与当前版本不同，上述命令只计算文件内容，不解除版本校验。探针带／不带采样的短轨迹以及重构前后的 100 tick 状态、观察、输入、事件和结果标志均一致。

独立 Python 3.12.14 wheel 环境在仓库外通过 6 项容量计数和探针测试，并将上述 20 tick 短测检查点恢复、推进到 tick 21。wheel SHA-256 为 `9a4a7abfa9ce339605efc63788863738ccd46218d2a5f4f9799a84289f8bec59`，包代码 SHA-256 为 `13fe75983ebea28efc6670f99c2375b12f6a303da2e29a8360e4273f31bf92e3`；wheel 与环境保留在 `artifacts/l2-capacity-accounting/`。

后续修正让记录集合的字节计算使用与 trace 一致的 JSON 编码，允许记录本身包含超出世界状态安全整数范围的诊断值。全项目检查通过 340 项测试；更新后的独立 wheel 在仓库外再次通过 6 项计数和探针测试，并在 3 秒临时短测中推进到 tick 17；该局未终局或截断，检查点恢复后推进到 tick 18。新 wheel SHA-256 为 `e624390786463a1ce8b3000a82484d8c3347c11659dad236aa4bec51811c56e4`，包代码 SHA-256 为 `344c2f2062d543781abd90c96e81e9f7be176cabd9fcf417b9393957bb73db9b`，安装包、环境和短测分别位于同目录下的 `wheel-v2/`、`venv-v2/`、`probe-v2/`。
