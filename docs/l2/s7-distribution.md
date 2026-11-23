# L2 S7 源码包与独立安装检查

2026-11-23 05:21：包含新增经济测试的隔离源码包执行 `scripts/check.py`，**676 项通过、无跳过**；[结果](../../artifacts/l2-current-after-economy-sdist-20261123-v1/result.json) SHA-256 `f28d41c27abb4a5c38f494f779b5dc5b181ee94fc1f885541eefdd8eccafe4c2`，[日志](../../artifacts/l2-current-after-economy-sdist-20261123-v1/check.log) SHA-256 `c0c6b5d4dbd7f65ba79ea56dc24a2bef3ff35e27a740da47028a9e6764195c97`。结束时 221 个源码／测试文件与工作区一致，包内文档为准备时快照；CLI 使用隔离源码而非最终独立安装。检查低优先级与备选重放并发，负载未隔离；标准矩阵及最终交付仍待验收。

2026-11-23 04:29：从测试隔离修复后的源码包仓库外重建 wheel，并离线安装到独立环境；108 个包文件与当前源码及 wheel 逐项一致，安装文件不与源码共 inode。安装版 L1／L2 定义校验、三 tick 诊断、检查点续接和从零完整短重放通过；[报告](../../artifacts/l2-safe-sdist-installed-20261123-v1/report.json) SHA-256 `cd4b3472549edfbf3e351347236abac32ab9b15e5b2c5ea2c40055a266b75f94`。使用相同系统 Python，未重跑可选 NumPy 训练；源码包文档是构建时快照，标准局和最终发行仍待验收。

2026-11-23 04:24：测试隔离修复后的源码包完成 `scripts/check.py`，**675 项通过、无跳过**；[结果](../../artifacts/l2-safe-sdist-tests-20261123-v1/result.json) SHA-256 `5b6764bbb465eac8c43c36f346b2e58a2d578e19da6d6268d86ac3ffaef1e4d9`。包内 **221 个源码／测试文件**与检查完成时的工作区一致；04:37 新增经济测试不在其中，包内文档是构建时快照，CLI 使用隔离源码而非最终独立安装。最终包仍须待矩阵及其余验收后重建。

2026-11-23 04:17：源码包测试原先直接在工作区构建，会改写生成的 `src/bedwars_arena.egg-info`；现改为复制到临时目录构建，并验证源元数据不变。[源码包内容测试](../../tests/test_distribution_contents.py)与[证据链接测试](../../tests/test_sdist_evidence_links.py)共 **7 项通过**，[结果](../../artifacts/l2-safe-sdist-tests-20261123-v1/worktree-targeted-result.json) SHA-256 `3e9323cbc262b52e5fead10df4c83ff9d41f90d3da27c571c2daab29340e615d`。修复前完整检查 **673 项通过**；该时点修复后完整复查在途，随后已完成（见 04:24 记录）。最终包仍须在矩阵和其余交付验收后重建并独立安装。

2026-11-21 针对隔离攻床候选，使用本地缓存离线安装候选 wheel 与 NumPy 到仓库外新环境，核对候选包文件和 NumPy 无外部链接／源文件硬链接，并完成两轮短 PPO 保存续接与完整短重放；临时安装环境已清理，证据、适用范围及运行时边界见[入口与运行时准备](pc-final-entry-readiness.md)。最终包仍须在矩阵和行为目标验收后重建。

2026-11-20 诊断入口并入源码后，全项目检查 662 项测试通过；重新构建源码包并在仓库外重建、独立安装 wheel，108 个包文件与源码逐项一致，正式标准入口仍关闭，短诊断、旧运行时短记录重放及最小 PPO 续接均通过。NumPy 由既有环境符号链接复用；源码包和报告只是未提交工作区的时点快照，详见[入口与运行时准备](pc-final-entry-readiness.md)。

2026-11-20：本机 `artifacts/` 证据链接曾使不含该目录的源码包在解压后报断链。现通过[构建处理](../../setup.py)仅在源码包内将这些链接转为附路径的未分发说明；源码文档保留原链接，普通断链检查不放宽。新的源码包快照在离线环境通过文件检查及重建 wheel／短记录重放；快照和限制见[最终入口准备](pc-final-entry-readiness.md)。最终包仍须在矩阵验收后重新构建。

源码包此前缺少 L2 示例、测试辅助文件和文档引用的数据；[清单](../../MANIFEST.in)将文档／报告、schema、示例、测试辅助文件、检查脚本与 Makefile 一并纳入，并排除缓存和本机实验产物。`scripts/check.py` 在仓库中仍检查存在的 `AGENTS.md`；源码包不要求携带该文件。检查会校验 `artifacts/README.md`，不会把本机生成的中间结果和解压副本当作项目文档检查。

验证从本机源码包解压，在仓库外重新构建 wheel 并安装到独立 Python 3.12.14 环境；包代码 SHA-256 为 `f7db4d8f7ede20e4f5c831d46ccb9520a4ec53749f2184f872ed1993730d2cd5`。无 NumPy 的干净环境运行解压后 `scripts/check.py`，共 562 项测试通过，其中 19 项训练测试按可选依赖明确跳过；另一个安装 NumPy 2.3.5 的独立环境通过这 19 项 L1/L2 训练测试。CI 的训练任务现在也分别运行 L2 编码和 PPO 测试。

独立安装的 `validate-l2 --json` 成功校验定义，仍保留 `simulation_available=false` 的交付状态；通过 `replay-l2` 对[受控联调](s7-joint-controlled.md)从 tick 2 验证后缀，并在导出 HTML 前从 tick 0 验证全部 6 tick。实际在 Microsoft Edge 打开本地 HTML，检查九岛全局视图、12 个玩家视角选项、`red_3` 玩家视角、逐 tick 前进以及 tick 1 匿名陷阱报警；该样例为预置短场景，不代表标准局。完整世界诊断文件含全知状态，不应当作玩家观察分发。

`artifacts/l2-distribution-v4/` 保存实际完整检查和训练测试日志；`artifacts/l2-distribution-v5/` 的源码包只在该版本上增加 Makefile，随源码重建的两个 wheel 内部 112 项内容逐项一致，且源码包的文件与 Markdown 链接检查通过。v5 源码包 SHA-256 为 `bafb71cdc510cc61745d7b6f2a2354534f85efc11f87d427dcfcaaa8ffd2c3e8`，其 wheel SHA-256 为 `b4eee1c59a66923bb3fb2e9601664e9b7b148b4387be25d2a8d0209ce5ab576c`。源码包内容测试还核对了关键脚本及测试辅助文件存在，并排除了 `artifacts/` 和 Python 缓存。

这些本机包按当时工作区构建，包含工作区原有尚未提交的 README／规划文档，不能当作纯 Git 提交构建或公开发行物。标准局首跑当时仍在原版本运行，随后已完成并单独[审计](first-standard-result.md)；24 局矩阵及最终 L2 入口状态尚未由本分发检查证明。

后续加入[攻床抽查探针](bed-approach-analysis.md)后，源码包测试也检查探针、对应测试和说明均进入 sdist。测试依赖可选的 `build` 命令：仅有生成的 `build/` 目录并不代表 `python -m build` 可用，现检查其实际模块入口。未安装该工具的环境正确跳过源码包构建项；安装后实际构建并验证内容通过。此检查不替代标准矩阵验收。

## PC 迁移后的独立安装复核

2026-11-13 在 PC 上从工作区构建 sdist，再在仓库外的临时目录解压、重建 wheel 并安装到独立 Python 3.12.14 环境。sdist SHA-256 为 `a9ad92316fe2c1b3f4d94b4202c4a6f9bb600258927093e43c9c1927a56436ae`，仓库外重建 wheel SHA-256 为 `6a71ed7847b93b7bc9bf03c0d72f8d1997de63881513e36e3d70d719d2ca94bc`；该 wheel 的 107 个包内文件与当前候选 wheel 逐项一致，安装后的代码 SHA-256 为 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`。两个 wheel 的文件级 SHA-256 不同，不把它们称为字节相同。

在解压的源码包中，用该独立安装运行定义、边界隔离、攻床窗口、伤害、矩阵预算、训练编码和 PPO 共 36 项针对性测试，全部通过；源码文件／链接及安装后 CLI 检查也通过。独立环境从本机缓存安装 NumPy 2.3.5 后，以临时容量及 2 tick 截断完成一次 PPO 更新、保存／恢复、再更新和两次冻结评估；每次各 6 条样本、0 次备用动作，评估前后模型哈希一致，两条训练记录均从 tick 0 完整重放。此短测不证明策略强度，也不计入标准矩阵。

源码包、仓库外重建 wheel 副本、测试日志及训练记录保存在 `artifacts/l2-pc-distribution-20261113-v1/`；仓库外临时环境可能被清理。构建时 HEAD 为 `f51ff66b084b34fdc46719a2f62441700f040970`，并包含原有未提交的工作区文档，因此不是纯 Git 提交构建。上述构建与短测与正在计时的标准局并发，首局墙钟负载没有隔离。

## 长局回放文字修复后的包快照

2026-11-15 对[长局浏览器验收](pc-long-viewer-validation.md)发现的终局结果文字截断做 CSS 修复后，重新构建源码包快照，SHA-256 `43cb64c15d32baac34d42b225762bf43a42be8a6a476cfb164db9a2976244ebf`。包内包含修复后的模板、持久导出脚本及测试，并排除本机实验产物与缓存；从该包在仓库外重建 wheel，112 个包内文件与直接构建并完成 6 项回放测试的 wheel 逐项一致。重建 wheel SHA-256 `37a8efc77d7dab4982ef0a3705d5fb1ca7046bf225363bdd2287bf5dadc18e7d`，隔离安装后的 Python／JSON 代码指纹仍为 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`，模板为修复版；这不修改正在运行的冻结矩阵环境。包与构建日志位于 `artifacts/l2-pc-viewer-wrap-sdist-20261115-v1/`，快照中的文档反映构建时状态，最终交付仍须随矩阵结果更新。
