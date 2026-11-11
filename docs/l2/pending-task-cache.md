# L2 待执行任务校验优化

已见消息的有界缓存现在同时保存不可变定时任务对象；校验待执行队列时仍逐项规范化当前内容，并与已见消息指纹比较，再检查任务顺序、截止时刻、取消状态及生成器、生命、效果和实体的当前关联。任务对象的 payload 读取返回独立副本。超出缓存字符或条数上限的消息仍逐次解析，不删除历史或跳过校验。

专项测试预热缓存后篡改队列内容、数值类型、排列和当前生成器关联，均被拒绝；也验证读取任务 payload 不会修改缓存，长任务仍在缓存外校验。旧 schema 1 的标准开局 100 tick 与上一版本逐帧一致。

在旧高负载 tick 1576 的状态夹具上，显式使用 schema 8 临时限额；夹具包含 399 个待执行任务和 1,716 条已见消息。两次各执行 20 次边界校验，状态哈希一致；去掉首次冷缓存后，平均耗时由 28.46 ms 降至 25.11 ms。该次冷校验的 `tracemalloc` 当前分配由 1,336,434 字节增至 1,608,271 字节，峰值分别为 2,642,230 和 2,665,746 字节；这些数字不包括测量前已有的输入状态，也不是进程 RSS。两次与其他任务并行，仅说明这个夹具和函数，不代表整局加速比。旧检查点只用作状态数据，没有迁移或续跑。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-validation-benchmark.py \
  --checkpoint artifacts/l2-high-work-probe-v2/checkpoint.json \
  --limits examples/l2-temporary-limits-v8.json --iterations 20 --measure-memory \
  --output artifacts/l2-pending-cache-repeat.json
```

schema 8 的标准开局和高负载预置各进行约 10 秒短测，分别推进到 tick 56 和 25，均无故障、未终局或截断；检查点在独立安装环境重放完整前缀后恢复到 tick 57 和 26。独立 Python 3.12.14 wheel 环境通过 34 项任务、消息时间、历史及活跃限额和阶段引擎测试。wheel SHA-256 为 `2a34ab725277b7ad4aadc8a44d15824bb86b01c56969ea28a4ab280afe0dc8a3`，包代码 SHA-256 为 `0e906a19f5e29f44ea937b410e25e9e1f92ab8bfe48e59281c82cad80bc3614b`。正式容量、完整标准局和 24 局矩阵仍未完成。

项目完整检查通过，共 433 项测试。
