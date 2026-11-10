# L2 回放导出内存优化

Runner 导出回放时使用内部只读记录视图，并将 JSON 逐段写入临时文件，写完后才原子发布目录；不再先深复制整份轨迹并构造完整 JSON 字符串。公开 `trace()` 仍返回独立副本。写入或序列化失败会清理临时目录，已存在的目标仍不覆盖。

测试比较流式文件与原先的规范化编码，字节完全一致；从文件读取后的记录与独立 `trace()` 一致，且输入重放通过。损坏记录触发序列化异常时没有留下半成品目录。标准出生开局 100 tick 的世界状态、公开引用、观察、输入回执、事件及终局标志与上一版本一致。

在一次真实 50 tick 临时短局上，回放文件为 1,947,000 字节，导出文件与原先完整编码的 SHA-256 一致，50 tick 从起点重放通过。`tracemalloc` 测得导出期间的 Python 分配峰值由 8,673,535 字节降至 815,921 字节，耗时分别为 0.166 秒和 0.222 秒。它们不是进程 RSS，也不是长局总内存；本次只测一次，受并发负载影响。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-trace-export-benchmark.py \
  --limits examples/l2-temporary-limits-high-work.json --ticks 50 \
  --output artifacts/l2-trace-streaming/repeat.json
```

Runner 仍在内存中持有轮次、帧和索引快照，读取与验证仍加载完整记录；此改动没有实现记录总量限额或磁盘流式重放。正式容量、完整标准局和标准矩阵验收仍未完成。

全项目检查通过 393 项测试；独立 Python 3.12.14 wheel 环境在仓库外通过 47 项回放导出、Runner、训练编码、PPO 和查看器测试。wheel SHA-256 为 `82b0f3fb34391b190b534669a69eebd759f5b0ed83fe624ade562404df0df835`，包代码 SHA-256 为 `07b9ee17289b429a3a27f4bfe28812e692c6a696bc1b2e928b1e68b4d1a78375`。
