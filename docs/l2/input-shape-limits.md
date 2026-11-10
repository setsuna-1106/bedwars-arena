# L2 输入形状限额：受控测试版

执行限额 schema 8 继承 schema 7，新增显式 `input_shape_limits`，仍只支持 `purpose: temporary_test`。它分别限制单包原始子请求数、payload 中容器的最大嵌套深度、单个容器的最大元素数、payload 键和值中单个字符串的 UTF-8 字节数，以及单个完整子请求的规范化 JSON UTF-8 字节数。payload 根对象深度为 1；对象元素按键值对计，数组按元素计。原有每玩家单包字节限额仍独立生效。

单包原始条目数超限在去重和通道冲突检查之前按整包格式错误拒绝，包含重复条目；单项 payload 或子请求字节超限只拒绝该项，使用公开 `MALFORMED` 原因，同包其他独立合法请求以及其他玩家的包继续处理。可识别请求的内容和结果仍进入去重历史；同 ID 同内容的重试返回已有结果，异内容仍按冲突处理。Runner 继续记录原始包及其回执，配置太小以致备用包也不合法时不能封口并会报告故障。

恢复时重新检查非拒绝的已接受请求是否符合当前形状限额；不可变指纹的形状元数据使用有上限的进程内缓存，但每次仍按当前配置重新比较。单包原始数量不是世界请求历史可重建的信息，完整输入记录仍在 Runner 中。测试覆盖 UTF-8 字节临界值、嵌套深度、单项失败与合法兄弟请求、跨玩家隔离、重复请求、篡改快照拒绝及宽松 schema 7/8 的观察和重放一致。

使用 [schema 8 临时配置](../../examples/l2-temporary-limits-v8.json) 并行各监测约 20 秒，标准开局到 tick 118、高负载预置到 tick 51，均无故障、未终局或截断；旧 schema 1 的 100 tick 标准开局与上一版本逐帧一致。这些临时数值不是正式配置，单包限制也不能限制同轮额外迟到／重试包、整轮累计输入或完整回放记录；这些边界和正式长局验收仍待完成。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-performance-probe.py \
  --scenario opening --wall-seconds 20 --limits examples/l2-temporary-limits-v8.json \
  --measure-work --measure-world-geometry --measure-observation-geometry \
  --output artifacts/l2-input-shape-repeat
```

两组检查点在独立安装环境重放完整前缀后分别恢复至 tick 119 和 52；全项目检查通过 429 项测试，独立 Python 3.12.14 wheel 环境通过 54 项输入限额、缓存、L1 动作和 Runner 测试。wheel SHA-256 为 `e89a431fa839c784426f8c77720ebdbec782a3acd11e89b8870f11201c8721af`，包代码 SHA-256 为 `41c67640eed125aa78bdc7d3c3e551f5870fd33c486c188692ca56c88d313c36`。
