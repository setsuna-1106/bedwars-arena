# PC L2 矩阵串行执行

2026-11-13 用户在单局实测后选择 **剩余 23 局 300 小时、串行 5 批**，批次为 3＋5＋5＋5＋5 局；这不改变 24 局目标和行为验收条件。完整已选清单及绑定的计划、审计与脚本哈希保存在 `artifacts/l2-pc-matrix-execution-20261113-v1/selection.json`，SHA-256 `7fbceaa1f3c15b40b8386ee9aa28c2537e74b256b23d2967b82eddc58f3eb8ce`。此前已审计的 `s53-blue-r1` 单独计入 1/24，不消耗新建的剩余预算账本。

首批为 `s53-red-r0`、`s53-green-r2`、`s71-yellow-r1`，均已通过无运行预检。预算账本 `artifacts/l2-pc-matrix-execution-20261113-v1/budget.json` 绑定原候选计划，额度 1080000 秒；它按串行受监督的案例运行、记录导出及完整重放累计时间，批间空闲和单独审计不计入。正在运行的本次尝试在结束前尚未计入 `consumed_seconds`，不可把显示的已提交余额当作实时剩余额。预算耗尽会停止当前受监督进程，未保存进度可能丢失。

首局 `s53-red-r0` 于 2026-11-13 21:14:49（北京时间）由预算监督器启动。原进程最后记录 tick 2400、未终局、截断或故障；WSL 于 21:36:59 关闭，同一 session 的监督器、驱动和监测器均收到终止信号。原目录 `cases/s53-red-r0/` 的最后可用检查点为 tick 2000，保存了 2000 轮和帧，运行时、定义及末边界哈希经只读检查一致；检查点 SHA-256 `88dfd66d9f93d0ee7faa3792887953de3aa713fc0bd52d7729220ce8bc4c8e97`。静态检查不能替代从零验证此前所有帧。

新 boot 下核对原进程已消失、保存了原账本和关机日志证据；原监督器和驱动所属 session 在 21:36:59.281935 已停止，故以 21:37:00 为终止上界、向上取整，将中断尝试保守计入 **1331 秒**。`runs/s53-red-r0/shutdown-reconciliation.json` 保存证据，`budget-before-shutdown-reconciliation.json` 保留原账本；这不是将断电期间都计为运行。账本在同一文件锁内结算后，2026-11-13 22:57:20 从上述检查点启动同一案例的续接，输出到 `cases/s53-red-r0-resume2000/`。驱动从 tick 0 核验保存前缀后，于 23:13 发布 tick 2000 的续接起点，随后已推进到至少 tick 2500，未终局、截断或故障；续接元数据中的配置和运行时与原计划一致。原 tick 2000 之后至最后观测 tick 2400 的进度已重新计算，该在途局尚未完成最终完整重放与审计。

原运行与续接在 tick 2000–2400 的 9 个共同进度点，终止、截断、故障标记及实体、任务、消息和请求计数均一致；这只是进度计数核对，不证明完整世界状态一致。续接写出的 tick 2500 检查点已保存硬链接 `runs/s53-red-r0-resume2000/checkpoint2500.json`，SHA-256 `a382c1a62627e931591134f2560804da010d345a447c613925ea6de281d981fa`；只读检查确认 2500 轮、2500 帧、末边界哈希及运行时／定义一致，已保存轮次无策略故障或备用动作。检查结果 `checkpoint2500-inspection.json` SHA-256 `f67378fb70f560e1ad3672ed850ace411008b5d845d8e19ab0a16f6d25a9c9c3`。检查以低优先级与对局并发约 0.17 秒，属于运行期间负载；它不代替最终从零重放。

tick 4500 检查点的 4500 轮、4500 帧、末边界哈希和运行时／定义经只读检查一致；四张床当时均存在，已保存事实包含 67 次玩家死亡、66 次复活，没有破床事实，策略故障和备用动作均为零。死亡不等同永久淘汰；这些中局记录尚未经过该局最终完整重放，不能当作最终结果或推断其他案例。硬链接 `runs/s53-red-r0-resume2000/checkpoint4500.json` SHA-256 `610055bc2d976659c76540016184a66ff208f2072eec12618f1a63f97514af92`，检查结果 `checkpoint4500-inspection.json` SHA-256 `6bf8bbfe33bea7b614c8eeaf140c51261231c62d26e9af6bf66fad2122e8bbe5`。检查以低优先级与对局并发约 0.37 秒，另有两次只读结构／会话查询，属于该局运行期间负载。

tick 6500 检查点经相同只读检查，确认 6500 轮、6500 帧、末边界哈希及运行时／定义一致；四张床仍在，已保存事实含 102 次死亡和 102 次复活，未见破床事实、策略故障或备用动作。该中局检查不代替最终完整重放或矩阵验收。硬链接 `runs/s53-red-r0-resume2000/checkpoint6500.json` SHA-256 `b2befe94cea20996558e1b53831d43c6a94a6580c663efe1319da8d367cf8eb7`，检查结果 `checkpoint6500-inspection.json` SHA-256 `e27b698213d072d0e87c35c231c0b2759f51774313a733710a0abfcae7ce58a9`；检查低优先级并发约 0.51 秒，属于运行期负载。

协调器于 23:01:35 启动并观察续接监督器；在首局正常结束、从零完整重放并核对 trace 哈希后，自动用已审计的 `s53-blue-r1` 及续接结果生成 `audits/after-s53-red-r0.json`。随后严格按用户批准的 3＋5＋5＋5＋5 清单串行运行，每局先核对账本、完整重放和累计审计，再启动下一局，并保存每批审计摘要。`coordinator/launch.json` 与 `coordinator/status.json` 保存进程身份及最近状态；账本的 `consumed_seconds` 不包括当前仍在运行的尝试。协调器遇到故障、截断、备用动作、预算耗尽、审计失败、变化的计划或脚本、未知存活状态、重复输出及未解决的 `in_flight` 时停止，不自行重试。WSL 停止或重启会终止这些进程，旧 PID 或状态文件不证明仍在运行。

旧协调器使用命令行子串识别长局回放，离线测试发现，查看该脚本的无关进程也可能触发误报并使协调器停止。修正版只将回放脚本作为实际执行入口的进程视为回放工作进程；8 项合成进程表检查覆盖读取器、其他 Python 脚本、正在运行和暂停的回放等情况，原版在最初 5 项检查中有 3 项读取器／参数误报，修正版全部通过。已同时复核原有 5 项批次与预算检查、5 项生命周期检查及真实在途对局的只读预检。

2026-11-13 23:40（北京时间），核对 boot、进程启动时刻、父子关系和在途账本后，仅停止旧协调器与资源采样器，随后启动修正版协调器并恢复采样；原预算监督器和对局驱动保持同一进程，账本仍为同一在途案例。切换证据位于 `coordinator-v2-handoff-intent.json` 和 `coordinator-v2-handoff-stopped.json`，旧状态与采样分别保存在 `coordinator-v1-retired/` 和 `resource-monitor-v1-retired/`；新采样峰值从切换后重新累计，不能单独代表全程。修正版 `artifacts/l2-pc-serial-coordinator-20261113-v2.py` SHA-256 `52579e9c300e22f8cb871e6bc0758e75ca40714c7daff0ad514f86853d4ea81d`，进程识别测试 `artifacts/l2-pc-coordinator-process-filter-tests-20261113-v1.py` SHA-256 `7beebd399362f2d6b764e2fea186c35f0ea184cba0446bb350f7bfcac30e12af`。

修正版运行后，另启动一个仅休眠、把回放脚本路径作为普通参数的真实 Python 进程；在该进程存活期间，协调器成功发布后续状态、原案例保持在途，检查没有启动新对局。结果 `coordinator-v2-live-filter-check.json` SHA-256 `a749d385ea0d259a1f8d00644a38f1ba9a73fa1543c8fd5330fa1d750f6c29ed`；该检查针对无关进程误报，不代替真实回放与对局并行时的判断。

原首局启动脚本 `artifacts/l2-pc-first-batch-launch-20261113-v1.py` SHA-256 `d9a862ff82f704f985a0b864ea41e5b33073125fa1c163fea047dc6fcf0d5a8a`，原监测脚本 `artifacts/l2-pc-first-case-monitor-20261113-v1.py` SHA-256 `181222e586d52ac71312e3641c4b5c24d1cf3b0c082af5be736ddfe07f5ac662`。关机结算脚本 `artifacts/l2-pc-reconcile-first-shutdown-20261113-v1.py` SHA-256 `3bd53cf0cb5f313b0aa3fc2af777b0f8fc9154a8e2ad8c331feff997d65cdfc2`；续接启动脚本 `artifacts/l2-pc-resume-first-after-shutdown-20261113-v1.py` SHA-256 `49b45c34712b9589765fa1f68b8bcc958d11a08a875de937999a3ddbe3620f05`。协调器 `artifacts/l2-pc-serial-coordinator-20261113-v1.py` SHA-256 `be23f6386f77ebe15065e1aa50e5806861676d1586f7fe0034bfdcfadcbd213a`，其 5 项离线检查覆盖选定顺序、中断预算、审计拒绝条件、完整五批模拟和审计失败停止；测试不启动对局，也不替代实际案例审计。

另以合成子进程对象对协调器执行 5 项生命周期检查：首局只有完整验证后进入审计；在途或未完成记录阻止审计；下一局仅发起一次；已有输出阻止启动；监测异常触发子监督器停止处理。测试脚本 `artifacts/l2-pc-serial-coordinator-lifecycle-tests-20261113-v1.py` SHA-256 `e88740f59a6ffaa20fba699568367c6f1e3284b868d2eb50e53f84457f592dc2`。该检查不启动真实对局，其模拟进程也不证明真实操作系统信号链路；预算工具先前有独立的真实子进程终止测试。

2026-11-13 23:08（北京时间）起另启动只读资源采样，按 30 秒记录协调器、当前监督器与其驱动的进程身份、CPU 时间、驻留内存和系统可用内存，位置为执行目录的 `resource-monitor/status.json` 与 `samples.jsonl`。采样器核对 boot ID、进程启动时刻和父子关系，不启动或恢复对局；协调器退出或 WSL 关闭后不能凭旧文件认定仍在监测。采样可能错过进程或峰值，进程的 `VmHWM` 为该进程已报告的高水位，并非整批或并发上限。采样脚本 `artifacts/l2-pc-matrix-resource-monitor-20261113-v1.py` SHA-256 `b9684d9fee9b47b3616685abb66593808d9b72958610392dc2a4f0622bc92bdb`；两项离线检查覆盖 PID 复用及父进程不匹配。

独立的[长局界面导出](pc-long-viewer-validation.md)曾为串行矩阵暂停，并在同次 WSL 关闭时终止；尚无完整长局 HTML。它不属于矩阵预算，后续须重新安排验证。
