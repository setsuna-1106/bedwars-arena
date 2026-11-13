# L2 S7 源码包与独立安装检查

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
