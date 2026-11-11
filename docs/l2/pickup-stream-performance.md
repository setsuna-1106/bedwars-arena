# L2 地面拾取候选的内存开销

32 阶段仍先按 `(created_at, entity_id)` 固定地面实体顺序，再依 `player_order` 遍历每个实体并逐笔重查、结算。现在只保存已排序的实体 ID，按需生成玩家与实体的候选，不再预先构造完整的玩家×实体列表；每次候选仍在处理前检查既有工作预算。这样不会因为某个物品装不下而跳过后面的物品，也不改变竞争次序。

使用 200 个相互独立的地面实体和 12 名玩家，分别以修改前后的 wheel 在相同临时容量下运行 3 个完整世界 tick；每个 tick 的状态和事实哈希均一致。该场景的 `tracemalloc` 单 tick 峰值都约为 2.11 MB，几乎没有变化；它不包括测量前已存在的世界状态，也不是进程 RSS。

同一预置另单独执行 3 次**合成的无拾取 32 阶段**，每次都检查 2,400 个玩家／实体候选，状态和工作计数一致；该阶段的 `tracemalloc` 峰值分别约为 241,558 和 69,590 字节，启用内存追踪时的耗时均约 0.5 秒。这只衡量一个局部阶段，不能推算完整对局的内存或速度。可使用 [基准脚本](../../examples/l2-pickup-stream-benchmark.py) 复测：

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-pickup-stream-benchmark.py \
  --limits examples/l2-temporary-limits-v18.json --entities 200 --ticks 3 --phase-only \
  --output artifacts/l2-pickup-stream/repeat.json
```

行为测试覆盖十二席竞争、部分容量、先遇到装不下的资源后继续检查其他资源，以及在内部发生转移后耗尽工作预算时保留上一个完整边界并重放故障。标准开局 schema 18 的 100 tick 状态、授权观察、输入、事件和终局标记与优化前逐帧一致。

独立 Python 3.12.14 wheel 环境在仓库外通过 51 项相关测试；使用该包运行的 5 tick 诊断按短外部上限截断，并从 tick 0 完整重放。本机记录保留在 `artifacts/l2-pickup-stream/`。wheel SHA-256 为 `657fb9890d67c24f899e3ecb1160c695b1bfa06295432d9e67e7be386a393757`，包代码 SHA-256 为 `3ef73357a18c6f87c96348093276b8094816f1d6b4ae956a3761e276b592f889`。正式容量和完整标准局仍未验收。

全项目 `scripts/check.py` 通过 526 项测试，并完成语法、元数据、JSON、本地链接、安装后 CLI 及 L1/L2 定义检查。
