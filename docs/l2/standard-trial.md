# L2 标准局试跑驱动

[试跑脚本](../../examples/l2-standard-trial.py) 固定四队十二席的脚本组合，默认从标准新局出发，episode 上限 20000 tick，正常赛程仍在 tick 18000 Game End。记录包含定义及运行时、脚本身份、输入／观察哈希、事件、周期快照和结果；对局结束或引擎故障后从起始边界完整重放，分别报告自然结果、截断、故障、策略故障和重放情况。

进度写入 `progress.jsonl`；运行中的健康完整边界按配置周期原子更新 `checkpoint.json`，其中包含策略会话和记录。使用 `--resume` 时，先核对代码与定义，再重放已记录前缀，恢复到隔离的策略会话，并写入新的输出目录。进程中断可能发生在两个检查点之间，只能从最后保存并通过校验的检查点续接。标准局 trace 包含全知状态，仅作内部诊断。

正式版本化容量现已登记，范围与已测限制见[正式容量 v1](formal-capacity-v1.md)。驱动仍拒绝使用 `temporary_test` 容量启动达到 Game End 的标准长度；首个完整标准新局的结果须以其运行与重放记录为准。以下仅为 3 tick 诊断，`--stop-after` 是监测停止，保存活动检查点，不把对局记作自然结束或截断：

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-standard-trial.py \
  --limits examples/l2-temporary-limits-high-work.json --episode-limit 3 \
  --stop-after 1 --output artifacts/l2-trial-short-first
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-standard-trial.py \
  --limits examples/l2-temporary-limits-high-work.json --episode-limit 3 \
  --resume artifacts/l2-trial-short-first/checkpoint.json --output artifacts/l2-trial-short-resumed
```

短程测试对照了停止／恢复与不中断运行的完整 trace，并确认临时配置不能启动标准长度、工作预算故障可以保存和复现。全项目检查通过 329 项测试；独立 Python 3.12.14 wheel 环境在仓库外通过这 3 项驱动测试，安装包及环境见 `artifacts/l2-round-performance/`。该诊断不代表标准局已完成；24 局矩阵的总墙钟预算和分批方式仍需在首局证据后确定。

驱动支持为指定队伍按席位循环配置三类脚本，恢复时同时核对角色与队内建设者的会话绑定；[标准矩阵准备](standard-matrix-preparation.md)记录候选配置和单局运行方法，不预先执行批量验收。
