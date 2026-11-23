# L2 容量与故障证据索引

本页对照已登记的正式执行配置与当前测试，供最终验收检查范围。配置中的 35 个顶层字段包含版本、身份及绑定规则，**不是 35 项均已通过的容量测试**。多数触限案例使用明确标记的临时小限额；它们证明特定边界的处理，不证明正式容量在所有长局负载下足够。

[机器可读索引](../../artifacts/l2-capacity-evidence-index-20261123-v1.json)覆盖全部 35 个顶层字段，定位 **39 个测试方法、25 个测试文件**并核对文件哈希。索引只验证路径、方法名和文件与隔离源码包准备快照一致；它不运行测试，也不单独证明方法中的所有断言成立。除新增的活动容量测试文件外，所引用文件与先前 677 项检查时的源码包一致；包含新增测试的完整检查状态以[交接记录](handoff-2026-11-20.md)为准。

上述准备快照随后完成[完整检查](../../artifacts/l2-after-projectile-tnt-sdist-20261123-v1/result.json)，**678 项通过、无跳过**；源码与测试结束时仍与工作区一致。该检查针对当前源码快照，不是候选安装运行时的完整回归、正式矩阵或最终独立安装。

| 配置与证据 | 已覆盖的代表性边界 | 仍需注意 |
| --- | --- | --- |
| 注册、版本、正式容量与定义绑定 | [正式配置测试](../../tests/test_l2_formal_limits.py)核对登记值、只读副本和定义匹配。 | 不等于以正式上限做压力测试。 |
| 基础任务、意图、实体、去重和每 tick 工作限额 | [状态](../../tests/test_l2_state.py)、[协议](../../tests/test_l2_protocol.py)和[阶段引擎](../../tests/test_l2_s3_engine.py)分别覆盖初始任务限额、输入历史超限和工作限额故障。 | 尚未逐一证明每种旧字段在所有真实阶段触限时均可重放。 |
| 活动队列、地面物、箭、TNT、实体及地面物数量 | [活动容量测试](../../tests/test_l2_active_limits.py)核对真实状态恢复时的计数／字节限额、意图事务、地面物生成故障，以及箭／TNT 创建时的物品与边界原子性。 | 并非每个活动字段的计数与字节限额都已通过独立真实对局故障路径验证。 |
| 七类历史计数与字节限额 | [历史测试](../../tests/test_l2_history_limits.py)逐类核对计数／字节校验和真实快照恢复，并验证部分消息／请求故障重放。 | 逐类恢复校验不等于逐类实时故障重放。 |
| 公开引用和待反馈的计数／字节 | [引用](../../tests/test_l2_visibility.py)、[反馈](../../tests/test_l2_feedback_capacity.py)和[活动容量](../../tests/test_l2_active_limits.py)覆盖选定的原子触限与重放。 | 未穷举所有可见性、匿名事件和反馈来源的组合。 |
| 单次事务的 ID、事实及字节 | [事务测试](../../tests/test_l2_transaction_limits.py)对四个限额分别测试恰好达到和不足一项，并测试 ID 限额的真实故障重放。 | 其余事务字段的每一种真实阶段故障尚未逐一覆盖。 |
| 每 tick 几何、观察几何与修订版计量 | [几何](../../tests/test_l2_geometry_limit.py)、[观察几何](../../tests/test_l2_observation_geometry_limit.py)、[处理器](../../tests/test_l2_processor_work_limit.py)及[引用几何](../../tests/test_l2_reference_geometry_limit.py)覆盖选定触限和恢复路径。 | 不能从少量场景推断全部地图布局和扫描负载的上界。 |
| 输入包大小、形状与捕获 | [输入大小](../../tests/test_l2_input_limits.py)、[输入形状](../../tests/test_l2_input_shape_limits.py)及[捕获限额](../../tests/test_l2_input_capture_limit.py)覆盖 UTF-8 边界、受限子请求和提交前失败。 | 不是对任意不可信输入的完整安全审计。 |
| 快照、索引与帧记录 | [快照](../../tests/test_l2_snapshot_limit.py)、[索引](../../tests/test_l2_snapshot_index_limits.py)和[帧](../../tests/test_l2_frame_record_limits.py)覆盖选定字节／计数边界、失败及重放。 | 不推断每种同时触限的优先级。 |
| 回合／外部输入记录与累计输入 | [记录数量](../../tests/test_l2_input_record_counts.py)、[回合字节](../../tests/test_l2_round_record_bytes.py)、[外部字节](../../tests/test_l2_external_record_bytes.py)和[累计输入](../../tests/test_l2_input_aggregate_limit.py)覆盖选定预留、重试和恢复路径。 | 未穷举多个限额同时耗尽的所有排列。 |
| 可信席位与回合绑定 | [席位绑定](../../tests/test_l2_external_binding.py)及[回合绑定](../../tests/test_l2_external_round_binding.py)覆盖选定身份／回合伪报。 | 不是完整对抗性安全审查。 |
| 策略会话和诊断字节 | [正式配置测试](../../tests/test_l2_formal_limits.py)覆盖超大会话拒绝和有界诊断。 | 检查点会话超限没有可复现输入时，记录明确表示故障未被重放复现。 |

最终验收仍须逐项决定这些覆盖是否满足[实现规划](../l2-implementation-plan.md)中对每种容量临界值及故障停止的要求，并结合完整矩阵、最终包和独立安装证据；本索引不解除正式入口闸门。
