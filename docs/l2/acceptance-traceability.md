# L2 验收证据对照

> 2026-11-23：本次交付的玩家毁床验收项已按[用户决定](../decisions/0028-l2-bed-acceptance-waiver.md)跳过；实际零次和历史审计不变。当前交付证据见[交付说明](delivery.md)，下文保留历史快照。

2026-11-23 08:42：包含新增完整引擎回血测试的当前源码包及候选源码包均完成 **688 项检查、无跳过**；候选使用单独记录的策略身份测试副本。[结果与限制](handoff-2026-11-20.md)。检查不替代标准局或最终交付。

2026-11-23 08:30 补充：完整 L2 引擎在正式容量下新增[回血与伤害时序测试](../../tests/test_l2_match_regeneration.py)。tick 80 同刻先回血再受击，伤害将下一次回血重排至 tick 160；从 tick 159 恢复后，状态、事实及全部 12 个玩家的授权观察与连续执行一致。当前源码及固定候选运行时各自通过，[记录](../../artifacts/l2-full-match-regeneration-check-20261123-v1/result.json) SHA-256 `11513a8f9dbba997242c88e29a6d9b3a9f087eb2f9a6d779f75ba6af25bfc2ff`。这是受控预置，不是标准局；新增测试不在此前 687 项完整检查中，最终交付仍须重新整体检查。

2026-11-23 07:35：修复后候选独立源码包使用候选专用策略版本测试副本完成 **687 项检查、无跳过**；[结果](../../artifacts/l2-fixed-candidate-sdist-check-20261123-v2/result.json)。该测试副本与工作区基线不同，明确适配候选攻床版本并增加旧版本会话拒绝，第一轮基线断言失败已保留；这不是标准矩阵或最终交付验收。

2026-11-23 07:28：整轮采集故障修复后的当前源码隔离完整检查 **687 项通过、无跳过**；[结果](../../artifacts/l2-after-round-collection-fix-sdist-20261123-v2/result.json)。包含候选策略的首轮完整检查有一项旧策略版本断言失败，候选专用测试副本增加了旧攻床者会话拒绝检查，整组重跑仍在途；[记录和限制](handoff-2026-11-20.md)。这些检查不替代标准矩阵或最终交付。

2026-11-23 06:42：包含箭／TNT 容量补测的当前源码隔离 sdist 完整检查 **678 项通过、无跳过**；[结果](../../artifacts/l2-after-projectile-tnt-sdist-20261123-v1/result.json) SHA-256 `0dbc28bf45dcf27fb2c8a5f32629eb6feb071f318cb0e4726ea839f22907b0ac`。这不是在候选安装运行时完整执行 678 项，也不替代标准矩阵或最终独立安装。

容量配置字段与现有测试的详细范围、未覆盖的实时触限路径见[容量证据索引](capacity-evidence.md)；索引不是容量通过证明。

2026-11-23 新增箭／TNT 创建容量场景：数量限额为 0 时保留故障前完整边界与库存并能重放故障，限额为 1 时正常创建且短记录完整重放；当前源码和候选安装运行时的[测试文件](../../tests/test_l2_active_limits.py)各 **10 项通过**，[记录](../../artifacts/l2-projectile-tnt-capacity-20261123-v1/result.json) SHA-256 `b2da6a534bf56010621122bd439b5e9e462f9b12ffba425849a8face60a18679`。该测试晚于下述 677 项全检，只覆盖指定计数边界，不能证明所有容量故障。

2026-11-23 05:49：包含下文后来新增场景的当前源码隔离 sdist 完整检查 **677 项通过、无跳过**；[结果](../../artifacts/l2-after-forge-chest-sdist-20261123-v1/result.json) SHA-256 `62d4b1de177f39737bfd86edfb8f248201c3fceb3b450e229f9d1787f54f0941`。这是源码快照检查，不是候选运行时的完整回归、最终独立安装或标准矩阵验收。

2026-11-23 05:43：备选计划的 `s53-red-r0` 已完整重放并经单局审计确认 0 玩家归属破床；只覆盖候选计划 1/24，原 24 局矩阵也未达到行为目标。详见[交接记录](handoff-2026-11-20.md)。

本页把[实现规划](../l2-implementation-plan.md)中的高风险场景与现有代表性测试对应起来，供最终验收逐项复查。表中的测试只是可定位的证据，并不证明每个场景的所有子条件均已完成验收；标准矩阵的行为目标及正式交付仍未通过。

隔离候选源码包此前执行的[完整检查](../../artifacts/l2-experimental-current-sdist-20261122-v1/full-source-check-result.json)记录 **670 项测试通过、无跳过**，代码指纹为 `052eec5ec4f19d12ae8613d1c3aa16b236ce6eb1243135824984dc4b07728661`；其[日志](../../artifacts/l2-experimental-current-sdist-20261122-v1/full-source-check.log) SHA-256 `33cb7aafa8f866baffd0de2e4211cc7a8b5304a3c77dedef40b8bc57a8210e6f`。下表引用的 21 个测试文件中，17 个与该源码包内的测试逐字节一致；拆建测试后来增加同格重建边界，运动测试增加四方向地图边界场景，经济测试增加多人购买和队伍箱动态观察，地面资源测试补充二级 Forge 金上限。当前源码的[676 项完整检查](../../artifacts/l2-current-after-economy-sdist-20261123-v1/result.json)包含先前的拆建、运动和多人购买测试，但早于地面资源及队伍箱测试的最新扩展；最终完整检查、源码包与独立安装仍须重新验证。

上述后来新增的 **4 项**边界测试也已在备选运行时单独执行，全部通过；[记录](../../artifacts/l2-candidate-new-boundary-check-20261123-v1/result.json) SHA-256 `521009e397fd86ba35074c6d824f4660719bff8524e2c99763ce54f27a2af022`。这是受控短测，不等于在备选运行时完整执行 676 项，也不能代替标准矩阵。

二级 Forge 金上限扩展后的地面资源测试文件，在当前源码和备选运行时各自 **8 项通过**；[记录](../../artifacts/l2-gold-forge-cap-check-20261123-v1/result.json) SHA-256 `db46469bdcbfc2664ccf240e616f5b658c6fb027d9775bba7da50c3c01762f6a`。时间线逐阶段调用生成和到期逻辑，不声称运行了 2500 tick 的完整对局。

队伍箱动态观察扩展后的经济测试文件，在当前源码和备选运行时各自 **11 项通过**；[记录](../../artifacts/l2-chest-access-boundary-check-20261123-v1/result.json) SHA-256 `49fde14775234f54ab1e7af7f679b1dee06e69c7bcbb06a5386410f6b52e20ef`。该两 tick 场景核对实际离开、队友存入、恢复与返回，不覆盖所有隐藏信息通道。

| 规划场景 | 已定位的代表性测试 | 范围提示 |
| --- | --- | --- |
| MAP：地图、旋转与禁建 | [定义](../../tests/test_l2_definitions.py)的 `test_selected_parameters_and_world_geometry`；[拆建](../../tests/test_l2_s2_building.py)的 `test_bridge_needs_neighbor_and_protected_placement_never_consumes`；[运动](../../tests/test_l2_s3_motion.py)的 `test_map_blocks_body_at_all_four_boundaries` | 检查四床位置、九岛、13 流、21 禁建区、受保护放置及四个地图边界的受控碰撞；L1 存在[历史边缘故障](../l1/map-edge-known-issue.md)，其余兼容仍须按规划核对。 |
| ECO：资源与 Forge | [地面物](../../tests/test_l2_s2_ground.py)的 `test_all_thirteen_streams_have_independent_sources_and_deadlines` 和 `test_gold_lifetime_limits_base_and_forge_accumulation`；[升级](../../tests/test_l2_upgrades.py)的 `test_forge_replans_same_due_and_uses_new_period_after` | 金资源阶段时间线覆盖 24／30／32 峰值、二级满额及到期补生成，不声称运行了 2500 tick 完整对局。 |
| ITEM：购买与死亡后装备 | [经济](../../tests/test_l2_s2_economy.py)的 `test_catalog_purchases_and_tool_armor_progression` 和 `test_same_tick_personal_tool_purchases_are_independent_and_not_charged_twice`；[战斗](../../tests/test_l2_combat.py)的 `test_simultaneous_death_no_resource_cycle_and_respawn_rebuild` | 覆盖目录购买、同轮个人工具购买及一个复活装备重建场景，不等于全部多人购买组合。 |
| BUILD：工作量、床与重建 | [床](../../tests/test_l2_bed.py)的 `test_bed_fixed_40_ticks_despite_fatigue_or_upgrade`；[拆建](../../tests/test_l2_s2_building.py)的两个 `same_cell` 测试 | 两项同格重建测试是后加的当前源码测试，未包含在上述 670 项候选包检查中。 |
| BOX：队伍箱与竞争 | [经济](../../tests/test_l2_s2_economy.py)的 `test_team_chest_fixed_order_partial_and_no_early_purchase`、`test_chest_permission_follows_elimination_and_is_checked_twice` 和 `test_chest_observation_stops_outside_range_and_updates_on_return` | 覆盖三人竞争、部分转移、淘汰权限，以及离开／返回时的库存观察和动作提示。 |
| HP：吸收与自然回血 | [战斗](../../tests/test_l2_combat.py)的 `test_absorption_damage_interrupts_and_resets_without_health_loss`；[生命](../../tests/test_l2_life.py)的 `test_damage_reset_then_heal_and_same_tick_reset`；[完整引擎](../../tests/test_l2_match_regeneration.py)的 `test_heal_before_damage_reschedules_and_survives_match_restore` | 分别核对吸收受击重排、100→180→260 的阶段级计划，以及完整引擎中的同 tick 先回血后受伤与恢复。 |
| PROTECT：动作与出生保护 | [控制](../../tests/test_l2_s3_controls.py)的 `test_completed_use_precedes_same_tick_damage_and_public_feedback`；[TNT](../../tests/test_l2_s4_tnt.py)的 `test_placement_waits_four_ticks_and_only_success_removes_protection` | 覆盖用物与伤害时序及 TNT 成功放置解除保护。 |
| ENTITY：箭、TNT 与生命绑定 | [箭](../../tests/test_l2_s4_arrow.py)的 `test_exact_40_movements_then_expiry`；[TNT](../../tests/test_l2_s4_tnt.py)的 `test_same_tick_explosions_use_prior_committed_terrain`；[伤害](../../tests/test_l2_s4_damage.py)的 `test_stale_target_life_is_not_hit` | 覆盖寿命边界、爆炸次序和旧生命伤害拒绝。 |
| TRAP：队列与匿名触发 | [陷阱](../../tests/test_l2_s5_traps.py)的 `test_fixed_order_bed_loss_and_shared_200_tick_cooldown`；[可见性](../../tests/test_l2_s5_visibility.py)的 `test_reveal_alarm_is_anonymous_and_round_snapshot_reproduces_feedback` | 覆盖丢床后陷阱、冷却与匿名报警。 |
| OBS：隐藏信息与公开引用 | [可见性](../../tests/test_l2_s5_visibility.py)的 `test_hidden_enemy_and_entity_do_not_change_observation_refs_or_mask`；[引用](../../tests/test_l2_visibility.py)的 `test_reference_assignment_independent_of_observation_order_and_restore` | 是所列隐藏配对和引用顺序场景的证据，不自动证明所有信息通道。 |
| END：自然终局与赛程 | [终局](../../tests/test_l2_outcome.py)的 `test_four_to_one_and_waiting_players_are_contenders` 和 `test_simultaneous_final_deaths_and_limit_publish_final_observation` | 覆盖等待复活者、唯一胜者及同 tick 终局／截断。 |
| REC：记录和完整边界恢复 | [Runner](../../tests/test_l2_runner.py)的 `test_joint_snapshot_replays_entities_effects_chest_and_breaking`；[分段重放](../../tests/test_l2_checkpointed_recovery.py)的 `test_real_resume_checks_suffix_and_produces_full_evidence` | 受控恢复测试不替代当前备选局的完整重放。 |
| FAULT：容量、故障与备用动作 | [活动容量](../../tests/test_l2_active_limits.py)的 `test_pending_intent_limit_rejects_transaction_without_partial_changes`、`test_generator_entity_overflow_faults_and_replays` 和 `test_projectile_and_tnt_creation_limits_are_atomic_and_replayable`；[Runner](../../tests/test_l2_runner.py)的 `test_reference_capacity_fault_stops_opening_and_replays` 和 `test_exception_cancels_both_channels_without_affecting_other_player`；[采集故障](../../tests/test_l2_failed_round.py)及[入口](../../tests/test_l2_run_entry.py)的 `test_policy_fault_does_not_claim_success` | 分别覆盖容量故障停止、箭／TNT 数量触限原子性、采集输入故障重放、策略异常的备用取消，以及入口不把策略故障报告为成功；不证明所有容量上限或故障路径均已逐项复核。 |

这里的引擎故障与策略异常按[既有故障约定](../decisions/0015-world-schedule-replay-failures-and-training.md#4-w12策略异常与引擎故障)分别处理：引擎或容量故障停止推进；策略异常为受影响席位记录并提交备用取消动作，其他席位可继续。标准矩阵审计仍要求没有策略故障和备用包，不能把带这些记录的矩阵判为行为目标通过。Runner 与入口测试文件和 676 项检查时的源码包逐字节一致；这不替代标准局审计。

## 联合交付状态

- [四队受控联调](s7-joint-controlled.md)已在当前备选运行时通过 12 席、6 tick 的 15 项检查及完整／后缀重放；使用受控策略的预置短场景不代表标准新局。
- [原矩阵最终审计](pc-matrix-execution.md)为 24/24、4 局淘汰胜利和 0 次玩家归属破床，标准行为目标未达到。[覆盖报告](pc-matrix-coverage.md)记录了 9 组实际输入和固定场景顺序的限制；备选单局不能替代该矩阵。
- [长局浏览器验证](pc-long-viewer-validation.md)使用旧冻结运行时；新候选已另用 3 tick 截断诊断记录通过浏览器交互短测，但候选长局浏览器复验仍未完成。[PPO 最小闭环](s6-training.md)已有短截断记录，不证明策略强度。
- [最终入口与分发](pc-final-entry-readiness.md)仍需在行为目标与其余验收完成后重新构建、检查和独立安装；当前正式 `run-l2` 入口保持关闭。

用户授权的备选单局已完整重放并审计，无玩家归属破床；当前结果和预算以[交接记录](handoff-2026-11-20.md)为准。完成本页对照不等于 L2 阶段完成。
