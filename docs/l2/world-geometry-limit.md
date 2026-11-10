# L2 世界推进几何工作量：受控测试版

执行限额 schema 5 继承 schema 4，新增显式 `geometry_work_per_tick`，仍只支持 `purpose: temporary_test`。每次世界推进使用独立计数器；成功后清除作用域，超限在正在执行的阶段抛出引擎故障，保留最后发布的完整边界。计数器不进入策略观察，也不影响下一 tick 或其他世界；现有 `work_items_per_tick` 继续独立生效。

当前计数涵盖世界推进中地形读取、地形校验及索引、支撑单元和路径、障碍构建及候选、视线、地图边界碰撞、箭与玩家候选，以及相关状态校验。`L2Visibility` 若被世界处理器调用，其视野候选也计入。遍历按实际取出的候选计数；必须完整生成或排序的集合按参与元素数量计工作单位，不将其解释为 CPU 指令或排序比较次数。计数在对应工作前检查，异常批次不发布。探针可用 `--measure-world-geometry` 读取引擎已完成 tick 的计数，分类峰值不一定发生在同一 tick。

专项测试核对已知几何操作计数和嵌套作用域、单 tick 恰好达到与低于需求的临界值、四种 L2 阶段引擎的故障停止，以及从封口边界输入重放故障。宽松 schema 4/5 的状态、观察、回执和事实一致；旧 schema 1 的 100 tick 标准开局也与上一版本逐帧一致。原有 L1 运动测试继续通过。

使用 [schema 5 临时配置](../../examples/l2-temporary-limits-v5.json) 并行各监测约 20 秒，标准开局完成 135 tick、高负载预置完成 55 tick，均无故障、未终局或截断；已完成 tick 的几何工作量峰值分别为 132,978 和 261,981。两组与其他测试并行，仪器也增加开销，不能用于推算正式吞吐量或选择正式上限。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-performance-probe.py \
  --scenario opening --wall-seconds 20 --limits examples/l2-temporary-limits-v5.json \
  --measure-work --measure-world-geometry --output artifacts/l2-world-geometry-repeat
```

这只约束 `world.step` 内已接入的几何路径；开轮和玩家观察计算、部分处理器的直接几何循环以及所有编码／记录工作尚不在此计数器内，不能把它当作完整每 tick 工作上界。正式容量、完整标准局和 24 局矩阵仍未验收。

两组检查点在独立安装环境中重放完整前缀后，分别恢复至 tick 136 和 56；全项目检查通过 410 项测试，独立 Python 3.12.14 wheel 环境通过 59 项几何、探针、L1 运动、弓箭、TNT 和可见性测试。wheel SHA-256 为 `ac0c5335bd400d748c055ee48baae604cce6dce860703fb85026b23bd10510f6`，包代码 SHA-256 为 `e8190ffe3b17ae78d37edae1d1ce1cda841360ab9340831512cc0c3c428aeefc`。
