# PC 长局回放界面验证

在等待用户选择剩余矩阵预算期间，对已审计的 `s53-blue-r1` 记录单独执行长局界面导出验证；这不启动新对局，也不改变已完成的单局计时。输入 trace SHA-256 为 `83d180b26974b4b28ae2a8b23ce1b7a4713d115f326dbb15b8910d1eb0d5272f`，运行时仍为候选代码指纹 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`。

导出器调用该运行时既有的完整重放及界面观察收集逻辑，并记录每 50 tick 的通过进度；只有从 tick 0 完整重放、结果与已审计摘要一致且输入哈希保持不变后，才编码并发布最终 `viewer.html`。导出包含全世界诊断数据，仍只用于本地诊断。进程以低优先级运行，设置 8 GiB 地址空间上限；这是本次验证的资源限制，不是正式容量或已证明足够的上界。若达到限制或失败，应保留日志并如实报告，不能把未完成导出当作界面通过。

运行目录为 `artifacts/l2-pc-long-viewer-20261113-v1/`：`launch.json` 记录启动身份与固定输入，`progress.jsonl` 记录重放、编码和结束状态，`monitor-status.json` 与 `resource-samples.jsonl` 记录进程及内存采样，`viewer.log` 和 `time.txt` 在失败或退出时提供诊断。监测器只观察既有进程，不启动或恢复对局；采样可能漏掉最后一个间隔。核对进程须结合启动时的 boot ID 和进程起始时刻，不能只凭旧状态文件判断存活；进程不跨 WSL 停止或主机重启恢复。

启动前，以相同环境和 8 GiB 限额完整重放 12 tick 受控样例，输出 `short-control.html` 与此前已做浏览器检查的样例逐字节一致，SHA-256 `04c4ba41216ea6e523b517750d54ad0388df7644200b261aaf9fd31568c2186b`。另将该短记录与另一局摘要故意错配，导出器拒绝且未生成 HTML；两次进度记录同在运行目录。此短测不证明长局性能。

启动脚本 `artifacts/l2-pc-long-viewer-launch-20261113-v1.py`、导出脚本 `artifacts/l2-pc-viewer-verify-export-20261113-v1.py`、监测脚本 `artifacts/l2-pc-long-viewer-monitor-20261113-v1.py` 的 SHA-256 分别为 `be4e441471af78c216bed4292429ac2fcae4ab52a6cbb8d678b8522108625a17`、`bc5cd0aa62b518299f615cda0cfa1f1ae403731c8acf104d1a858ecf23cc0f65`、`82fd99539a046865c4755a2c48d190add47f5a2d90a5d97143c2e5f123476f0e`。导出尚在进行；长局文件大小、内存、界面交互与真实浏览器渲染尚未验证。此工作与剩余矩阵预算分开，若日后与对局并发，须在计时解释中列明负载。
