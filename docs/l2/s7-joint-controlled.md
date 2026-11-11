# L2 S7 四队受控联调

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
