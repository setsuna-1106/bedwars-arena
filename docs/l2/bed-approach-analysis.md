# L2 首局攻床路径抽查

首个标准局没有 `break_bed` 请求。为检查这一现象，使用已经[从零重放并审计](first-standard-result.md)的旧版 `1.0` 记录，在 tick 0–11500 每隔 500 tick 选取一个完整边界，共 24 个样本。使用原冻结运行时恢复每个边界，在副本中开启原轮次，不提交动作或推进世界；重新生成的 24 × 12 份玩家观察哈希全部与原记录一致。读取前后核对的 trace SHA-256 均为 `c5da4e296efc1b7cd9b08af2911c42884d95083bfce09f90c8109dbf35c9c6ea`。

下表统计各队攻床脚本在**抽样时刻**的情况。目标为该脚本按公开队伍床状态与方向选择的敌床；距离为玩家中心到床格中心的水平距离。可见敌人按该玩家的获准团队观察统计，攻击范围同时使用该观察中的距离与视线；这是脚本的局部条件，不额外推断最终伤害或胜负。

| 攻床者 | 存活样本 | 样本中距目标最近的 tick／方块 | 有可见敌人的样本 | 有敌人在攻击范围内的样本 |
| --- | ---: | --- | ---: | ---: |
| red_3 | 22 | 4500／9.796 | 13 | 0 |
| blue_3 | 21 | 5500／9.999 | 16 | 1 |
| green_3 | 19 | 11500／17.739 | 11 | 1 |
| yellow_3 | 23 | 10000／19.121 | 12 | 1 |

例如 tick 4500 的 `red_3` 有 11 HP，距目标蓝床约 9.796 方块；其授权观察包含三名蓝队玩家，红方玩家中心距最近敌人的身体 AABB 约 4.127 方块，且不在该时刻的攻击范围内。tick 5500 的 `blue_3` 有 4 HP，距目标绿床约 9.999 方块，观察中有一名绿队玩家处于攻击范围。距离敌人的数值是攻方中心到敌方身体 AABB 的距离，与上表的床心距离口径不同。

这 85 个存活样本中，52 个样本有可见敌人，3 个样本有敌人在攻击范围内。500 tick 采样会漏掉其间的所有位置与战斗，上表**不是全程最近距离**；不能由此认定敌人阻挡是没有攻床的唯一原因，也不能用它证明 `1.1` 版脚本的完整标准局表现。首局全部轮次没有攻床请求来自完整 trace 的另一项扫描，而非上述位置抽样。

[探针](../../examples/l2-bed-approach-probe.py)只向每次计算传入该玩家的获准观察，并检查输入 trace 哈希、运行时、规则、脚本身份、seed、赛程与对应观察哈希。输出 `artifacts/l2-bed-approach-probe-v1/result-v5.json` 的 SHA-256 为 `9a07b8792386c4e955812e7a91ed7b9cae34408cdd7997cd869cca38a8372095`。汇总文件合并了四名玩家各自的观察，仅供内部诊断，不应作为任何单个策略的观察输入。

在首局原冻结环境中可重复运行：

```sh
OPENBLAS_NUM_THREADS=1 artifacts/l2-formal-capacity-v2/isolated/bin/python \
  examples/l2-bed-approach-probe.py artifacts/l2-standard-first-formal-resume-t9000-v1/trace/trace.json \
  --audit artifacts/l2-standard-first-formal-resume-t9000-v1-audit.json \
  --metadata artifacts/l2-standard-first-formal-resume-t9000-v1/metadata.json \
  --ticks 0 500 1000 1500 2000 2500 3000 3500 4000 4500 5000 5500 \
          6000 6500 7000 7500 8000 8500 9000 9500 10000 10500 11000 11500 \
  --output artifacts/l2-bed-approach-probe-v1/repeat.json
```

原环境和当前候选 wheel 环境分别通过 3 项测试，覆盖真实短记录的边界／观察恢复、缺失索引、错误审计及分块 UTF-8 读取；另用首局实际数据检查了错误 trace 哈希、运行时、终局、脚本身份、seed、索引与观察哈希均被拒绝，记录在 `artifacts/l2-bed-approach-probe-v1/guard-check.log`。抽查不启动新标准局，也不计入 24 局矩阵。
