# L2 S7 源码包与独立安装检查

源码包此前缺少 L2 示例、测试辅助文件和文档引用的数据；[清单](../../MANIFEST.in)将文档／报告、schema、示例、测试辅助文件、检查脚本与 Makefile 一并纳入，并排除缓存和本机实验产物。`scripts/check.py` 在仓库中仍检查存在的 `AGENTS.md`；源码包不要求携带该文件。检查会校验 `artifacts/README.md`，不会把本机生成的中间结果和解压副本当作项目文档检查。

验证从本机源码包解压，在仓库外重新构建 wheel 并安装到独立 Python 3.12.14 环境；包代码 SHA-256 为 `f7db4d8f7ede20e4f5c831d46ccb9520a4ec53749f2184f872ed1993730d2cd5`。无 NumPy 的干净环境运行解压后 `scripts/check.py`，共 562 项测试通过，其中 19 项训练测试按可选依赖明确跳过；另一个安装 NumPy 2.3.5 的独立环境通过这 19 项 L1/L2 训练测试。CI 的训练任务现在也分别运行 L2 编码和 PPO 测试。

独立安装的 `validate-l2 --json` 成功校验定义，仍保留 `simulation_available=false` 的交付状态；通过 `replay-l2` 对[受控联调](s7-joint-controlled.md)从 tick 2 验证后缀，并在导出 HTML 前从 tick 0 验证全部 6 tick。实际在 Microsoft Edge 打开本地 HTML，检查九岛全局视图、12 个玩家视角选项、`red_3` 玩家视角、逐 tick 前进以及 tick 1 匿名陷阱报警；该样例为预置短场景，不代表标准局。完整世界诊断文件含全知状态，不应当作玩家观察分发。

`artifacts/l2-distribution-v4/` 保存实际完整检查和训练测试日志；`artifacts/l2-distribution-v5/` 的源码包只在该版本上增加 Makefile，随源码重建的两个 wheel 内部 112 项内容逐项一致，且源码包的文件与 Markdown 链接检查通过。v5 源码包 SHA-256 为 `bafb71cdc510cc61745d7b6f2a2354534f85efc11f87d427dcfcaaa8ffd2c3e8`，其 wheel SHA-256 为 `b4eee1c59a66923bb3fb2e9601664e9b7b148b4387be25d2a8d0209ce5ab576c`。源码包内容测试还核对了关键脚本及测试辅助文件存在，并排除了 `artifacts/` 和 Python 缓存。

这些本机包按当时工作区构建，包含工作区原有尚未提交的 README／规划文档，不能当作纯 Git 提交构建或公开发行物。标准局首跑当时仍在原版本运行，随后已完成并单独[审计](first-standard-result.md)；24 局矩阵及最终 L2 入口状态尚未由本分发检查证明。

后续加入[攻床抽查探针](bed-approach-analysis.md)后，源码包测试也检查探针、对应测试和说明均进入 sdist。测试依赖可选的 `build` 命令：仅有生成的 `build/` 目录并不代表 `python -m build` 可用，现检查其实际模块入口。未安装该工具的环境正确跳过源码包构建项；安装后实际构建并验证内容通过。此检查不替代标准矩阵验收。
