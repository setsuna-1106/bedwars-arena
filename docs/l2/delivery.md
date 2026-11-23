# L2 交付说明

本页中的 `artifacts/` 链接指向本机实验与安装包；这些文件按项目约定不随 Git 仓库上传。

2026-11-23 用户决定跳过本次交付的玩家归属毁床验收，范围见 [0028](../decisions/0028-l2-bed-acceptance-waiver.md)。最终源码包、独立安装、完整检查与短场景验证的实际结果见[本次验证报告](../../artifacts/l2-release-verification-20261123-v1/result.json)；该报告不把短测算作标准全局。

## 当前版本验证与安装包

源码包中的当前代码经仓库外 wheel 独立安装后运行 `scripts/check.py`，**689 项测试通过、无跳过**；安装内容、源码包和 wheel 的 108 个包文件逐项一致。[完整检查报告](../../artifacts/l2-release-verification-20261123-v1/result.json)记录代码指纹 `1651a2f3a015af9c675017e348c471481ca86b7af853c4ebc2385901a1c3ea4c`、检查日志及范围。该环境使用相同的系统 Python 3.12.14，构建和 NumPy 依赖从本机离线复制，不代表其他 Python 版本或设备的验收。

安装版的标准配置从 tick 0 运行至 tick 3 并主动停止；从 tick 1 恢复与连续运行的检查点一致。另一个 3 tick 诊断完整重放并导出界面，Chrome for Testing 中通过世界、12 个玩家视角、逐步、时间轴和播放／暂停检查；[浏览器报告](../../artifacts/l2-release-verification-20261123-v1/browser-host-check/result.json)。PPO 使用两轮各 6 条样本完成更新、保存、恢复、再次更新和冻结评估，两条 2 tick 截断训练记录从零重放。旧运行时的两 tick 记录在新版本直接重放时被拒绝，指定匹配的旧运行时后通过。

上述标准前缀是主动停止的短测试，不是新版完整标准局。完整测试使用的源码包先于本文最终结果的文字更新构建；[最终源码包与 wheel](../../artifacts/l2-delivery-final-20261123-v1/dist/)在更新文档后重建，包代码与上述通过完整检查的 wheel 逐项相同；最终安装与文件检查详见[重建报告](../../artifacts/l2-delivery-final-20261123-v1/report.json)。

## 现有标准矩阵

[原矩阵审计](../../artifacts/l2-pc-matrix-execution-20261113-v1/parallel-second-shutdown-recovery-20261122-v1/audits/after-s71-yellow-r2.json)已覆盖 24/24：20 局互相淘汰平局、4 局淘汰胜利、0 次玩家归属毁床，且没有策略故障、备用动作、赛程故障或外部截断。[覆盖报告](pc-matrix-coverage.md)记录 2 个种子、4 个基地标签和 3 个席位轮换；24 局只有 9 组实际输入序列，固定玩家处理顺序不能用于证明公平性。

原始审计的 `matrix_target_met: false` 反映豁免前的条件，历史文件保持不变；跳过玩家毁床项后，其余矩阵条件已满足。这不是玩家毁床成功的证据。后来单独运行的候选局不并入原矩阵。

## 运行时边界

原矩阵在代码指纹 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1` 的冻结运行时执行；当前版本包含后来的 Runner 故障采集修复、正式入口及其他变更，因此已有矩阵和长局界面证据不代表当前代码逐字节的标准全局验证。旧记录须由匹配的旧运行时重放；`replay-l2 --runtime-python` 可显式选择该环境，不能绕过身份校验。

玩家拆床机制仍可用，已有受控预置和恢复测试；标准矩阵为零并不等于通过标准局玩家毁床验收。回放与 PPO 的已有证据分别见[浏览器验证](pc-long-viewer-validation.md)和[训练说明](s6-training.md)；短训练不证明策略强度。L1 地图边缘有[已知问题](../l1/map-edge-known-issue.md)。

## 标准入口

`bedwars-arena run-l2 --output <新目录> --json` 使用登记的定义和正式容量运行标准开局，外部时限固定为 20000 tick；运行和最终完整重放可能耗时很长。`--stop-after` 可在决策边界保存检查点，另选新输出目录以 `--resume` 续接。显式的 `--diagnostic --episode-limit 2` 是短截断诊断，不计入标准矩阵。标准运行拒绝自定义预置、定义和容量；这些仅用于显式诊断。
