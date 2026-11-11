# L2 公开引用几何工作量：受控测试版

[schema 18 临时配置](../../examples/l2-temporary-limits-v18.json) 显式选择 `geometry_accounting_revision: 2`。该版本将公开引用的序列生成、序列值核对、实例校验和查找候选，以及拆块时定位目标的地形候选，加入相应几何工作计数。候选在实际检查前计数；建造动作仍按当前可见性、距离和目标实例重新校验，不因为引用曾经可见就获得操作权限。

对局边界推进时，公开引用绑定和随后引擎推进共用一个 tick 几何计数器；作用域嵌套不会重置预算。观察帧使用独立的整轮观察预算。任一阶段超限均停止并保留最后完整边界；专项测试分别在绑定、观察帧和目标地形扫描中触发超限，从记录复现故障，并验证共享与独立作用域。schema 1–17 保持原有计数口径，公开引用序列、授权观察与错误反馈语义不变。

普通开局与高负载预置并行各监测约 10 秒，分别推进到 tick 56 和 25，均无故障、未终局或截断；高负载中每 tick 引用绑定计数达到 176 条实例校验，每轮观察中引用序列／实例校验各达到 352 次。独立安装环境重放两个检查点前缀后分别恢复至 tick 57 和 26。上述短测不用于推定正式容量或吞吐量。

以同一种子运行 schema 17 和 18 各 100 tick，比较状态哈希时仅将不同的执行配置归一化；状态其余部分、队伍公开引用、12 席观察哈希、输入回执、事件和终局标记逐帧一致。旧 schema 1 的 100 tick 基线也与上一版本逐帧一致。脚本可显式记录配置差异：

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-boundary-benchmark.py \
  --limits examples/l2-temporary-limits-v18.json --normalize-limits --ticks 100 \
  --output artifacts/l2-reference-geometry/repeat.json
```

独立 Python 3.12.14 wheel 环境在仓库外通过 70 项工作量、建造、可见性和 Runner 探针测试。wheel SHA-256 为 `da285e3a6f9a6a909ef7ebebcd1d24e5a979644c3566d3b36ad2ece893536f48`，包代码 SHA-256 为 `905bd3cb3a130b7517e54c590079597a654b57d09e68ab6978bc46f70d8ac70c`，安装包和记录保留在 `artifacts/l2-reference-geometry/`。

全项目 `scripts/check.py` 通过 524 项测试，并完成语法、元数据、JSON、本地链接、安装后 CLI 及 L1/L2 定义检查。

此计数只覆盖明确接入的路径；辅助 `resolve_target` 的独立调用、部分处理器直接循环及编码／复制工作尚未统一计入每 tick 工作量。临时上限和短测峰值不能视为正式容量；完整标准局和 24 局矩阵仍未完成。
