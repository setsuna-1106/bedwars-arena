# L2 最终入口与运行时准备

> 2026-11-23：用户已跳过本次交付的玩家毁床验收；源码正式入口已开放，最终独立安装及验证进度见[交付说明](delivery.md)。下文为各时点的准备记录。

2026-11-23 06:40 候选源码合入预检：当前源码与冻结候选安装只差一份独立攻床模块及工厂注册；在临时副本复制这两处后，候选 **109 个包文件**逐字节一致且代码指纹仍为 `052eec5e…`。现有正式入口保持关闭；仅在内存模拟开放该开关已改变代码指纹，故最终入口和旧记录兼容仍须单独验证。[结果](../../artifacts/l2-candidate-source-adoption-preflight-20261123-v1.json) SHA-256 `7fd096c08a6ff1cd5e67950bdee6fa0e83820db1a967223b3125abd9280d4771`。此文件级预检未实际合入、启用或验证正式入口，也不替代标准矩阵。

2026-11-23 05:43：备选 `s53-red-r0` 已完整重放并完成单局审计，互相淘汰平局且无玩家归属破床；该结果不改变原矩阵行为目标未达的结论，正式入口及最终交付仍待验收。详见[交接记录](handoff-2026-11-20.md)。下方重放状态均为历史快照。

2026-11-23 04:29：测试隔离修复后的源码包已在仓库外重建 wheel 并离线独立安装，108 个包文件与当前源码一致；3 tick 诊断、续接及完整短重放通过。正式入口仍关闭，源码包文档为构建时快照，最终交付仍须在矩阵及其余验收后重建。详见[分发检查](s7-distribution.md)。

截至 2026-11-23 01:52，PC 迁移完成；原矩阵已审计 24/24，20 局平局、4 局淘汰胜利、0 次玩家归属破床，行为目标未达到。按用户条件授权运行的隔离备选策略一局已自然终局；WSL 中断后，其完整重放已恢复，单局审计尚未完成。运行状态和恢复限制以[当前状态](current-status.md)及[交接记录](handoff-2026-11-20.md)为准。训练最小闭环、独立安装和长局浏览器检查已有[训练](s6-training.md)、[分发](s7-distribution.md)和[长局回放](pc-long-viewer-validation.md)证据，正式入口与最终交付仍须完成验收。

## 源码诊断入口与正式闸门

2026-11-22 12:11 从当前源码副本离线构建[候选源码包和 wheel](../../artifacts/l2-standard-resume-candidate-20261122-v1/dist/)，在仓库外的 Python 3.12.14 独立环境离线安装。源码包文件检查通过；wheel、源码及安装的 **108 个包文件**逐字节一致。NumPy 2.3.5 以复制模式从本地缓存安装，**986 个文件**无符号链接或与旧 `pc-env` 共用 inode，另核对与原／复制缓存各 **900 个对应文件**不共 inode；使用的系统 Python 与本机相同。正式入口仍拒绝，2 tick 诊断完整重放通过；两轮各 6 样本的临时容量训练、恢复、更新和冻结评估通过，两条 2 tick 截断训练记录均从零重放。旧运行时记录直接重放被拒绝，显式选择旧 Python 后完整重放通过。[报告](../../artifacts/l2-standard-resume-candidate-20261122-v1/report.json) SHA-256 `77b0a04306e83fb573c0937b74532af67c07cacfdaa369f2d9f0a428f28f4b4f`；wheel SHA-256 `c3a5c0260dcb49c65aab4dfb57c4c9a12bbb41fae9523426e2f415b9f8e75e34`，sdist SHA-256 `91c9cf2e7cdea263ee5778920cd01a6a14db3d2a98a435863131fd28be727703`。安装环境位于 `/tmp`；这是候选快照而非最终发行物，不证明标准长局、矩阵目标或策略强度。测试与矩阵低优先级并发，负载影响未隔离；最终验收后仍须重建。

2026-11-22 12:03 兼容性修复后的 `scripts/check.py` 完整复查通过，**670 项测试通过、无跳过**；[日志](../../artifacts/l2-acceptance-dev-current-20261122-v1/standard-resume-full-check-20261122-v2.log) SHA-256 `09b536ea225f80dacd06f5f4d53aead831af1a84da956b4d66b8b7fc39a6cf4b`。运行使用独立验收环境及绝对 `PYTHONPATH` 加载当前源码，源码指纹 `7120985ce3d0a9522908b536c320ff91811ceda09d379011bf9610f3a93ff6df`；检查以低优先级单核与两路矩阵并发，负载影响未隔离。该结果不是最终 wheel 的独立安装验收，不替代标准长局、矩阵和行为目标验证；正式入口仍关闭。

2026-11-22 11:52 修复了首次完整检查发现的旧活动前缀续接兼容性：没有策略验证器时保留原调用方式。此前 **670 项中 10 项失败**，修复后旧续接、导入前缀及入口 **31 项通过**；[失败日志](../../artifacts/l2-acceptance-dev-current-20261122-v1/standard-resume-full-check-20261122-v1.log)与[复测日志](../../artifacts/l2-acceptance-dev-current-20261122-v1/standard-resume-compatibility-20261122-v1.log)均保留，完整项目复查尚未完成。

2026-11-22 11:41 加固了尚未开放的标准入口续接：检查点必须源于标准初始边界且没有外部输入；既有前缀重放同时按实际授权观察重新运行标准策略，比较其请求及完整会话，再恢复会话。策略故障、动作不匹配和会话篡改不能作为标准续接；显式诊断仍可续接预设。入口、Runner、快照所有权及外部轮次绑定 **59 项定向测试通过**，含标准短前缀的连续／续接一致性、不同决策、会话篡改、预设／外部输入拒绝和诊断预设续接；[日志](../../artifacts/l2-acceptance-dev-current-20261122-v1/standard-resume-integrity-20261122-v2.log) SHA-256 `c89d6fe4bfc33a7b7cc48f279668297e0e6e13bc74f50981f4b64120b20323d6`。真实标准长前缀的额外策略计算耗时尚未测量；这些短测不计入矩阵或最终验收，正式闸门仍关闭。测试使用独立环境加载源码，以单核低优先级与矩阵并发，负载影响未隔离。

2026-11-22 02:47 已在 [L2 入口测试](../../tests/test_l2_run_entry.py)增加真实引擎的受控自然淘汰胜利、记录导出及从零重放检查；入口测试 **14 项通过、无跳过**，新增测试的[单独复测日志](../../artifacts/l2-acceptance-dev-current-20261122-v1/controlled-natural-entry-20261122-v1.log) SHA-256 `f422f468a76d0337e9e2667ffde91e46827e9e837cad3eb42a883895a35d6a10`。测试仅在测试进程中绕过准备闸门并手工构造已淘汰玩家，不是标准开局或正式矩阵证据；正式入口仍关闭。短测与五路低优先级并发，负载影响未隔离。

2026-11-22 02:58 移除 `PYTHONPATH`，在独立验收环境确认导入已安装 wheel 后，同一受控自然终局与完整重放测试通过；代码指纹 `bd699cc3f94ae2d36ebb3969a543a3de2eda3dc2b28fd84d453f216962d4c4f3`，[日志](../../artifacts/l2-acceptance-dev-current-20261122-v1/controlled-natural-installed-20261122-v1.log) SHA-256 `c9658078f6176670706e1ee6c2391d1ee226725c1dd5ddb2754660f1e44d4423`。该 wheel 来自临时源码副本，非最终包；短测使用受控状态和测试内闸门替代，不计入矩阵。运行与五路低优先级并发，负载影响未隔离。

2026-11-22 02:30 对源码完成 `scripts/check.py`：**663 项测试通过、无跳过**，语法、元数据、JSON、本地链接和命令入口检查通过；[检查报告](../../artifacts/l2-acceptance-dev-current-20261122-v1/full-project-check-20261122-v1.json)及[日志](../../artifacts/l2-acceptance-dev-current-20261122-v1/full-project-check-20261122-v1.log)分别记录输入指纹与测试输出。运行使用独立验收环境和 `PYTHONPATH=src`，耗时约 535 秒，与五路作业以单核低优先级并发，负载影响未隔离。报告发布后增加上述测试并更新文档，最终测试集确定后须重跑完整检查；最终包、标准矩阵和正式入口验收仍待完成，运行中冻结矩阵继续使用原环境。

当前源码提供 `run-l2 --diagnostic`，只允许显式选择的最多 8 tick 短诊断，支持检查点、恢复和完整重放；默认标准局调用仍被拒绝。`info --json` 和 `validate-l2 --json` 继续报告 L2 正式模拟不可用。`require_l2_handlers` 仍无条件拒绝，其历史错误信息称正式容量未实现，但正式容量 v1 与受控引擎实际上已有独立实现；该信息不能作为当前能力说明。现有标准矩阵通过冻结的独立试跑脚本运行，不等于已交付正式 CLI。

矩阵、行为目标及其余交付验收通过后，仍须审查并测试标准 `run-l2` 的完整运行、记录与错误处理，更新 `info`、`validate-l2` 及文档，并从最终源码包重新构建和独立安装验证。当前验收未完成，正式入口继续关闭；不能只改状态文字或布尔值声称 L2 完成。

在安装了当前源码的独立环境中，可用以下命令运行短诊断并演示续接；两个输出目录都必须不存在：

```bash
bedwars-arena run-l2 --diagnostic --episode-limit 3 --snapshot-every 1 \
  --checkpoint-every 1 --stop-after 1 --output artifacts/l2-diagnostic-part --json
bedwars-arena run-l2 --diagnostic --episode-limit 3 --snapshot-every 1 \
  --checkpoint-every 1 --resume artifacts/l2-diagnostic-part/checkpoint.json \
  --output artifacts/l2-diagnostic-resumed --json
```

第一条返回 `stopped` 并保存活动检查点；第二条校验先前输入前缀后续接，完成后保存并完整重放 trace。默认使用登记的正式容量数值，但因显式诊断和短时限，该记录标记为诊断及截断；也可用 `--limits` 显式指定 `temporary_test` 容量。恢复时种子、席位角色、时限、决策间隔、快照间隔、超时和运行时必须匹配；`--stop-after` 必须位于决策边界。不要将新源码安装到仍供矩阵使用的冻结 `pc-env`。

## 最终包与既有记录的版本边界

诊断入口合入时，工作区源码代码指纹为 `bd699cc3f94ae2d36ebb3969a543a3de2eda3dc2b28fd84d453f216962d4c4f3`；11:41 的标准续接加固后为 `8025537eb2f3e145134b6c41b50be0adfed2ae9186be07a3bebf0e11433f5239`，11:52 兼容性修复后为 `7120985ce3d0a9522908b536c320ff91811ceda09d379011bf9610f3a93ff6df`。矩阵独立环境仍为 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`。诊断入口合入前逐项比较了源码与冻结包，并核实在途进程使用独立安装；当时包内差异是 CLI 和新增入口模块，HTML 修复另见[长局回放记录](pc-long-viewer-validation.md)。执行冻结矩阵工具时须使用旧环境并避免 `PYTHONPATH` 指向新源码。

世界快照和 L2 trace 验证要求完整运行时身份相等，而代码指纹包括整个 `bedwars_arena` 包中的 `.py` 和 `.json`，包括 `cli.py`。此前只在内存中给该文件追加一条不改变 Python 抽象语法树的注释，重新计算出的指纹也会改变。新源码不能冒充现有冻结运行时；既有记录仍须保留原 wheel／环境，当前 `replay-l2 --runtime-python` 可显式调用兼容的旧环境。不可伪造旧指纹或将两个版本直接混成同一套矩阵证据。

[只读检查脚本](../../artifacts/l2-pc-final-entry-readiness-20261120-v1.py)和[检查结果](../../artifacts/l2-pc-final-entry-readiness-20261120-v1.json)记录了**合入前**的源码与隔离安装逐文件比较、当时 CLI 状态和内存中的注释对照；结果 SHA-256 `8a4407f7595ccfb1bc210b9d0e9cc3e17843674d33d81cb5c43f485d81c58cb3`。检查没有修改包、启动对局或证明新版本兼容。

最终验收仍需逐项核对 24 局完整重放、故障／截断、玩家归属破床和淘汰胜局，按实际输入序列报告重复，再结合 F8、容量、正式 CLI 和最终包证据决定交付。如果矩阵未达到行为目标，应如实报告；隔离攻床实验不是标准局结果，也不能自动扩大用户批准的墙钟预算。

## 待矩阵结果的隔离攻床候选

2026-11-22 15:26，用户确认条件性追加单局计时预算：若当前 **24 局最终审计**确认玩家归属破床为 **0**，可在现有 300 小时之外为本候选先测 **1 局**，累计最多 **16 小时**，包括运行、导出、完整重放及续接尝试；不含追加完整 24 局矩阵。[条件授权记录](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/candidate-single-case-conditional-authorization-20261122-v1.json) SHA-256 `f0fc156310d27a376ef256073e71083d515e24b86c693191a9efa1dc119911be`。条件满足且当前预算结算、旧作业退出后，仍须执行新的计划／运行时／资源与预算预检；当前未启动候选标准局。

2026-11-22 14:53，已准备候选 `s53-red-r0` 的[单局计时提议](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/candidate-first-case-budget-proposal.json)，SHA-256 `25d82fb670d0d975958f29bfc35f7f238bb51e1daac5b57bd1642b5273741bff`：旧版 tick 12343 的约 8 小时 42 分已记录工作量，线性推算至 tick 18000 并加 25% 余量后约 15.85 小时，故条件性建议在原预算之外单独最多 16 小时，先测一局。该旧样本漏计恢复和未知损失，候选耗时未测，不能保证完成；提议创建时未获额外预算、未创建预算账或启动新局。已向用户发出条件选择，须在当前矩阵审计后按用户明确授权重新预检；不能把两套记录混作同一矩阵。

2026-11-22 14:51，将当前实验候选 wheel 与已有长局浏览器验证所用的修复版旧 wheel 对照：回放模板、界面导出器及重放验证器的三个包文件逐字节一致。[对照](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/viewer-code-comparison.json) SHA-256 `583163a936eaae9247cc7c56fb70269d9700d63e3667901012504e7edad470dc`。这是包文件比较，没有在候选运行时执行标准长局或长局浏览器验证；旧记录仍须使用匹配的旧运行时。

2026-11-22 14:45，从候选源码包解压后的隔离源码执行 `scripts/check.py`，**670 项测试通过、无跳过**，语法、元数据、JSON、本地链接和命令入口检查通过；[结果](../../artifacts/l2-experimental-current-sdist-20261122-v1/full-source-check-result.json) SHA-256 `5fc0011924bd7880a7c69c8132bd0693f356994baaebb6d3dae082bc597f3ec8`，[日志](../../artifacts/l2-experimental-current-sdist-20261122-v1/full-source-check.log) SHA-256 `33cb7aafa8f866baffd0de2e4211cc7a8b5304a3c77dedef40b8bc57a8210e6f`，源码包 SHA-256 `eb131ba013e61959d16c21d5550f6c1fad6cff7842ff0e9f86cf592eda9d679e`，候选代码指纹 `052eec5ec4f19d12ae8613d1c3aa16b236ce6eb1243135824984dc4b07728661`。检查使用 `pc-env` 解释器和绝对 `PYTHONPATH` 指向候选源码，单核低优先级与两路矩阵并发，负载影响未隔离；不是新候选的标准长局或正式矩阵验收，最终发行仍需根据结果重建。

2026-11-22 14:42，从当前候选源码包重新构建 wheel，与此前候选 wheel 的 **109 个包文件**逐字节一致；离线复制安装到 `/tmp` 独立环境后逐项检查 109 个安装文件，无源码共用 inode。正式入口仍关闭；3 tick 诊断、检查点续接及从零完整重放通过，连续与续接 trace 哈希一致。[报告](../../artifacts/l2-experimental-current-sdist-20261122-v1/installed-validation/report.json) SHA-256 `3e4cbd1cf20c2953a48628acc17d5047d284a0cc52a8970eb917dfb60bbeefc3`；重建 wheel SHA-256 `7ca42bfa6e5d74cac856bfdc49da3f69ddbca333266363168645a8bc22381ee7`，源码包 SHA-256 `eb131ba013e61959d16c21d5550f6c1fad6cff7842ff0e9f86cf592eda9d679e`。安装使用相同系统 Python；短诊断不是标准长局或最终发行。完整项目回归仍在途；测试低优先级与两路重放并发，负载影响未隔离。

2026-11-22 14:37，已从当前工作区镜像与已验证实验策略生成隔离源码包，调整候选副本中的版本断言并保留旧版建设者／攻床者检查点拒绝测试；解压后的 **109 个包文件**与已验候选 wheel 逐字节一致，文件／链接检查及终局脚本 5 项测试通过。源码包 SHA-256 `eb131ba013e61959d16c21d5550f6c1fad6cff7842ff0e9f86cf592eda9d679e`，[镜像清单](../../artifacts/l2-experimental-current-sdist-20261122-v1/stage-manifest.json) SHA-256 `1b909cb4dd69d52ddcde7c338c8fffa9821aab10e1483a28d9d99376ba415ba4`。完整项目检查已低优先级单核运行，结果尚未产生；与两路矩阵并发的负载影响未隔离。此候选尚非标准长局、矩阵审计或最终发行。

2026-11-22 14:32，使用当前实验候选独立安装生成新的 **24 局**计划，单局预检未启动对局，空审计 **0/24**。与现有计划逐项对照，规则、容量、种子、赛程、驱动及 24 局的非策略字段相同，96 个攻床席位换为独立候选版本，运行时指纹不同。[对照报告](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/candidate-plan-comparison.json) SHA-256 `9d722f8d79f6e8893e11ac1319f6a70a884ecae7abe1048922036755fddb004a`，[计划](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/candidate-plan/matrix-plan.json) SHA-256 `02b39b1459df1db7d6aaa820cdb351a4b306e6d5b497a6f96b4e542dce2a16c4`。这只是备选计划，不能混用既有矩阵记录；实际标准局表现、单局耗时及额外预算均未确定。

使用当前候选与冻结矩阵的实际运行时、计划和一局已审计旧记录做只读交叉检查：两个运行时分别拒绝对方计划，候选计划也拒绝旧记录；三个检查未启动对局或修改旧输入。[结果](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/cross-runtime-plan-check.json) SHA-256 `a05ade66d131e1fa2ed7dbbeb102a4a0746d1679dbd9323f705c6c3157746cef`。

2026-11-22 14:29，以当前包含标准前缀策略校验的源码重建隔离实验攻床候选。源码入口 **20 项测试通过**；离线独立安装后的 109 个包文件与源码和 wheel 逐项一致，标准配置短前缀续接、篡改拒绝及会话完整性 **8 项通过**。[安装报告](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/installed-entry-validation.json) SHA-256 `747f7a81e37d94ca3cd566ca789236110da73cbffb9a2ca2aba15201dd32bb2e`；wheel SHA-256 `3719fbd3e3269e3ddfbbaa2ff4b0ecbcedd39fc74900ac470284c59e3e071e13`，候选代码指纹 `052eec5ec4f19d12ae8613d1c3aa16b236ce6eb1243135824984dc4b07728661`。安装版 45 tick 有利预置在 tick **41** 玩家归属破床、承诺中会话恢复及从零重放通过，[报告](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/installed-control/report.json) SHA-256 `2aa33340a3ceecfb46b50829d0526588dd97fe6f87c0b66bfaa54104ab0a1ed0`；两轮各 6 样本短训练、恢复、更新和冻结评估通过，2 条 2 tick 记录完整重放，[报告](../../artifacts/l2-experimental-raider-standard-resume-20261122-v1/training-smoke/report.json) SHA-256 `b79e348da3fbdd2383a920980bc312429ea58ef5a3690f9801bc4b5eafa1c994`，复制的 NumPy 979 个文件无外链或与旧环境共 inode。安装环境在 `/tmp` 且使用相同系统 Python；测试与两路矩阵重放低优先级并发，负载影响未隔离。这不是标准新局或完整矩阵证据，正式入口仍关闭；是否采用及额外预算须待当前审计结果并按用户授权处理。

已将[独立实验攻床模块](../../artifacts/l2-experimental-committed-raider-standalone-20261120-v1.py)和策略工厂注册放入单独的候选源码副本，构建并离线安装[候选 wheel](../../artifacts/l2-experimental-raider-package-20261120-v1/dist/bedwars_arena-0.1.0.dev0-py3-none-any.whl)。候选与当前工作区源码的包文件只差这两个位置，安装后的 109 个包文件与候选源码逐项一致；候选代码指纹 `e10f8b68d63b7abf5beb172928da7c0d16f2910bd1f82809eb3ca258c21a3926`，wheel SHA-256 `16fa9d889554091addcf55a6786fe21dbbaff9c3acca2de0ada1af551c2cc9a9`。现有矩阵独立环境的指纹仍为 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`。

候选环境通过 38 项入口、脚本、试跑和矩阵测试，12 项 PPO／编码测试，以及 3 项会话完整性测试；其中一项测试仅在测试进程放开闸门，核对正式配置四 tick 活动前缀续接。安装后的候选工厂在 45 tick 有利预置中产生玩家归属破床，承诺中的 Runner 会话恢复及从零重放通过，记录动作与先前独立候选对照一致。另完成两轮各 6 样本的 PPO 更新、保存／恢复及冻结评估，两条 2 tick 训练记录均完整重放、对手为候选脚本；NumPy 通过符号链接复用现有 `pc-env`，不是独立安装。旧指纹 2 tick 记录在候选环境直接重放被拒绝，显式选择旧 Python 后完整重放通过。

2026-11-21 另在仓库外新建 Python 3.12.14 环境，将本机 uv 缓存复制到临时目录，在**离线且复制文件**的模式下安装同一个候选 wheel 和 NumPy 2.3.5。候选 wheel 内 **109 个包文件**与安装结果逐字节一致；检查 NumPy 及其动态库目录中的 **979 个文件**，没有指向环境外的符号链接，也没有与原 `pc-env` 或原 uv 缓存的对应文件共享 inode。该环境使用相同的系统 Python，不是另一台机器；安装来源是既有本地缓存，未验证在线依赖获取。

在此环境中，两轮各 **6 样本**的短 PPO 训练、保存／恢复、参数更新与冻结评估通过，三名对手使用候选攻床脚本，两条各 **2 tick** 的截断训练记录均从零完整重放、无备用动作。首次最终模型哈希与续接初始模型哈希一致，两个训练更新均改变模型；评估使用相应的最终模型。[验证脚本](../../artifacts/l2-experimental-raider-clean-install-20261121-v1.py) SHA-256 `65d0ee455f572a204fd8cb5833f010196e91531e70822a7d177ec1f677105231`，[报告](../../artifacts/l2-experimental-raider-clean-install-20261121-v1/report.json) SHA-256 `c7db36b2c184b222ffbd9eacbd70c96d53c2f805e208666de18ae5d525f853e1`；训练检查点与 trace 保留在同目录，临时环境和缓存副本已清理。短测以低优先级并发运行约 **3.2 秒**，对在途作业的负载影响未隔离；这仍不是新候选标准局、模型强度或最终发行验收。

候选 wheel 的 6 tick [四队机制联调](s7-joint-controlled.md)也通过 15 项检查及完整／后缀重放；动作、观察哈希、事实和四个归一化索引边界与旧样本相同。该联调使用受控测试脚本，不是实验攻床策略的标准局表现。

候选[24 局计划](../../artifacts/l2-experimental-raider-package-20261120-v1/candidate-plan/matrix-plan.json)保持原规则、地图、容量、种子、角色分配、赛程与驱动，四队攻床脚本版本改为 `1.6-experimental-standalone`；规划及单局预检未启动矩阵案例，空审计为 **0/24**。候选标准入口仍关闭，现有矩阵及预算不变。验证汇总见[候选报告](../../artifacts/l2-experimental-raider-package-20261120-v1/candidate-verification.json)，SHA-256 `b9b8b438fa15cecede51bfe24e47a1f798ea87c68096bff96ad86cff787f001e`。短诊断和受控预置不证明完整标准局表现；是否需要新候选验收及其预算，须等待现有矩阵结果并按已有授权处理，不得把两套运行时的案例混作同一矩阵。

另以真实旧计划、候选计划和一局已审计旧记录检查版本隔离：候选运行时预检旧计划、旧运行时预检候选计划，以及将旧记录送入候选计划审计，三者均被拒绝且未创建对局或审计输出。旧记录元数据、恢复摘要和两份计划在检查前后哈希一致；该只读检查没有重新重放长记录。[隔离检查结果](../../artifacts/l2-experimental-raider-package-20261120-v1/cross-runtime-plan-check.json) SHA-256 `e329233696aa18b255b847474f8146b7f0950137f5fdd029afaff490b9b199e3`。

使用安装后的候选包，从零完整重放上述 45 tick 截断记录并导出[回放界面](../../artifacts/l2-experimental-raider-package-20261120-v1/installed-control/viewer.html)；其 SHA-256 为 `558144e39e448d3a95053cd17d15d665641f293e57194c08c4404bb9677d98e6`。Chrome for Testing 157 在浏览器沙箱中检查了完整世界、12 个玩家视角切换、前后逐 tick、跳到终点及播放／暂停，未捕获运行时异常；已查看完整世界与玩家视角截图。[浏览器结果](../../artifacts/l2-experimental-raider-package-20261120-v1/browser-check/result.json) SHA-256 `48a38f53222c8e92846d61e545430a340492dabb328381136c69086f1ceb6f1b`。这是候选受控短记录的界面检查；现有旧运行时的完整长局浏览器证据另见[长局回放](pc-long-viewer-validation.md)，不能把它当作新候选完整标准局验证。

另以当前包含未提交改动的工作区镜像和上述两处候选包改动构建[候选源码包](../../artifacts/l2-experimental-raider-sdist-20261120-v1/dist/bedwars_arena-0.1.0.dev0.tar.gz)，SHA-256 `557c559902e36c69ce7c049f12fd7635c728d5bd900ea8623e84399eb1746bbd`。解压后离线文件及链接检查通过；本机 `artifacts/` 证据未打包，相关文档链接在源码包副本中转为说明。从源码包重建的 wheel 与此前候选 wheel 的 109 个包文件逐项一致，wheel 文件自身哈希为 `5a8462776866a5366b487d6872eb2749a679f09fb8c9ced76c0832079b955bec`。仓库外临时环境独立安装后，正式入口仍关闭；四名候选攻床者参与的三 tick 诊断、检查点续接和从零完整重放通过。[安装报告](../../artifacts/l2-experimental-raider-sdist-20261120-v1/installed-validation/report.json) SHA-256 `9f7d5f4a073d4bcb346924b1ab9d110bac9cda34001fe9ef9cfab90705d492e8`。源码包与文档都是构建时快照，不是最终发行物，也不证明完整标准局。

对该候选源码包执行完整项目回归时，**663 项中有 1 项失败**：既有终局脚本测试将攻床者版本硬编码为旧版 `1.1`，与候选的独立版本 `1.6-experimental-standalone` 不符；其余测试未报告失败。失败[日志](../../artifacts/l2-experimental-raider-sdist-20261120-v1/full-source-check.log) SHA-256 `3b3db8a20d1754203c16ef995182221a2a96b5b53293c624d493350737efb1f8`。这一版源码包未通过完整回归；后续在隔离副本中更新版本断言，保留对旧版策略检查点的拒绝测试并重新检查，结果见下文。原工作区脚本与在途冻结矩阵不受该候选测试失败影响。

后续候选源码副本只调整了该测试：使用候选攻床版本断言，并分别验证旧版建设者和旧版攻床者检查点不能恢复；相关 5 项测试通过，候选包代码未变。更新后的[源码包](../../artifacts/l2-experimental-raider-sdist-20261120-v2/dist/bedwars_arena-0.1.0.dev0.tar.gz) SHA-256 `bf0110c2d6fbc6976aaf99ab1c515dbb13202a3f245e7c2f8f35c4b632f59ed9`，离线文件检查通过；由它重建的 wheel 与原候选 wheel 的 109 个包文件一致，仓库外独立安装后三 tick 诊断、续接及完整短重放通过，[安装报告](../../artifacts/l2-experimental-raider-sdist-20261120-v2/installed-validation/report.json) SHA-256 `fbdf7f9e02252c44a7c8f037d14b0f85ac2ebfaae8ec63919b11494b5089ae25`。

15:45 完成更新源码包的完整 `scripts/check.py` 回归，**663 项测试全部通过**，同时通过语法、元数据、JSON、本地链接及 CLI 检查；[日志](../../artifacts/l2-experimental-raider-sdist-20261120-v2/full-source-check.log) SHA-256 `98eb847e6d0310d171056e1198f1f085c64fc1a5a33c6899c0793b377ec6c80f`。完整回归以解压后的候选源码为 `PYTHONPATH`、复用 `pc-env` 依赖，与矩阵重放低优先级并发，测试约 475 秒，负载影响未隔离；独立 wheel 安装验证是上文单独的短测。该包仍是未提交工作区的隔离快照，不是最终发行或标准局验收。

## 2026-11-20 源码集成与短测

已将诊断入口及旧运行时显式重放合入[命令解析](../../src/bedwars_arena/cli.py)和[运行实现](../../src/bedwars_arena/runner/l2_run.py)。源码中的标准局闸门仍关闭，默认 `run-l2` 被拒绝；`--diagnostic` 才允许最多 8 tick，诊断记录不计入矩阵。合入前检查确认当时的协调器、监督器和子进程均从 `pc-env` 独立安装导入旧包，源码修改未写入该环境。

源码环境通过 27 项入口、旧运行时重放、定义和界面测试，以及 46 项 Runner、PPO、编码和源码包测试。测试覆盖短局完整重放、检查点续接、实际 SIGTERM 后恢复、输入或运行时不匹配拒绝和策略故障处理；其中标准赛程异常使用模拟 Runner，尚未执行新指纹下的完整标准局。另用源码命令显式调用 `pc-env`，从零完整重放旧指纹的 2 tick 记录；两个矩阵只读汇总工具在外层 `PYTHONPATH` 指向新源码时使用 `pc-env/bin/python -I` 仍可复现旧快照结果。

为正式入口补充了[受限前缀续接测试](../../tests/test_l2_run_entry.py)：只在测试进程中临时放开闸门，使用正式容量、标准初始状态和 20000 tick 外部上限，将真实运行在 tick 2 保存并续接至 tick 4；续接检查点与同条件连续运行至 tick 4 的检查点哈希相同，四轮无策略故障或替代包。完整的 13 项入口测试均通过，测试后标准入口仍关闭。该测试只覆盖四 tick 的活动前缀，不能证明标准长局、自然终局或整局重放；测试以低优先级与矩阵重放并发。

若后续考虑将实验攻床策略集成入口，须处理其会话形状：隔离实验 v5 的 `builder_id` 位于嵌套会话内，当前入口恢复按顶层字段校验，因此直接替换会导致检查点被拒绝。已在隔离环境验证平铺会话适配器和承诺中的续接；随后准备了不引用本机实验路径的独立候选模块，但该模块仍未注册、安装或构建为发行包。实验与限制见[攻床分析](pc-bed-attempt-analysis.md)。当前原脚本未受此问题影响，正式闸门仍关闭。

14:17 完成当前源码的 `scripts/check.py` 全项目回归，**662 项测试通过**，并完成语法、元数据、JSON、本地链接及命令入口检查；[日志](../../artifacts/l2-pc-integrated-entry-20261120-v1/project-check.log) SHA-256 `3f63f2a6479c3979fc8f900806f2d1506c3cc2b973815b15998052845170a90c`。检查使用绝对 `PYTHONPATH` 指向工作区源码；独立 wheel 安装另见下段。测试耗时约 474 秒，与矩阵重放低优先级并发，负载影响未隔离；这些测试不替代标准矩阵审计。

从当前源码包快照在仓库外重建 wheel，108 个包文件与源码逐项一致；独立安装后确认正式标准调用被拒绝、2 tick 诊断完整重放通过，并使用另装的修复版旧 wheel 重放及导出旧指纹短记录。源码包 SHA-256 `1f9782a2e469a1cc7dfdd543b76b279ebf5e297ed293701f547032e3bb2fc724`，重建 wheel SHA-256 `3cb49214e12c4cc1f356874b4b7667f850ff0d542306ca675e82d59a77a28143`，[检查报告](../../artifacts/l2-pc-integrated-entry-20261120-v1/report.json) SHA-256 `b0ce81fd7ba5790a9fe288846c95f0f1c4057c6e22fb2005750f750bbbeca982`。

同一独立安装下，以 2 tick 临时容量完成采样、更新、保存、恢复、再次更新和冻结评估：两次各 6 条样本、无备用动作，评估不改模型，两条训练记录均从零重放。NumPy 2.3.5 通过符号链接复用现有 `pc-env` 中的依赖，并非在干净环境重新安装；该测试不证明模型强度或标准局表现。上述构建和测试低优先级与矩阵重放并发，可能轻微影响墙钟。源码包只是包含当时未提交工作区的快照，早于本段文档更新，完整验收后仍须重建最终包。

## 隔离的短局入口原型

为后续入口实现准备了[短局原型](../../artifacts/l2-run-entry-prototype-20261120-v1.py)，只接受明确的 `temporary_test` 容量及最多 8 tick，不注册到正式 CLI、不开放标准局，也不修改冻结的安装环境。原型支持固定脚本角色轮换、全新输出目录、边界检查点、带角色／种子／容量校验的精确续接，以及可选的从零重放；元数据记录运行时、定义、角色、入口脚本和续接检查点哈希。重放失败时保留 trace 与错误摘要，不报告为通过。

[六项针对性测试](../../artifacts/l2-run-entry-prototype-tests-20261120-v1.py)通过：真实 3 tick 完整运行与 tick 1 检查点续接得到相同 trace；不匹配种子或角色、正式容量、长局、非法参数和已存在输出被拒绝；模拟重放失败或重放范围不完整均保留记录并返回失败。原型 SHA-256 `98452e7e62e7b15a07c90e3a3881decb866fe9731b9b397f2ed850778a6e5a21`，测试 SHA-256 `67e2730a432db076455a45140e98b2846889bbb866e2e4095f820e5d61ea5bec`。测试以低优先级与矩阵重放并发，单次约 4 秒。

这只是临时容量的工程原型，尚未实现或验证正式容量入口、正式局信号／异常恢复和最终包集成；也没有改变 `info`／`validate-l2` 状态。正式实现仍须在完整验收后处理本页所述的运行时版本边界。

## 隔离的入口及 wheel 候选

2026-11-20 13:19 在 `artifacts/l2-release-entry-candidate-20261120-v1/` 单独复制当时的包，基于实际 Runner 准备 `run-l2` 命令；当时没有修改矩阵隔离安装或源码入口。之后已将 v2 候选合入源码，矩阵隔离安装仍未修改。正式开关仍为关闭：必须显式选择诊断，且最多运行 8 tick。短诊断可使用内置正式容量或显式临时容量，但都标记为诊断，不计入标准矩阵。

候选支持种子、四队脚本角色、决策间隔、持久检查点、原输入前缀校验后续接、完整记录和从零重放。进入健康对局循环后收到 SIGINT／SIGTERM 时，它在下一个完整决策边界保存检查点；在重放期间收到信号则保留已导出的 trace，标记重放未完成。初始化、导出过程中或强制关机时不能保证即时保存，可能仍需使用此前已完成的检查点。赛程异常会保留活动检查点或已终局 trace 并报告失败；相关分支目前通过模拟 Runner 验证，尚未用真实标准长局验证。

[12 项候选测试](../../artifacts/l2-release-entry-candidate-20261120-v1/tests/test_l2_run_entry_candidate.py)通过，包含真实 3 tick 续接后 trace 与连续运行相同、`k=2` 决策边界续接、实际 SIGTERM 后恢复、模拟重放期间信号、篡改／不匹配检查点拒绝、策略故障及不完整重放不报告成功。原 L2 定义及回放的 11 项相关测试也在候选包下通过。测试、短构建及隔离安装使用低优先级与矩阵重放并发，可能轻微影响矩阵墙钟；最终两组测试约 25 秒，另有迭代及安装短测时间。

候选 [wheel](../../artifacts/l2-release-entry-candidate-20261120-v1/dist/bedwars_arena-0.1.0.dev0-py3-none-any.whl) SHA-256 `468045265528811b9cfcfe3beb65eaa5621a6544afc4ee55cdb2ce2200e04f00`。在仓库外的临时离线虚拟环境安装后，全部 108 个包文件与候选源码逐项一致，`info` 仍报告正式 L2 不可用，标准命令被拒绝；2 tick 短诊断和再次从零重放均通过。比较排除了不会打包的 `.DS_Store` 和 Python 缓存；首次包含 `.DS_Store` 的比较发现该差异，调整比较范围后通过。[独立安装报告](../../artifacts/l2-release-entry-candidate-20261120-v1/installed-validation/report.json) SHA-256 `8d174cfd50d3360afa38ff16090fcc8e1186b547e04a072c10a252a6b7779b66`。临时虚拟环境已清理，候选 wheel、短记录及报告保留在项目内。

候选入口模块 SHA-256 `c982ad023c7401b5b847da9013f4ff16336e9ef3b3edd59dc449a55c7ab8b06e`，候选 CLI SHA-256 `3566171c9b83b85fc9c5262ee64b5710b1d37037d5ebb66db9741b02ea9b5283`，入口测试 SHA-256 `3e6e699ff9e834c06f45d31851f84e1e569b26139bb26f7296c626197b8ee200`；候选包代码指纹为 `48ffd9bebdd30bc8ce1f904da4c6f74d9503a322cd67a4b00235e4ff39080b50`，不同于矩阵冻结指纹 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`。因此候选短测不能充当冻结矩阵的验证，旧 trace 也不能直接用新指纹重放。

上述 v1／v2 候选保留为历史对照，v2 的诊断部分已合入源码，但仍不是正式发行包。待矩阵与行为目标验收后，仍需审核标准局闸门及旧记录运行时、完成标准容量与异常恢复验证，重新构建源码包和 wheel，并复核完整项目、独立安装及文档。若当前矩阵未达到玩家归属破床目标，应如实报告并按已有授权处理后续预算，不能把诊断结果计入验收。

2026-11-20 离线源码包检查曾发现分发问题：当前文档包含指向本机 `artifacts/` 证据的链接，但源码包按约定不包含该目录，解压后原文件检查因断链失败；[复现结果](../../artifacts/l2-release-sdist-candidate-20261120-v1/before-link-check.json) SHA-256 `f2ec5e4312f71f6da0429162ab4e9d0c04ae37b171209aa71404b5aeef5c2002`。现已增加[源码包构建处理](../../setup.py)：只在源码包副本中将这类链接改为附本机路径及未随包提供的说明，保留工作区原文档和链接，也不放宽原有的断链检查。替换使用独立文件后原子替换，避免源码包构建时通过硬链接修改工作区文档。

[3 项新增打包及链接测试](../../tests/test_sdist_evidence_links.py)覆盖实际源码包、离线文件检查、硬链接隔离和普通断链仍被拒绝；原有 2 项分发检查也通过。实际源码包快照解压后文件检查通过，68 处本机证据引用标为未随包分发；从该包重建的 wheel 与工作区 107 个包文件逐项一致，在离线环境安装后使用原冻结指纹完整重放 2 tick 短记录。源码包快照 SHA-256 `e2fb85b322b533d317c5cc1bdd2f001e8be8d0f45fbbb267d1c22cc3feb4e3ec`，[验证报告](../../artifacts/l2-pc-sdist-link-repair-20261120-v1/report.json) SHA-256 `a48539882de1104ef07678c1488e2ae4679bbdd97e6b19c4314947d134dfb9bd`。快照构建时包含未提交的工作区文件，且早于本段文档更新，不是最终发行包；完整矩阵及正式入口完成后仍须重新构建验证。

## 旧记录的显式运行时重放

2026-11-20 先在 `artifacts/l2-release-entry-candidate-20261120-v2/` 加入 `replay-l2 --runtime-python`，后已合入源码。使用者可显式提供安装了兼容版本的 Python 可执行文件；该入口以 Python 隔离模式调用该环境原有的 `replay-l2`，由其按记录中的完整运行时身份验证并重放。不会从 trace 选择可执行文件，也不改写旧 trace 或冒充旧指纹。示例命令为：

```bash
bedwars-arena replay-l2 <记录目录> --runtime-python <旧环境的python> --json
```

旧环境仍须具有匹配的 Python 版本和旧包；选择 `--html` 时也使用**所选旧包**中的回放模板。已留存的[修复版旧 wheel](../../artifacts/l2-pc-viewer-wrap-sdist-20261115-v1/rebuilt-wheel/bedwars_arena-0.1.0.dev0-py3-none-any.whl) SHA-256 `37a8efc77d7dab4982ef0a3705d5fb1ca7046bf225363bdd2287bf5dadc18e7d`，其 Python／JSON 代码指纹为矩阵使用的 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`，并包含修复后的回放模板。不要假定任意旧环境都有修复版模板。

新候选 wheel 与该旧 wheel 分别离线安装到临时虚拟环境；在 Python 3.12.14 的旧环境生成 2 tick 短记录后，新环境直接重放因指纹不匹配而拒绝，显式指定旧环境则从零完整重放并生成 HTML。另有 4 项针对性测试覆盖后缀重放、先完整重放再导出、错误运行时或边界篡改不生成 HTML、已有文件不覆盖及不存在的解释器；候选入口和既有定义／回放共 23 项相关测试也通过。以上短测不替代已审计标准局的完整重放，也不证明未来机器具备兼容 Python。测试和离线短安装与矩阵重放低优先级并发，可能略微影响墙钟。

[候选 v2 wheel](../../artifacts/l2-release-entry-candidate-20261120-v2/dist/bedwars_arena-0.1.0.dev0-py3-none-any.whl) SHA-256 `f52b7c24b248653a0909936b6bdc786626ea2e96a4a472d5f3ab782fe9d6f524`，其代码指纹 `bd699cc3f94ae2d36ebb3969a543a3de2eda3dc2b28fd84d453f216962d4c4f3`。离线独立安装[报告](../../artifacts/l2-release-entry-candidate-20261120-v2/installed-validation/report.json) SHA-256 `47f36bcb7781b1c8855236f89621f91e9e777f19b0a1cd8bb7ad63c445a37543`，记录了两个运行时、短记录重放和导出结果；旧短记录及 HTML 与报告同目录保留。候选 CLI SHA-256 `2b81b076a77e3d2aacd62c63051310589722f727a6c67f7725ea7f5d0d20db15`，兼容测试 SHA-256 `5d3e642d2b48fe7d63ae770b9faa88c2a4bca02a510988a15756af77423ed69d`。v2 标准入口仍关闭、没有安装到运行中的矩阵环境，也不是最终发行包；正式整合后须重建并重新验证。
