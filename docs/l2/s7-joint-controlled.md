# L2 S7 四队受控联调

2026-11-23 05:19 用当前备选单局的隔离运行时（代码指纹 `052eec5ec4f19d12ae8613d1c3aa16b236ce6eb1243135824984dc4b07728661`）重跑同一 6 tick 预置：**15 项检查通过**，从零重放 6 tick、从 tick 2 后缀重放 4 tick 均通过，无策略故障或备用包。与先前 `e10f8b68…` 候选相比，动作、观察摘要、事实、结果及移除运行时身份后的 tick 0／2／4／6 索引快照一致。[比较报告](../../artifacts/l2-current-candidate-joint-control-20261123-v1/comparison.json) SHA-256 `fee8f4c6300ee2e78cf8b772350b624bc48316cee1336922557c637aa8daa31b`。该预置仍使用受控测试策略并外部截断，不运行实验攻床策略，也不是标准局或公平竞技证据；低优先级耗时约 3.6 秒，与备选重放及完整检查并发，负载影响未隔离。

2026-11-20 在隔离候选 wheel（代码指纹 `e10f8b68d63b7abf5beb172928da7c0d16f2910bd1f82809eb3ca258c21a3926`）中重新运行本场景：15 项检查全部通过，无策略故障或替代包；6 tick 从零重放及从 tick 2 重放后 4 tick 均通过。与下文旧样本相比，动作包、观察哈希、事实及结果一致；对 tick 0、2、4、6 的索引快照只移除各自的运行时身份后，其他字段逐项一致。[比较报告](../../artifacts/l2-experimental-raider-package-20261120-v1/joint-control-comparison.json) SHA-256 `09212c073830aedf468b9b36007b20fd593afd2bb092a1747195bdb2484355a7`，候选记录与摘要在 `artifacts/l2-experimental-raider-package-20261120-v1/joint-controlled/`。

该场景仍使用 12 个受控测试脚本，而非实验攻床策略，6 tick 外部截断；跨版本世界状态仅比较了四个索引边界，不能据此声称完整标准局或所有时刻的状态等价。短场景以低优先级与矩阵重放并发，负载影响未隔离。

[联调脚本](../../examples/l2-joint-controlled.py) 在同一局中连接四队 12 个席位、队伍升级与陷阱预置、生成器计时、队伍箱、工具／补给购买、进行中的床拆除、生命效果、箭和 TNT，并记录各席当时的授权观察。策略只接收各自观察；场景预置了位置、库存、效果和实体，用于机制联调，不是标准新局或公平竞技样本。

本机 `artifacts/l2-joint-controlled-v2/` 使用正式容量和独立 wheel：6 tick 外部截断，未出现世界终局或引擎故障。15 项检查全部通过，包括：

- 队伍升级 1 次、工具／补给购买 2 次、箱子转移 1 次、陷阱触发 1 次、资源生成 1 次；陷阱对入侵者施加疲劳，守方收到匿名报警。
- 带疲劳的拆床动作仍在进行，吸收生命、箭和 TNT 状态有效；Forge 预置下生成器按下一次到期后的新周期续期。本短场景未等到拆床完成或 TNT 引爆。
- 玩家只看到本队升级／陷阱，12 席无策略故障；授权观察与输入等内容从 tick 0 完整重放 6 tick 一致，从 tick 2 快照重放后 4 tick 一致。敌队隐藏信息的配对验证另见[预置说明](team-generator-presets.md)。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-joint-controlled.py \
  --output artifacts/l2-joint-controlled-repeat
```

开发环境和仓库外独立 wheel 环境的联调入口测试均通过，包含已有输出目录不覆盖的检查。样例使用包代码 SHA-256 `f7db4d8f7ede20e4f5c831d46ccb9520a4ec53749f2184f872ed1993730d2cd5`，驱动 SHA-256 `968e2bdd4c84bcfb2609e54b4298824c52bb3c2f492464cd963b9784e4144bdf`。完整标准新局及 24 局矩阵的结果仍须单独记录。
