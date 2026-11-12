# L2 首个标准局续接记录

首个标准局的进程在最后记录 tick 9300 后不再存在；日志没有 Python 异常，也没有终局、截断或重放摘要，退出原因未确定。最后完整检查点是 tick 9000，原记录与检查点保留在 `artifacts/l2-standard-first-formal-v1/`；tick 9000 之后记录的 300 tick 没有完整检查点，不能作为已恢复的对局状态。

已将 tick 9000 检查点复制到 `artifacts/l2-standard-first-formal-v1-t9000-checkpoint.json`，两份文件 SHA-256 均为 `c4f93acbbc84f57c5b9c1229d77b63578025b54cf42ac65070c23f9c40203586`。检查点包含 9000 个轮次和 9000 个逐 tick 帧；环境代码、旧驱动、wheel 和正式容量的哈希均与首局启动清单一致。

续接使用原冻结环境与相同 seed、20000 tick 外部上限、500 tick 快照／检查点间隔，写入新的 `artifacts/l2-standard-first-formal-resume-t9000-v1/`；独立的启动清单和输出日志位于同名前缀的 `-manifest.json` 与 `.log`。进程已独立于启动它的命令会话，进程 ID 记录在同名前缀的 `.pid`。当前状态仍应以实际进程、日志和输出文件为准，进程脱离命令会话不保证设备睡眠或重启后继续运行。

恢复 Runner 时，旧驱动先从 tick 0 完整重放并校验保存的输入前缀，成功后才发布 tick 9000 的恢复状态并开始向前推进；在前缀校验期间不会产生普通对局进度文件。 续接日志现已写出 `started`、tick 9000，表明该前缀校验通过；从进程启动到进度文件创建约 11324 秒，其中包含启动及检查点预校验。此记录尚不代表标准局终局或最终重放通过。恢复失败时应保留错误记录，不得绕过校验、切换新版本继续旧快照或另造终局。此续接仍是同一局的恢复，不是额外的标准局或矩阵案例。

原检查点和 wheel 曾显示为 iCloud 按需文件；已将检查点、wheel、驱动和容量文件流式复制到仅当前用户可读的本机临时目录并核对哈希，路径与结果见 `artifacts/l2-standard-first-formal-resume-local-backup.json`。该目录可被系统清理，不替代原记录或持久备份。

续接标准局已推进至 tick 12000 并写出检查点。边界中四张床均在该 tick 由赛程全局摧毁，四队各 3 人当时存活，玩家归属破床为零、累计死亡 179 次；12000 个策略故障字段及替换包字段的轻量扫描均为空。检查点 SHA-256 为 `bad035e3d3f7f197672e248da216af012a9d4a1a76af332cbc960f8f2dea2b4a`，观察记录在 `artifacts/l2-standard-first-formal-resume-t9000-v1-t12000-observation.json`。这只是进行中的边界证据，完整 trace 审计、自然终局与最终重放仍待完成。

tick 12500 检查点显示普通死亡 179 次、最终死亡 6 次，蓝／绿队各剩 1 人，红／黄队各剩 2 人，四队尚未决胜。六个最终死亡均记录为近战；其中 tick 12339 的 `red_1` 与 `blue_1` 互为最终击杀者，体现同 tick 双方均结算。玩家归属破床仍为零。该检查点 SHA-256 为 `e9862f4f5a624f06fd01869f0fb876235c3da5f94df1f6b13dc385fe94d52f31`，边界观察在 `artifacts/l2-standard-first-formal-resume-t9000-v1-t12500-observation.json`；仍须最终 trace 与完整重放核验。

续接运行已在 tick 18000 写出 `world_finished`：`terminated=true`、`truncated=false`、`failure=null`，续接后世界推进用时 21774.982 秒。已导出 trace 的末尾摘要显示 Game End 平局，红／黄各剩 2 人、蓝／绿各剩 1 人，四队玩家归属破床均为零。此处仅检查了 trace 的末尾摘要和读取前后的文件稳定性，并非完整 JSON 审计或重放验收；重放进程仍在运行，必须等 `record_verified` 和最终审计后确认。该阶段观测保存在 `artifacts/l2-standard-first-formal-resume-t9000-v1-t18000-provisional-summary.json`：trace 大小 477705883 字节，重放结果产生前计算的 SHA-256 为 `c5da4e296efc1b7cd9b08af2911c42884d95083bfce09f90c8109dbf35c9c6ea`。旧驱动没有在其重放结果中绑定该哈希，最终审计仍须明确这一限制。

对导出 trace 的逐项流式扫描得到 18000 个帧、18000 个轮次、1048 次 `melee_hit`、185 次 `player_died`，策略故障和替换包各为零，且没有 `break_bed` 请求。该扫描没有重放世界，不作为最终验收；结果保存在 `artifacts/l2-standard-first-formal-resume-t9000-v1-provisional-stream-scan.json`。它说明这局旧脚本没有尝试攻床，但不能单凭这一局判断具体原因或新版脚本在标准局中的表现。

导出的 trace 也已复制到本机临时目录并核对与上述观测相同的 SHA-256，路径见 `artifacts/l2-standard-first-formal-resume-t9000-v1-t18000-local-backup.json`。临时目录可被系统清理，不替代原始记录或持久备份。

计时应分开报告原尝试、前缀校验、续接后推进和终局后重放。原尝试最后一次记录的 elapsed 为 15615.882 秒，不能据此得知实际退出时刻；续接驱动的 elapsed 在前缀恢复之后才开始，不包含前缀校验和原尝试耗时。只有新的终局与重放均完成后，才可据实际记录报告完整结果及其限制。
