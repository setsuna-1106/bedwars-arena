# L2 观察反馈计算优化

同一个不可变观察边界上的 12 名玩家共享事件时间窗口的提取；每名玩家仍只收到自己的命中反馈、同队的匿名陷阱报警以及自己的请求和动作结果。返回的列表和对象独立，修改一名玩家的反馈不会影响另一名玩家。事件历史、去重记录和快照格式均未删减，容量检查仍按玩家执行。

在高负载补测 tick 1576 的状态夹具上，顺序执行各 10 次完整 12 人反馈计算：优化前平均 28.21 ms，优化后平均 2.37 ms；两次反馈的规范化哈希相同。夹具含 1716 条已见消息，只作为经过校验的输入，不是迁移或继续旧局；测量只涵盖反馈计算，不能当作整局加速比。

固定构造的反馈测试覆盖玩家与队伍过滤、隐藏原因归并、已过期反馈、容量限制和结果隔离；真实引擎测试覆盖匿名命中及陷阱报警。标准出生开局的 100 个 tick 在优化前后逐项比较完整状态、公开引用、12 席观察哈希、输入、事件和终局标志，全部一致。对照文件保存在 `artifacts/l2-feedback-comparison/`。

全项目检查通过 325 项测试，独立 wheel 在仓库外通过 11 项反馈和可见性测试。本阶段 wheel SHA-256 为 `0e3802a86eb936722068bb2e701ed121dcbdfce17d296e5341e45f08d8b5f108`，包代码 SHA-256 为 `17de426ba552e2e57aaf0a9093b9396625799ab1e68959c7d4d2cb653b7eedb1`；安装包和独立环境保留在 `artifacts/l2-feedback-performance/`。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-feedback-benchmark.py \
  --checkpoint artifacts/l2-high-work-probe-v2/checkpoint.json \
  --output artifacts/l2-feedback-comparison/repeat.json --iterations 10
```

优化没有改变每次边界仍需检查的历史范围；正式容量、完整标准局和长局性能尚待验证。旧记录仍须在匹配的 wheel 中重放。
