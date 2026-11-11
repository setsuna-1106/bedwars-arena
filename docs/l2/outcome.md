# L2：自然终局与赛程边界

> 阶段历史记录；后续实现与当前验收状态见[进度汇总](current-status.md)。

`L2MatchEngine` 在 S2–S5 的受控机制上接入自然淘汰、全局毁床和 Game End。它仍只接受显式 `temporary_test` 容量；尚未提供正式对局 Runner，`validate-l2` 继续返回 `simulation_available=false`。

- 参赛队伍按仍存活或等待复活的成员判断；仅剩一队为淘汰获胜，零队为同时淘汰平局。终局后世界和 episode 均拒绝继续推进或接收输入。
- 12000 tick 的 50 阶段先结算玩家破床，再由系统摧毁其余床；系统毁床不计入玩家归属。60 阶段死亡使用已经更新的床状态。
- 18000 tick 的 90 阶段先检查自然结果。仍有多队时，先比较可参赛人数、再比较有归属破床数；平分时保留最高分的并列队伍和每支参赛队的比较数据。赛程任务缺失或最终边界无结果会被校验拒绝。
- 对局边界分别返回 `terminated` 和 `truncated`；两者可以同 tick 为真。自然结果和截断后的最终授权观察可读取公开结果，`action_required=false`，动作掩码关闭；结果和公开引用随快照恢复。

`tests/test_l2_outcome.py` 覆盖 4→3→2→1、等待复活、真实同批互杀、同 tick 自然终局与时限、截断、Game End 胜出及并列、玩家破床先于全局事件、赛程任务缺失。12000／18000 tick 边界用明确标注的合成快照推进一 tick，**不代表已经运行过完整标准新局**。赛程及平局是本项目采用的实验约定，参考 BW-TIME-01，不能称为所有 Hypixel 模式的现服规则。

全项目 `scripts/check.py` 通过 262 项测试。独立 Python 3.12.14 环境中安装的 wheel 通过 8 项终局、6 项状态及 29 项 S2 测试；wheel SHA-256 为 `05d77a0f7a47a4b6a844e2333d8b3e8efc9e9038cd851d1b03487d02f325ed19`，包代码 SHA-256 为 `e30e4c8ab4068fdc9f01814c058f6c1eede3685003a876433faf81ae51f27da4`。本机 `artifacts/l2-outcome/wheel-final2/` 和 `wheel-final2-venv/` 保存 wheel 与独立环境，不进入 Git。

正式容量测量、四队脚本及完整 Runner、玩家视角回放、PPO 训练与 24 局标准矩阵仍未完成。
