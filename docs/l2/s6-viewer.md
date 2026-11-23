# L2 S6：授权观察回放

2026-11-23 07:41：修复后候选的 45 tick 截断受控记录已从零重放并在真实浏览器检查世界与 12 个玩家视角、时间轴、播放／暂停，以及 tick 41 的玩家归属破床事件；[报告](../../artifacts/l2-fixed-candidate-browser-control-20261123-v1/report.json) SHA-256 `7c157813d3c7a53d400893083e072b37907f7128cf78e882c4102726ef5de08f`。短记录不能替代候选标准长局界面验收。

> 阶段历史记录；后续实现与当前验收状态见[进度汇总](current-status.md)。

`replay-l2` 先按内部 trace 的原始输入完整重放，核对运行时、定义、每轮 12 席观察哈希、事实和完整边界；通过后可生成单文件离线回放。界面提供完整世界诊断视角和 12 个玩家视角、暂停／播放、逐 tick、时间轴、缩放和跟随。地图显示九岛、床、建筑材料、箱子、箭、TNT 与掉落物；效果、箱子及过滤后的反馈可在详情中查看。

玩家视角使用实际决策边界的观察，不在页面另算可见性或伤害。`decision_interval>1` 时，非决策 tick 展示并标记上次实际观察的 tick；最终边界若没有新的策略观察也沿用上一帧。地图上的未知区域保持暗色，队友位置按规则中已授权的队伍信息显示。完整世界的内容只用于本地诊断：**整个 HTML 包含全知数据，不是安全的玩家下载或策略输入**。

```sh
venv/bin/bedwars-arena replay-l2 artifacts/l2-viewer-showcase-v1 \
  --from-tick 3 --html artifacts/l2-viewer-showcase-v1/replay-repeat.html --json
```

`--from-tick` 只校验指定已索引快照之后的后缀；使用 `--html` 时仍从起始边界完整验证才能导出，报告中的 `html_verified_from_tick` 单独说明此点。记录必须由匹配的代码／依赖环境读取，不能通过修改哈希绕过；已生成的 HTML 可独立离线打开。

本机受控样例通过 [展示脚本](../../examples/l2-viewer-showcase.py) 生成，预置材料、箱内铁、隐身敌人、箭和 TNT，在 12 tick 外部截断，不代表标准局。Mac 上以 Microsoft Edge 打开 `artifacts/l2-viewer-showcase-v1/viewer-v3.html`，实际检查了九岛、全部席位选项、玩家视角、逐 tick、播放／暂停、跟随缩放、未知区域和可见实体；`red_2` 的观察不显示隐身的 `blue_1`。从 tick 3 重放 9 tick 一致，HTML 导出另从 tick 0 验证了全部 12 tick。

当前导出格式为 schema 2：团队可见格和玩家观察以决策边界之间的变化保存，视野中消失的格子也明确移除；回退时从缓存重建实际收到的观察。逐帧测试将 12 名玩家的还原结果与引擎原始观察逐项比较。相同受控样例的 HTML 从约 2.3 MiB 降到 307 KiB；这只是短样例的文件大小，不代表长局的压缩率。Mac 上用 Edge 打开 `artifacts/l2-viewer-delta-showcase-v1/viewer.html`，检查了 `red_2` 视角、跟随、向前至 tick 5 再回退至 tick 3，以及相应观察和决策轮显示。先前已导出的 schema 1 HTML 仍可离线打开。

schema 2 的全项目检查通过 321 项测试；独立 wheel 在仓库外通过 6 项回放测试，对上述样例从 tick 3 重放 9 tick，并从 tick 0 完整验证后重新导出 HTML。wheel SHA-256 为 `030262884b55275f1d0e9513b7596f1fae0b31972fd48efe508195d4f2208b70`，包代码 SHA-256 为 `3729864e0e07e83f624f620d2479ddb4d23eea8b4afa94e4c6413949b57e8ce2`，安装包和环境保留在 `artifacts/l2-viewer-delta-final/`。

全项目 `scripts/check.py` 通过 300 项测试。独立 Python 3.12.14 wheel 环境在仓库外通过 5 项回放测试，并成功对上述样例执行后缀验证与完整 HTML 导出。wheel SHA-256 为 `0139c2e8a97dbe555436ebca268481ffd62cade036bf90008694bdd345a81aef`，包代码 SHA-256 为 `a858c1012c2ed0aa35cc2bf984f2b33e91f723b4b9a81582567db1c455ab18a0`，安装包和环境保留在 `artifacts/l2-s6-viewer-final/`。

本实现将导出帧和观察保存在内存并打包进 HTML；尚未验证长局的内存、文件大小与渲染性能。F8 最小训练闭环见 [S6 训练说明](s6-training.md)；正式容量、完整新局和 24 局矩阵仍未完成，`validate-l2` 继续报告正式完整对局不可用。

## 当前候选运行时复核

代码 SHA-256 `43fe6bc161fe0bbaed7381fe3d3e02a4e5d7334d96a401c188f9c289a06694c2` 的独立 wheel 环境，对[当前 PPO 短训练](s6-training.md#当前候选运行时复核)的首局从 tick 0 完整重放并导出 `artifacts/l2-current-ppo-smoke-v1/replay.html`；2 个 tick 全部一致，对局按外部上限截断。该文件约 249 KiB，SHA-256 为 `92b4f023960d877001ee68900cd7ffd47d94c134a3bfee752e5ee888ca4caadb`。独立安装环境中的 6 项回放测试通过，包括 12 个玩家观察还原、逐帧差分和导出前的完整校验。

先前使用 Edge 检查时未取得画面及控件，无法完成当时的视觉复核。随后通过仅提供该文件的本机临时服务，在应用内浏览器实际显示了当前候选版的完整世界和玩家视角：逐一选择了 12 个席位并核对观察时刻，检查了 `red_1` 前进至 tick 1、tick 2 沿用 tick 1 观察，以及切换至 `green_2`。浏览器页面使用完毕后，本机临时服务已关闭。

为检查有足够时长的播放／暂停，使用同一候选 wheel 重新生成受控样例 `artifacts/l2-current-viewer-showcase-v1/`。它含预置材料、箱子、隐身玩家、箭、TNT 和掉落物，并有一次脚本故意触发的备用动作；12 tick 后外部截断，**不属于标准局或无故障率统计**。独立命令从 tick 0 完整重放 12 tick，trace SHA-256 为 `aa22afd858d8ec8b39830f6efef10e8fbe107ce237e7ba273ed220f1313aa719`，HTML SHA-256 为 `04c4ba41216ea6e523b517750d54ad0388df7644200b261aaf9fd31568c2186b`。

应用内浏览器通过本机临时服务显示该样例，检查了全局地图、`red_2` 局部视野、跟随放大、播放后在 tick 2 暂停并保持 600 ms，以及前进到 tick 3、回退到 tick 2；控制台未报告警告或错误。另从该记录还原的 tick 0 `red_2` 观察中，隐身的 `blue_1` 不在可见敌人列表，箭、TNT 和地面物品位于可见对象中。该验证覆盖当前候选版的短记录界面，不代表已验证长局 HTML 的资源消耗或渲染性能。

状态 JSON 校验优化后，使用代码 SHA-256 `36e435a628167b18ad9492bb023fa29bf61afbb9636b8ae9ada2559bd3395ef3` 的独立环境重新生成 12 tick 受控样例和 2 tick PPO 回放，均从 tick 0 重放通过。新文件分别位于 `artifacts/l2-json-viewer-showcase-v1/viewer.html` 和 `artifacts/l2-json-ppo-smoke-v1/replay.html`；逐字节比较确认它们分别与上文已在浏览器检查的对应 HTML 相同，SHA-256 仍为 `04c4ba41216ea6e523b517750d54ad0388df7644200b261aaf9fd31568c2186b` 和 `92b4f023960d877001ee68900cd7ffd47d94c134a3bfee752e5ee888ca4caadb`。此次对新文件没有另做浏览器点击；浏览器证据来自内容完全相同的先前导出。

建设脚本更新后，代码 SHA-256 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1` 的独立环境再次完整重放并导出同两种短样例，分别位于 `artifacts/l2-builder-viewer-showcase-v1/viewer.html` 与 `artifacts/l2-builder-ppo-smoke-v1/replay.html`。两份文件分别与上文已检查的对应 HTML 逐字节一致；这次没有重复浏览器点击，也不证明长局渲染性能。

迁移到 PC/WSL 后，以相同代码指纹的独立环境重新从 tick 0 验证上述 12 tick 受控样例并导出 `artifacts/l2-pc-viewer-showcase-reexport-20261113-v1.html`，输出与上文已在浏览器检查的 HTML 逐字节一致，SHA-256 为 `04c4ba41216ea6e523b517750d54ad0388df7644200b261aaf9fd31568c2186b`。该样例仍按外部上限截断且含故意触发的备用动作；此次没有在 PC 浏览器中重复点击，也不验证长局导出或渲染性能。低优先级命令耗时 1.79 秒、进程最大驻留内存 40340 KiB，与候选标准局的最终重放并发，须计入计时负载说明。

PC 候选标准局完成审计后，曾开始[长局导出验证](pc-long-viewer-validation.md)，旧进程在 WSL 关闭时终止；后续持久前缀续接已完成长局导出，并在修复终局文字截断后通过浏览器复验，当前证据和限制见该记录。
