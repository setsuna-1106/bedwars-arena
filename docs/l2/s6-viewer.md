# L2 S6：授权观察回放

`replay-l2` 先按内部 trace 的原始输入完整重放，核对运行时、定义、每轮 12 席观察哈希、事实和完整边界；通过后可生成单文件离线回放。界面提供完整世界诊断视角和 12 个玩家视角、暂停／播放、逐 tick、时间轴、缩放和跟随。地图显示九岛、床、建筑材料、箱子、箭、TNT 与掉落物；效果、箱子及过滤后的反馈可在详情中查看。

玩家视角使用实际决策边界的观察，不在页面另算可见性或伤害。`decision_interval>1` 时，非决策 tick 展示并标记上次实际观察的 tick；最终边界若没有新的策略观察也沿用上一帧。地图上的未知区域保持暗色，队友位置按规则中已授权的队伍信息显示。完整世界的内容只用于本地诊断：**整个 HTML 包含全知数据，不是安全的玩家下载或策略输入**。

```sh
venv/bin/bedwars-arena replay-l2 artifacts/l2-viewer-showcase-v1 \
  --from-tick 3 --html artifacts/l2-viewer-showcase-v1/replay-repeat.html --json
```

`--from-tick` 只校验指定已索引快照之后的后缀；使用 `--html` 时仍从起始边界完整验证才能导出，报告中的 `html_verified_from_tick` 单独说明此点。记录必须由匹配的代码／依赖环境读取，不能通过修改哈希绕过；已生成的 HTML 可独立离线打开。

本机受控样例通过 [展示脚本](../../examples/l2-viewer-showcase.py) 生成，预置材料、箱内铁、隐身敌人、箭和 TNT，在 12 tick 外部截断，不代表标准局。Mac 上以 Microsoft Edge 打开 `artifacts/l2-viewer-showcase-v1/viewer-v3.html`，实际检查了九岛、全部席位选项、玩家视角、逐 tick、播放／暂停、跟随缩放、未知区域和可见实体；`red_2` 的观察不显示隐身的 `blue_1`。从 tick 3 重放 9 tick 一致，HTML 导出另从 tick 0 验证了全部 12 tick。

全项目 `scripts/check.py` 通过 300 项测试。独立 Python 3.12.14 wheel 环境在仓库外通过 5 项回放测试，并成功对上述样例执行后缀验证与完整 HTML 导出。wheel SHA-256 为 `0139c2e8a97dbe555436ebca268481ffd62cade036bf90008694bdd345a81aef`，包代码 SHA-256 为 `a858c1012c2ed0aa35cc2bf984f2b33e91f723b4b9a81582567db1c455ab18a0`，安装包和环境保留在 `artifacts/l2-s6-viewer-final/`。

本实现将导出帧和观察保存在内存并打包进 HTML；尚未验证长局的内存、文件大小与渲染性能。F8 最小训练闭环见 [S6 训练说明](s6-training.md)；正式容量、完整新局和 24 局矩阵仍未完成，`validate-l2` 继续报告正式完整对局不可用。
