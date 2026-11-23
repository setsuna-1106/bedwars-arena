# L2 标准矩阵准备

> 截至 2026-11-23，原矩阵最终审计已完成 **24/24**：20 局平局、4 局淘汰胜利、0 次玩家归属破床，行为目标未达到。单独授权的备选单局已自然终局，完整重放和审计尚在进行；见[执行记录](pc-matrix-execution.md)。以下准备和恢复记录保留各自的历史时点。

> 2026-11-20 11:42：第四批三条中断重放已从零并发恢复，累计仍为 14/24 已审计；现场身份及账本见[暂停前交接](handoff-2026-11-20.md)。

> 2026-11-20 11:39：第四批三条终局重放随 WSL 关停中断，记录和账本已保存、恢复方案已准备；累计仍为 14/24 已审计。最新进程与恢复说明见[暂停前交接](handoff-2026-11-20.md)和[执行记录](pc-matrix-execution.md)。

> 截至 2026-11-20 09:21，PC 候选矩阵为 **14/24 已审计**，已记录 2 场淘汰胜局，尚无玩家归属破床；前三批已完成，第四批首三局已终局并在重放。预算与最新运行状态见[执行记录](pc-matrix-execution.md)；下文保留按阶段形成的准备及恢复说明。

[矩阵工具](../../examples/l2-standard-matrix.py) 准备 24 个标准新局配置，但规划本身不启动对局。当前候选使用种子 53 和 71：每个种子依次将被检验队伍放在四个固定基地，并在该队三个席位之间循环分配建设、护床和攻床角色；其余三队保持相同的建设／护床／攻床顺序。所有策略均为版本化的内置脚本，逐席身份、角色、规则、地图、初始场景、运行时、正式容量和驱动哈希都写入计划。种子和脚本组合是本次可调整的工程选择，不是用户单独指定的数值。[已审计案例的覆盖与固定顺序限制](pc-matrix-coverage.md)单独汇总，不以标签重复充当独立策略样本。

每个种子的四个 `r0` 配置中，四队角色均相同；它们只是被检验队伍的标签不同，并不因此成为四个独立策略样本。换种子也不自动证明决策不同；正式报告须按实际决策序列分组，同时分别列出各局。该组合能否在普通开局产生玩家归属的破床和淘汰胜负，须由实际记录判断。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-standard-matrix.py plan \
  artifacts/l2-matrix-plan --seeds 53 71
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-standard-matrix.py case \
  artifacts/l2-matrix-plan s53-blue-r1 --output artifacts/l2-matrix-blue-r1 --dry-run
```

计划目录必须是新目录，包含配置、独立的正式容量副本及固定的试跑驱动副本。`case --dry-run` 校验这些内容和当前代码／依赖运行时，仅显示命令；去掉 `--dry-run` 后一次只运行明确指定的一局。每次尝试必须写入新目录，需要续接时还要提供匹配的 `--resume` 检查点；驱动在恢复前校验种子、容量、时限、角色与策略会话，并重放此前的输入。对局终止或故障后会完整重放，分别保存终局、截断、故障和重放结果。

所有标准局使用 20000 tick 外部上限，正常赛程不变；工具不提供缩短标准局的参数。总墙钟预算与分批方式仍须在首局证据后由用户选择，因此本准备阶段不批量执行。首局使用较早固定驱动：它与候选计划的基线角色相同，但是否将其纳入矩阵须在其完成后核对记录、脚本及运行环境，不能仅凭同一 seed 认定等价。

工具仅准备和单独运行指定案例，不自动续批。正式入口与 L2 完整交付状态仍以整体验收结果为准。

矩阵与试跑驱动的 8 项测试在开发环境及仓库外的独立 wheel 环境均通过，覆盖 24 组配置、无运行的规划／预检、篡改拒绝、角色轮换后的短程记录、错误角色恢复拒绝及正确恢复重放。全项目检查通过 548 项测试，以及语法、元数据、JSON、本地链接和安装后 CLI 检查。本机生成的候选计划位于 `artifacts/l2-standard-matrix-candidate-v1/`，其中的预检没有启动对局。

## 记录审计

[审计工具](../../examples/l2-standard-matrix-report.py) 接受各案例的完成目录，核对固定配置、正式容量、脚本身份和标准初始边界，并分别统计玩家归属的破床、淘汰胜负、Game End、相互淘汰、截断及故障。它单独列出策略决策、启动和结束回调故障；即使行为目标已出现，也只有 24 个案例全部提供且无故障或截断时才标记矩阵目标通过。允许产生 Game End 的局与目标中的淘汰胜局分别计数。

驱动在从起点重放前后核对 trace 的 SHA-256 并随结果保存；默认审计确认当前文件仍与当时重放的文件一致，`--full-replay` 则再次独立重放。旧驱动若未保存该哈希，只能用 `--full-replay` 审计。哈希用于本地记录一致性，并非防止同时篡改记录和摘要的签名。首个完整试跑使用的更早驱动没有本矩阵的角色元数据，其结果暂作单独样本，不能直接冒充矩阵案例。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-standard-matrix-report.py \
  artifacts/l2-matrix-plan --record s53-blue-r1=artifacts/l2-matrix-blue-r1 \
  --full-replay --output artifacts/l2-matrix-audit.json
```

可以重复 `--record` 汇总多个案例；未提供的案例会列为缺失，不会被计为完成。输入分组保留玩家、轮次、生命、请求 ID、动作内容和顺序，只移除外层对局 ID；它表示实际记录的输入相同，不证明种子独立或策略能力相同。未能序列化原始包的案例列为不可比较，不与其他案例合并。报告不运行对局，也不替代用户对正式墙钟预算和分批的选择。

矩阵审计报告现为 schema 2：每局分别记录 `replacement_packets`，总表汇总替换包数量与案例；出现任何替换包都不能标记矩阵目标通过。正常 Runner 为被拒绝的动作包记录对应故障，审计仍独立检查替换包，避免故障诊断不一致时把含替换的记录视为无故障。真实引擎的不可序列化请求测试生成并重放了三个替换包，另检查了故障计数为零但存在替换包的汇总边界。独立 wheel 环境中，矩阵、单局审计、恢复和替换包相关的 20 项测试通过；对空计划的 schema 2 审计正确报告 0／24、24 项缺失和目标未通过。

审计相关的 13 项测试在开发及仓库外独立 wheel 环境通过，覆盖短程记录的完整重放、修改检测、旧记录强制重放、回调故障、类别和分组；另对回调诊断做了针对性复测。全项目检查通过 553 项测试。`artifacts/l2-standard-matrix-candidate-v3/` 是绑定当时 wheel 和新驱动的候选计划；空审计正确报告 0／24、24 项缺失，未启动任何矩阵对局。后续若包代码变化，该计划必须使用匹配环境，或按新运行时重新生成和验证。

## 玩家破床事件时间字段

矩阵与单局审计此前错误地从事实事件读取 `tick`；L2 已提交事实实际使用 `happened_at`。因此出现玩家归属破床时，旧审计会报错而不是汇总该事件。现已修正两个审计入口，并使用真实引擎、受控预置生成的 tick 41 玩家破床及从零重放回归验证；该预置不计入标准局矩阵。矩阵和单局审计各自的既有短记录测试也已通过。

当前候选脚本已更新为 `1.1`，毁床后的追击行为与受控验证见[脚本终局追击](endgame-script-policy.md)。新版计划保存在 `artifacts/l2-standard-matrix-candidate-v6/`，仅生成 24 组配置，没有启动任何案例；旧首局仍使用其冻结的 `1.0` 脚本。

## 重放进度

后续试验驱动可在完整重放时报告已通过逐帧比较的 tick，具体字段和最终验收边界见[单局审计说明](first-standard-audit.md)。校验器只向进度回调传递时刻与计数，不向其暴露正在重放的世界；驱动另从已结束的原对局读取边界统计。完整重放仍检查所有事实、观察、边界、最终摘要及 trace 哈希。全项目 576 项测试通过；47 项相关测试在源码环境单独通过，另有 19 项在独立安装的 wheel 环境通过，包含帧不匹配时不提前报告、从快照开始重放的计数、最终摘要不符时不冒充成功及试验驱动日志。源码包镜像中的静态文件、链接和安装后命令检查也通过。

包含该功能的候选 wheel 位于 `artifacts/l2-replay-progress-candidate-v1/`，SHA-256 为 `bc428914f432f2f15e3520a862023a7a2464fb6f435a788a2b523c0bded1d580`；代码 SHA-256 为 `43fe6bc161fe0bbaed7381fe3d3e02a4e5d7334d96a401c188f9c289a06694c2`。已用 Python 3.12.14、NumPy 2.3.5 的独立环境创建 `artifacts/l2-standard-matrix-candidate-v7/`，并对一个配置做无运行预检；24 个案例仍均未开始。首局使用原冻结版本，没有新增进度字段。

[首个标准局](first-standard-result.md)现已在旧冻结环境完成、从零重放并通过单局审计，但以 Game End 平局结束，既无玩家归属破床，也无淘汰胜局。它使用 `1.0` 脚本，不纳入当前 `1.1` 候选矩阵；候选脚本的完整标准局表现和矩阵覆盖仍须实际验证。

候选 v7 的部分项目目录文件可能被 iCloud 标为按需下载；已在 `/private/tmp/bedwars-l2-matrix-local-v7/` 按相同 seed、正式容量、代码及驱动哈希重新生成 24 案配置，并对一个案例完成无运行预检，未启动任何标准局。临时目录可被系统清理，不能替代项目目录中的计划或 wheel；需要时可按本文命令重新生成。

状态 JSON 校验优化后，以代码 SHA-256 `36e435a628167b18ad9492bb023fa29bf61afbb9636b8ae9ada2559bd3395ef3`、`1.1` 脚本和相同正式容量重新生成 `artifacts/l2-standard-matrix-candidate-v8/`。计划 SHA-256 为 `3edfc5c283cd57732c3634fc36be17cceb4221a9341014bb0cc11ef2856122b8`，固定试跑驱动 SHA-256 为 `3dec95aa2c8d2c38ebf868c15ee56a6090f88bd25af0d7d0f904e052783b5d8c`；本机 `/private/tmp/bedwars-l2-matrix-local-v8/` 副本的计划逐字节一致。两个位置的预检均未运行对局，空审计为 0／24、目标未通过。临时目录可能被清理，正式预算和分批方式仍待用户选择。

建设脚本复活进度修正后，当前候选为 `artifacts/l2-standard-matrix-candidate-v9/`，代码 SHA-256 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`，建设者版本 `1.2`、护卫和攻床者版本 `1.1`。计划 SHA-256 为 `3ad5ae5ebc4b2f0aad42405f09388f906cb7dcdb4763f9919d1fdadd32acf429`；本机 `/private/tmp/bedwars-l2-matrix-local-v9/` 计划与之逐字节一致。已对一局做无运行预检，空审计仍为 0／24；标准局上限、容量及场景没有因这次修正改变，预算和批次仍待选择。

## 已导出记录的独立重放恢复

若某次对局已把完整 `trace/trace.json` 原子发布，但在最终重放或写入摘要前中断，可使用[恢复工具](../../examples/l2-standard-matrix-recover.py)，不必从最近的对局检查点重新推进。它使用匹配的冻结环境从 tick 0 **重新完整重放**已有记录，核对前后哈希、案例元数据、标准初始状态、输入与结果；全部通过后才另写 `recovered-summary.json`，不会覆盖原 trace 或驱动的 `summary.json`。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-standard-matrix-recover.py \
  artifacts/l2-matrix-plan s53-blue-r1 artifacts/l2-matrix-blue-r1
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-standard-matrix-report.py \
  artifacts/l2-matrix-plan --recovered-record s53-blue-r1=artifacts/l2-matrix-blue-r1
```

恢复摘要的审计来源单独标记为 `recovered-replay-and-hash`，可与 `--record` 混合汇总，但同一案例不能重复登记。若记录不完整或尚未导出，不能使用此方法，应保留失败目录并检查最后一个可恢复的完整检查点；重放中断也不能从已报告的中间 tick 接着验收。恢复重放的耗时同样须计入用户选定的墙钟预算，这一工具不会自行决定或延长预算。

## 持久前缀凭证的重放恢复

针对多次 WSL 关机造成的重复从零重放，新增[检查点重放器](../../examples/l2-checkpointed-recovery.py)和[预算包装器](../../examples/l2-checkpointed-budget.py)。新方法仍从 tick 0 开始逐帧验证；仅在某个已索引快照对应的帧、事件和世界边界已经验证，且 trace 哈希再次一致后，才原子保存绑定计划、运行时、重放器、审计器和前一凭证哈希的前缀记录。中断后只能使用这些连续凭证对应的索引快照继续；恢复会复核链、快照／帧哈希和原始记录，不能把旧版进度日志单独当作凭证。最终一段还必须通过世界终局边界、摘要和完整案例审计，才发布摘要；该摘要的 `verification_method` 明示为 `checkpointed-independent-recovery-v1`，其总重放覆盖范围由连续凭证及最终核验合成。凭证是本地执行证据，不声称能防止有工作区写权限者恶意伪造。

```sh
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-checkpointed-budget.py \
  artifacts/l2-matrix-budget.json s53-blue-r1 artifacts/l2-matrix-blue-r1 \
  --proof-directory artifacts/l2-blue-proof
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-checkpointed-recovery.py \
  check-proof artifacts/l2-matrix-plan s53-blue-r1 artifacts/l2-matrix-blue-r1
```

计划与记录应替换为实际案例；重放中断后仍须先确认旧进程已停止、在同一预算中结算未完成尝试，再沿用同一凭证目录启动后续恢复。最终报告可使用既有 `--recovered-record`，同时应保留并检查摘要所指凭证链；当前协调器在每次累计审计前执行这一检查。真实短记录测试覆盖跨进程中断／恢复、前后缀及摘要错误、记录与凭证篡改和预算路由；`s53-green-r2` 与 `s71-yellow-r1` 长记录均已完成该方法的全程重放、凭证链检查和[累计审计](pc-matrix-execution.md)。

## 显式墙钟预算

[预算工具](../../examples/l2-matrix-budget.py)要求先由用户指定秒数，创建账本不会启动对局；后续每条命令最多监督一个明确指定的案例或一次记录恢复，不自动开启下一局。账本绑定完整计划内容和运行时，跨调用累计受监督进程的启动、对局、记录导出及重放时间；计划预检和不同批次之间的空闲时间不计入。可用 `status` 检查已提交账目；运行中的进程时间在结束前尚未写入最终累计。

```sh
# 将 <用户选定的秒数> 替换为用户实际批准的正数。
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-matrix-budget.py create \
  artifacts/l2-matrix-plan --ledger artifacts/l2-matrix-budget.json --seconds <用户选定的秒数>
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-matrix-budget.py case \
  artifacts/l2-matrix-budget.json s53-blue-r1 --output artifacts/l2-matrix-blue-r1
OPENBLAS_NUM_THREADS=1 venv/bin/python examples/l2-matrix-budget.py status artifacts/l2-matrix-budget.json
```

需要恢复某一已导出记录时，以同一账本执行 `recover <账本> <案例> <记录目录>`；需要从检查点续接对局时，在 `case` 后指定新的输出目录和 `--resume <检查点>`。预算工具在所剩时间耗尽时终止当前进程组，累计实际用时并拒绝继续启动；这不会生成新的检查点，未保存的对局进度可能丢失。完整 trace 已原子导出时可以按上一节恢复重放，否则只能检查先前的有效检查点。操作系统调度及停止进程可能带来少量超时；时间按单调时钟与系统墙钟的较大增量计费，并定期复查，系统时间向前跳变可能提前耗尽预算。

该工具不是操作系统级资源配额。如果监督器本身被强制杀死或系统异常，它不能保证子进程已停止；账本保留未完成标记并拒绝再次运行。必须先核实进程与账目，不能直接清除标记、另建账本绕过剩余预算。账本是本机运行记录而非防篡改凭证；新预算或调整预算仍须由用户决定。

独立 wheel 环境的测试覆盖多次调用累计、耗尽时停止真实子进程、`SIGTERM` 监督器时清理子进程、未知进程状态阻止继续、计划篡改拒绝，以及受临时容量限制的 3 tick 对局和完整重放。该短对局不属于标准矩阵。
