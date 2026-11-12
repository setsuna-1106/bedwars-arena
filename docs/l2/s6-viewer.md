# L2 S6：授权观察回放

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

使用 Edge 访问本机临时服务时，页面标题和开发者工具中的文档显示了 3 个边界、2 tick 已重放；但本次自动化环境未取得页面画面及页面控件的可访问性树，未能实际检查视角切换或逐 tick 操作。临时服务已关闭。因此这次只验证了导出、载入和测试结果，**不能将当前候选版本的浏览器视觉及交互验收记为通过**；上文旧版本的实机检查保留其原有范围。
