# BedWars Arena

分四个复杂层级建设的 BedWars 多智能体仿真平台，用于外部策略接入、训练与可重复实验：L1 二维核心版、L2 二维扩展版、L3 三维简化版、L4 Hypixel 仿真版。

**当前范围：L1 二维 2v2。** 已实现单资源、三个商品类别、基地与中央资源点、桥面/墙体、基础近战、全局观测、二维回放和最小训练闭环；对应工具拆除材料会返还。完整决定见 [0016](docs/decisions/0016-four-level-platform-and-l1.md)，[实验参数表 v0.1](docs/rules/l1-experiment-parameters-v0.1.md)已采用；[L1 实现规划](docs/l1-implementation-plan.md)的 P0–P9 已完成并记录验收限制。

现实规则参照已确定为 **Hypixel 的 Minecraft Bed Wars**。后续设计与实现查阅[Hypixel 规则参考](docs/rules/hypixel-bedwars.md)，证据与检索过程见[规则调研](reports/2026-10-25-hypixel-bedwars-rules.md)。L1 已选择自制二维 2v2 实验范围；L4 的目标模式、地图与规则版本仍待确定；第三方 BedWars 项目用于工程参考，其玩法不能直接作为本项目规则标准。

**当前阶段：L1 P9 集成验收已完成（0.1.0.dev0）。** 已可运行、重放二维 2v2 对局，并使用共享参数 PPO 完成跨局采样、更新、冻结评估及检查点恢复。[标准 40 局矩阵](docs/l1/p9-delivery.md)全部在 1100 tick 截断，没有自然胜负；真实浏览器视觉检查仍待完成，训练效果也尚未得到证明。L2–L4 不属于本次交付。

**L2 S4–S5 受限机制已实现并验证：** 基线及协议见 [S0](docs/l2/s0-baseline.md)、[S1](docs/l2/s1-protocol.md)，弓箭与 TNT 见 [S4](docs/l2/s4-tnt.md)，陷阱与授权观察见 [S5](docs/l2/s5-traps-visibility.md)。[S3](docs/l2/s3-status.md) 完整联调、S2 普通玩法、自然终局、S6 Runner/训练及正式容量仍未完成；完整 L2 对局入口保持关闭。

## 快速开始

需要 Python 3.11+。

```bash
git clone https://github.com/setsuna-1106/bedwars-arena.git
cd bedwars-arena
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e '.[dev]'
bedwars-arena info
python scripts/check.py
```

`bedwars-arena --help` 查看入口，`bedwars-arena info --json` 输出实现状态；`bedwars-arena validate-l1 --json` 校验三份定义。`bedwars-arena run-l1 --seed 101 --output artifacts/run-101 --json` 启动标准对局并保存记录；受控预置、批量运行与结果说明见 [P6 Runner](docs/l1/p6-runner.md)。使用 `bedwars-arena replay-l1 artifacts/run-101 --html artifacts/run-101/replay.html` 可校验新版记录并导出离线回放；更多示例见 [P7 重放说明](docs/l1/p7-replay.md)。

可选训练依赖通过 `python -m pip install -e '.[training]'` 安装；训练、恢复与实验边界见 [P8 说明](docs/l1/p8-training.md)，40 局、审计与性能结果见 [P9 交付说明](docs/l1/p9-delivery.md)。`info --json` 中的 `stage: l1_p8` 表示最新已实现的功能工作包；端到端验收结果以 P9 文档为准。

本机现有开发环境使用 `source venv/bin/activate`；旧 `.venv` 的安装问题和修复经过见 [P0 定义说明](docs/l1/p0-definitions.md)。

## 项目结构与开发

```text
src/bedwars_arena/   Python 包：core、interfaces、agents、runner、replay、training 与 CLI
configs/            规则资料；L1 正式数据随 Python 包发布
maps/               地图说明；L1 固定地图随 Python 包发布
schemas/            TeamState 与 L1 动作/反馈格式规格
examples/           团队纯转换示例与 L1 受控对局预置
tests/              状态、协议、几何、经济、战斗与 Runner 行为测试
web/                离线回放说明（模板随 Python 包发布）
docs/               架构、契约、开发阶段和决策记录
reports/            已有项目调研与来源清单
scripts/            工程检查
artifacts/          本地实验与回放输出（默认忽略）
.github/            CI 与 PR 模板
```

- [开发指南](CONTRIBUTING.md)：安装、检查与构建。
- [L1 P0 定义与校验](docs/l1/p0-definitions.md)、[P1 世界基础](docs/l1/p1-world-foundation.md)、[P2 二维运动](docs/l1/p2-physics.md)、[P3 动作与观测](docs/l1/p3-actions.md)、[P4 经济与拆建](docs/l1/p4-economy.md)、[P5 战斗与终局](docs/l1/p5-combat.md)、[P6 Runner](docs/l1/p6-runner.md)、[P7 重放](docs/l1/p7-replay.md)、[P8 训练](docs/l1/p8-training.md)、[P9 交付](docs/l1/p9-delivery.md)、[协议规格](docs/l1/protocol-v1.md)和[分阶段验收场景](docs/l1/acceptance-scenarios.md)：L1 功能和约定预算的集成验收已完成，已知限制见 P9。
- [架构说明](docs/architecture.md)、[接口草案](docs/contracts.md)、[开发阶段](docs/roadmap.md)、[决策记录](docs/decisions/README.md)。
- [世界引擎与训练衔接决策](docs/decisions/0015-world-schedule-replay-failures-and-training.md)：赛程、终局、快照/重放和训练方向已采用；L1 对应子集已实现，其余扩展与规则核验仍待完成。
- [Hypixel 规则参考](docs/rules/hypixel-bedwars.md)：带规则编号的玩法、候选参数与待核对案例，供后续设计和测试引用。
- L1 使用 Python 自建仿真底座；PettingZoo 适配、网络与前端框架仍待选择。
- 首版策略接入采用 [Python 进程内调用](docs/decisions/0002-in-process-agent-interface.md)，P6 已实现 Runner；独立进程适配仍待后续工作。
- 空间表示已选择 [三维方块网格、玩家连续移动与轴对齐矩形碰撞体](docs/decisions/0003-grid-terrain-continuous-players.md)，方块边长为 1、水平 `(x, z)` 取矩形中心、向上为正的 `y` 为脚底高度；正式采用平面加高度 B，前期 A 实验限制单一行走层、无上下重叠通路。已接受路径碰撞检查、表面接触合法与贴面滑动；L1 已实现单行走层地图、身体尺寸及碰撞求解，三维高度仍待实现。
- 玩家之间可互相穿过，玩家仍与方块碰撞；玩家占据出生位置不阻挡复活。L1 近战命中与伤害已实现。
- 玩家生命周期已选择 [存活、等待复活与淘汰三种互斥分支](docs/decisions/0010-player-lifecycle-branches.md)，身份、队伍、本局统计与购买进度保留在外层；L1 生命转换已实现。
- 项目许可证待选择。

## 核心目标

构建一个基于 Minecraft BedWars（起床战争）游戏机制、从二维核心实验逐步扩展至三维仿真的模拟对战平台，通过标准化 API 向外部决策算法提供游戏环境信息，接收算法生成的行动指令，并由模拟引擎执行和更新游戏状态。

平台旨在为智能体决策算法开发、多智能体博弈、策略优化及自动化实验提供一个可控、可扩展、可重复的测试环境。

平台支持跨局持续学习；每局世界与模型、优化器等学习状态分开。P8 使用共享参数 PPO 和固定脚本对手完成受控 2v2 的采样、更新、冻结评估及跨进程恢复；更多训练预算与模型效果仍需单独实验。

## 基本交互闭环

```text
模拟引擎生成游戏状态
        ↓
API 向各智能体提供环境信息
        ↓
外部决策算法生成行动指令
        ↓
API 接收行动指令
        ↓
模拟引擎校验并执行行动，更新游戏状态
        ↓
下一次交互，直至对局结束
```

外部算法负责决策，模拟引擎负责规则执行和状态更新。具体可见信息、行动语义和推进时序需要在 API 契约中明确。

## 模块职责

| 部分 | 建议职责 |
| --- | --- |
| 模拟引擎 | 管理地图、玩家、队伍及规则，执行行动并判定对局结果。 |
| 智能体接口 | 定义观测、行动、对局生命周期和错误反馈；为外部算法提供一致的接入方式。 |
| 实验运行器 | 配置对局、运行批量实验，记录结果及复现所需信息。 |
| 可视化与回放 | 展示引擎输出，帮助检查行动、状态变化和对局过程。 |

围绕“可控、可扩展、可重复”，后续可将规则与地图配置、随机种子与版本记录、无界面批量运行、策略替换能力作为验收项。具体指标待制定。

## 首轮设计需要明确的问题

- **空间细节**：三维方块网格、玩家连续移动与轴对齐矩形平面碰撞体已定；正式平面加高度、前期纯平面实验已接受。坐标轴、方块单位、脚底高度参考点与路径碰撞/贴面滑动已定；身体尺寸、碰撞求解细节，以及搭桥和坠落的具体表达方式待确定。
- **规则范围**：首版需要实现的队伍规模、床与复活、资源、商店、战斗、建造和胜负条件。
- **观测边界**：智能体能获得的信息、视野规则及隐藏信息的处理。
- **行动与时间**：动作粒度、执行耗时、多智能体动作的收集与结算顺序。
- **接入契约**：首版采用 Python 进程内调用；具体方法签名、策略生命周期及异常和非法动作的处理待确定，未来进程/网络协议另行选择。
- **复现标准**：首期采用 binary64，固定程序版本/运行环境下重放一致、浮点快照往返恢复已定；P7 保存定义、环境、输入、逐 tick 状态和事实；P8 在独立检查点保存模型、优化器及训练 RNG。

接入方式、模块边界、上述空间表示和玩家生命周期分支等已有设计决策；其余具体方案与实现边界详见[接口与时序草案](docs/contracts.md)。

## 当前资料与状态

- [资料索引](bedwars_sim_research_resources.md)：现有项目、环境接口、仿真框架与回放方案的调研材料。
- [项目调研与适配性评估（2026-10-25）](reports/2026-10-25-project-survey.md)：19 个相关仓库的核查结果、关键源码问题和候选路线比较；附[固定版本与来源清单](reports/2026-10-25-source-manifest.json)。本次为文档与源码调研，尚未试运行或测试性能。
- [调研结果的轻量验证（2026-10-25）](reports/2026-10-25-reference-validation.md)：5 组隔离运行探针、Blockyard 规则复核及值得优先参考的模块；未验证完整 BedWars 对局或性能。
- [Hypixel Bed Wars 规则调研（2026-10-25）](reports/2026-10-25-hypixel-bedwars-rules.md)：本项目现实参照的模式、生命周期、经济、商店、隐身与阶段规则；区分官方证据、社区候选和二维适配建议。
- 当前已有 L1 世界、动作接入与脚本对局；资料索引中的推荐方案尚未作为本项目技术选型。
