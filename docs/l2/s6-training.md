# L2 F8：共享参数 PPO 最小闭环

2026-11-23 07:38：包含整轮采集故障修复和候选攻床策略的 wheel 已在独立临时环境完成两轮各 6 样本的更新、恢复、继续更新和冻结评估，两条 2 tick 截断训练记录从零重放通过；[训练报告](../../artifacts/l2-fixed-candidate-training-20261123-v1/report.json) SHA-256 `45b7c7dc3908a4af99f183b4d30fd184cbf78f05305dcee89695769d9f1a2f4c`，[环境记录](../../artifacts/l2-fixed-candidate-training-setup-20261123-v1/report.json) SHA-256 `e552679c1bb68811be07aaa89540f88a51acc925b82e9d5e74b61b179ead552d`。NumPy 从本机离线复制，使用相同系统 Python；短训练不证明强度或标准矩阵结果。

> 阶段历史记录；后续实现与当前验收状态见[进度汇总](current-status.md)。

2026-11-22 12:11 在当前源码构建的候选 wheel 独立环境中，使用临时容量和 2 tick 截断重新完成两轮各 **6 样本**的训练、保存／恢复、更新及冻结评估，两条训练记录均从零重放，未发生策略备用动作；[报告](../../artifacts/l2-standard-resume-candidate-20261122-v1/report.json)记录模型衔接和哈希。NumPy 从本机缓存离线复制安装，候选不是最终发行包；短测不计入标准矩阵或证明策略强度。详见[入口与运行时准备](pc-final-entry-readiness.md)。

L2 训练使用一队三个独立席位会话共享同一版本的 PPO 参数，对抗另外三队固定的建设／防守／攻床脚本。策略和值函数均是单帧线性前馈模型，只读各席位的授权观察；局内冻结模型，更新只发生在完整 episode 之后。等待复活不是终局，已淘汰席位仍接收最后的队伍奖励。自然终局使用 `+1/−1/0`，截断以授权终局观察估计 bootstrap；同 tick 自然终局和截断以自然终局处理。没有增加过程奖励。

编码版本 `l2-ppo-observation-v1` 使用 6359 维：24×24×10 可见地图通道、最多 12 名已授权玩家、四队公开状态、最多 16 个可见对象和局面特征。未知格不会填成可见空地；隐藏敌人、对方背包、陷阱、箱内物品和内部实例 ID 不输入网络。动作版本 `l2-ppo-discrete-v1` 有 233 个离散选择，覆盖移动／转向、切手、攻击、射箭、药水、目标床、可见方块、放置、购买／升级／陷阱、丢弃和箱子转移。一次决策最多提交一个行为及必要转向；拆块只枚举最多 16 个最近的可见公开引用，因此这是一组明确受限的基线动作空间，不宣称覆盖所有目标或具备竞技能力。mask 只按玩家已知信息筛选，实际资格仍由引擎复核。

模型采用 NumPy float64 的线性 actor（6359×233）和 value，Adam 与 clipped PPO；默认学习率 0.0003、clip 0.2、每 tick gamma 0.995、lambda 0.95，默认每次更新 4 个 epoch。每个席位使用独立 RNG；出现 Runner 备用动作时，整个受影响席位的 episode 不作为 PPO 采样。训练检查点在更新边界保存模型、优化器、随机状态、配置、容量、定义和代码／环境哈希，拒绝 L1 模型、不兼容版本和损坏文件。实时 Runner 恢复另需席位会话及其随机状态；不把输入重放等同策略续接。

下面的短命令使用明确的临时容量、2 tick 截断、1 个 epoch 和 1 场冻结评估；它不改变标准局的 20000 tick 外部上限。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/bedwars-arena train-l2 \
  --output artifacts/l2-ppo-repeat --limits examples/l2-temporary-limits.json \
  --episode-limit 2 --updates 1 --episodes-per-update 1 --epochs 1 \
  --minibatch-size 6 --eval-games 1 --json
```

本机首次验收三席各决策两次，共采集 6 条样本，0 次备用动作，完成一次更新；参数哈希由 `1c581b3d5a51…` 变为 `c73c35f315a8…`，冻结评估 1 局在第 2 tick 截断。保存后从检查点恢复，再采集 6 条并完成第二次更新，参数变为 `aa7a9b7bc7ea…`，再次冻结评估同样截断且不修改权重。仓库外独立 wheel 环境的记录位于 `artifacts/l2-ppo-smoke-v2/` 与 `artifacts/l2-ppo-resume-v2/`，包含内部对局 trace、仅授权特征的 rollout 和完整检查点，首次训练记录也已逐 tick 重放。这是工程闭环证据，不是策略胜率或变强证据。

自动测试覆盖隐藏世界差异不改变输入／mask、各动作族的请求格式与真实购买／箱转移、终局与截断的目标、淘汰席位的延后队伍奖励、备用动作排除、中途会话恢复、检查点损坏／L1 不兼容拒绝以及恢复后继续更新和冻结评估。全项目 `scripts/check.py` 通过 313 项测试；独立 Python 3.12.14、NumPy 2.3.5 wheel 环境通过 11 项训练与编码测试。wheel SHA-256 为 `b60a63f9081cc3037a18c6c8ad3d06001f7e656c4f03a8f000a2a71df89e727e`，包代码 SHA-256 为 `9d848557e9c190a59cf4502aa361b3b2fe5747eec1c42e42cc9ca292f67216b1`，包及环境保留在 `artifacts/l2-s6-ppo-final/`。正式容量、长局表现、标准 24 局矩阵及更大训练预算仍需另行验证；`validate-l2` 保持正式完整对局不可用。

## 当前候选运行时复核

使用当前候选代码 SHA-256 `43fe6bc161fe0bbaed7381fe3d3e02a4e5d7334d96a401c188f9c289a06694c2`、Python 3.12.14／NumPy 2.3.5 和 `1.1` 版固定脚本，在明确的临时容量下重新执行上述 2 tick 最小闭环。首次采集 6 条、0 次策略备用动作，参数从 `1c581b3d5a51…` 更新为 `c73c35f315a8…`；从该检查点恢复后再次采集 6 条并更新到 `aa7a9b7bc7ea…`。两次冻结评估均为 2 tick 截断，且未改变训练参数；两条训练对局记录分别从 tick 0 重放，均核对了全部 2 tick。

结果与检查点分别保存在 `artifacts/l2-current-ppo-smoke-v1/` 和 `artifacts/l2-current-ppo-resume-v1/`。独立安装的候选 wheel 环境中，训练、编码与终局脚本相关 17 项测试通过。这些短局使用临时容量、不是 24 局标准矩阵，也不证明模型胜率或强度；更大训练量与墙钟预算仍须另行确定。

## 状态校验优化后的复核

在代码 SHA-256 `36e435a628167b18ad9492bb023fa29bf61afbb9636b8ae9ada2559bd3395ef3` 的独立 wheel 环境重新运行同一临时容量、2 tick 截断的最小训练及检查点恢复。首次和恢复后分别采集 6 条样本，均无策略备用动作；参数依次由 `1c581b3d5a51…` 更新为 `c73c35f315a8…` 和 `aa7a9b7bc7ea…`。两次冻结评估均在 tick 2 截断、未产生备用动作，评估使用的模型哈希与对应更新后的模型一致；两条训练记录都从 tick 0 完整重放。

记录保存在 `artifacts/l2-json-ppo-smoke-v1/` 和 `artifacts/l2-json-ppo-resume-v1/`。这些测试复核训练工程闭环，不计入标准矩阵，也不证明策略强度。

## 建设脚本更新后的复核

建设者升级到 `1.2` 后，以代码 SHA-256 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1` 的独立 wheel 再次执行临时容量下的两次 2 tick 训练／恢复。首次和恢复后各取得 6 条样本、0 次备用动作，模型从 `1c581b3d5a51…` 依次更新为 `c73c35f315a8…`、`aa7a9b7bc7ea…`；两次冻结评估均截断，评估模型与对应更新结果一致且无备用动作。两条训练记录均从 tick 0 完整重放。

结果保存在 `artifacts/l2-builder-ppo-smoke-v1/` 和 `artifacts/l2-builder-ppo-resume-v1/`。短局不计入标准矩阵，不代表新版对手的完整标准局表现或 PPO 强度。

## 源码诊断入口集成后的复核

2026-11-20 将短诊断入口合入源码后，包代码指纹变为 `bd699cc3f94ae2d36ebb3969a543a3de2eda3dc2b28fd84d453f216962d4c4f3`；在途矩阵仍用旧的独立安装。从当前源码包在仓库外重建并安装 wheel，使用临时容量和 2 tick 截断，再次完成采样、更新、保存、恢复、继续更新和冻结评估。两轮各取得 6 条样本，无备用动作；模型在两次更新中均变化，冻结评估不修改模型，两条训练记录均从 tick 0 完整重放。NumPy 2.3.5 通过符号链接复用现有环境中的依赖，包本身安装在独立虚拟环境；这不是干净安装所有依赖的验证，也不证明策略强度。

记录、模型和[检查报告](../../artifacts/l2-pc-integrated-entry-20261120-v1/report.json)保留在 `artifacts/l2-pc-integrated-entry-20261120-v1/`，报告 SHA-256 `b0ce81fd7ba5790a9fe288846c95f0f1c4057c6e22fb2005750f750bbbeca982`。最终发行和标准矩阵仍须各自验收。
