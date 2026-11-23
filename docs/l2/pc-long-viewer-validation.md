# PC 长局回放界面验证

2026-11-23 07:41 修复后候选短记录浏览器验证：将固定候选运行时的 45 tick 有利预置记录从零完整重放并导出 HTML；Chrome for Testing 157 检查世界与 **12 个玩家视角**、时间轴、单步和播放／暂停，核对 tick 41 绿床状态变化及 `blue_1` 玩家归属破床事实，已查看[世界](../../artifacts/l2-fixed-candidate-browser-control-20261123-v1/browser-bed-event-v1/world.png)、[玩家](../../artifacts/l2-fixed-candidate-browser-control-20261123-v1/browser-bed-event-v1/player.png)和[破床](../../artifacts/l2-fixed-candidate-browser-control-20261123-v1/browser-bed-event-v1/bed-41.png)截图。[报告](../../artifacts/l2-fixed-candidate-browser-control-20261123-v1/report.json) SHA-256 `7c157813d3c7a53d400893083e072b37907f7128cf78e882c4102726ef5de08f`。外层沙箱尝试连接重置，成功检查使用宿主进程命名空间及浏览器自身沙箱；该截断短场景不证明候选长局界面性能或矩阵验收。

2026-11-23 03:43 用隔离候选运行时重放此前保存的 **3 tick 诊断记录**并导出界面；Chrome for Testing 157 在自身沙箱中检查世界及 **12 个玩家视角**、时间轴前后切换和播放中途暂停，未记录 JavaScript 运行时异常。已查看[世界](../../artifacts/l2-candidate-short-browser-20261123-v1/browser-host-mid-play-v1/world.png)及[玩家视角](../../artifacts/l2-candidate-short-browser-20261123-v1/browser-host-mid-play-v1/player.png)截图；[结果](../../artifacts/l2-candidate-short-browser-20261123-v1/result.json) SHA-256 `0f6729983a4bc444f4b741ad5662e25268def3cebdda7616cbf58347b50fc504`，HTML SHA-256 `46d9cd1c5378b2ecdf2f8ac8ec58f568b53e8cb07ff99e81b488d73192c51403`。记录在 tick 3 截断，不是标准长局；候选运行时的长局界面导出及浏览器验收仍未完成。外层沙箱中的浏览器连接被重置，成功检查在宿主进程命名空间运行，但浏览器自身沙箱保持启用。短测与备选局重放低优先级并发，负载未单独隔离。

2026-11-22 12:14 将本轮候选 wheel 与下文浏览器长局验收对应的修复版旧 wheel 对照：回放模板、界面导出器及回放验证器逐字节一致；候选新增 `runner/l2_run.py`，共同文件中变化的是 `cli.py` 和 `runner/l2_match.py`。[对照记录](../../artifacts/l2-standard-resume-candidate-20261122-v1/viewer-code-comparison.json) SHA-256 `bfa5ad729343a109e7fdde4139a75ec4ffab68b1ab823a1da07fe3f73d412fcf`。这是文件级对照，未在新运行时重新执行长局浏览器检查；旧 trace 仍需旧运行时重放。

## 2026-11-15 长局完成与浏览器复验

已审计的 `s53-blue-r1` 长局导出在跨 WSL 关闭续接后完成：24 段凭证从 tick 0 连续覆盖至 12000，最终凭证及摘要核验到 tick 12343；原始 HTML 为 172670473 字节，SHA-256 `62a71bc25cadf85a74741d86500ccda5f9e188c27e07859f58cf07cd60ff7659`。独立复核全部凭证、输入绑定及 HTML 哈希通过，记录 `artifacts/l2-pc-checkpointed-long-viewer-20261115-v1/completed-chain-check-20261115-v1.json` SHA-256 `228bea5fd7774014a3e718c5b2d5f4a77138ee889e666f8695835b08ead7db3d`；链尾 SHA-256 `4458e2f52a18c194b86db38a280eb59138e5e5e4370af146f0d3109bd17f8a95`。该复核没有再次重放；原始完整重放由持久凭证链及最终摘要证明。

真实浏览器首次检查通过时间轴、播放／暂停及 12 个玩家视角，但终局截图发现结果文字被横向裁切；专门复现的浏览器检查测得结果区域宽 296 像素、内容宽 552 像素。源码模板 [l2_viewer.html](../../src/bedwars_arena/replay/l2_viewer.html) 已加入结果文字换行；不修改运行中的冻结环境。修复版长局 HTML 从已验证文件以唯一 CSS 插入生成，逐字节检查确认其他全部内容一致，输出 [viewer.html](../../artifacts/l2-pc-long-viewer-wrap-fix-20261115-v1/viewer.html) SHA-256 `2d11c24b60a71541af19e7201443cbff2e0494cefcf7a2aec82654392b940040`，证明 `repack-evidence.json` SHA-256 `9460f26d4a2684beb5f93501b918e5ba44737ba08a3de980d4a12586cadabdbf`。

修复版在 Chrome for Testing 157 的浏览器自身沙箱中通过实际交互：在 tick 3085、6171、12342、12343 跳转，中段逐 tick 前后切换，检查全部 12 个玩家视角及播放／暂停；终局结果内容宽与容器均为 296 像素，未捕获运行时异常或控制台错误。已人工查看开局、[中段玩家视角](../../artifacts/l2-browser-cft-157-20261114/long-overflow-after-20261115-v1/player-mid.png)和[终局截图](../../artifacts/l2-browser-cft-157-20261114/long-overflow-after-20261115-v1/world-final.png)。该次固定逻辑 CPU 30、低优先级的点测初始化约 5.18 秒，四次跳转约 4–516 毫秒，JavaScript 堆点采样约 373 MB；这些不是其他设备的性能保证。浏览器检查 `long-overflow-after-20261115-v1/result.json` SHA-256 `6d7b50664eb91b23ea30645073498d718a4b91b66cef1a42f150352b1f6d6afa`。

源码修复版 wheel `artifacts/l2-pc-viewer-wrap-wheel-20261115-v1/bedwars_arena-0.1.0.dev0-py3-none-any.whl` SHA-256 `beafe6b571ec38b219bcb53f50cbf18d6a02e10b97b6d51b43758f59c94d5b97`；仓库外隔离安装确认 Python／JSON 代码指纹仍为 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`，HTML 模板为修复版。隔离安装从零重放 12 tick 并导出短样本，其内容除相同 CSS 插入外与既有样本逐字节一致；6 项回放测试通过。冻结的矩阵环境没有修改。

另构建当前源码包快照并在仓库外解压重建 wheel；源码包 SHA-256 `43cb64c15d32baac34d42b225762bf43a42be8a6a476cfb164db9a2976244ebf`，重建 wheel SHA-256 `37a8efc77d7dab4982ef0a3705d5fb1ca7046bf225363bdd2287bf5dadc18e7d`，112 个包内文件与上述测试过的直接构建 wheel 逐项一致。重建包的隔离安装再次确认相同代码指纹和修复版模板；源码包包含持久导出脚本、相应测试和本页当时的文档，不含本机实验产物。该快照不是最终矩阵交付，仍须随最终结果更新。

## 2026-11-15 中断与续接

2026-11-15 15:16:06（北京时间）WSL 再次关闭，旧导出监督器和 worker 收到 SIGTERM 并已退出；当时的独立链检查确认 **13 段连续凭证覆盖 tick 0–6500**，链尾 SHA-256 `42c7c1f7bb19b7e552f05dc814546de96bd5125d8ad437f8ec4b086708529d2a`，检查记录 `shutdown-chain-check-20261115-v1.json` SHA-256 `3668bb5134a6742f715aabb6148d1378e72a8511c5880650f0162a166c0bca01`。当时尚无最终凭证或 HTML，后续完成情况见上文。

15:20:57 该导出从 tick 6500 续接，监督器 PID `4852`、worker PID `4853`，新 WSL 会话的 PID 1 起始 tick `4766866`；worker 固定逻辑 CPU 30、nice 19 和 8 GiB 地址空间上限，分段检查磁盘余量。续接日志 `viewer-resume6500-20261115-v1.log`，启动记录 `launch-resume6500-20261115-v1.json` SHA-256 `39c09ae256e8d587818c9fe57a640173b0f719da368b9237cff870b1d996a934`；此续接与矩阵恢复重放并发，属于运行期负载。后续已完成全链、摘要、HTML 与浏览器验收，见上文。

15:35 独立检查确认续接后第 14 段与旧链连续，覆盖 tick 0–7000；记录 `first-resumed-chain-check-20261115-v1.json` SHA-256 `1ac33459fd5a399410c5d28ba60faf3fdc1ff4a632d20f7ba28e5b8e464ce0a6`。这首次验证了实际长记录跨 WSL 关闭后的前缀续接，当时仍未完成完整导出或浏览器验收；本检查及并行的矩阵初始链检查共约 8.49 秒，低优先级使用导出 CPU。

## 2026-11-15 持久前缀导出

此前导出因 WSL 关闭而终止。新的 `examples/l2-checkpointed-viewer.py` 在已有 trace 的索引快照边界持久保存已验证的界面帧、待处理边界和观察差分状态；续接时从最后连续凭证对应的快照重放，仍逐帧核对输入、观察和世界边界。每段绑定 trace、摘要、导出器、重放器、收集器和界面模板的哈希；最终边界、完整摘要和连续凭证均通过后才流式写入 HTML。凭证是本机执行证据，不能防范有意篡改工作区的所有者；中断时尚无最终凭证或 HTML，不能仅凭进度视为长局通过。

导出器的 6 项短记录测试通过，覆盖实际进程退出后续接并与既有完整导出逐字节比较、受损凭证／变更 trace 的拒绝、损坏后缀不产生最终文件，以及磁盘余量保护。相同候选运行时的 12 tick 受控记录在 tick 3、6、9、12 生成凭证后完成导出，HTML 与此前浏览器检查过的短样本逐字节一致，SHA-256 `04c4ba41216ea6e523b517750d54ad0388df7644200b261aaf9fd31568c2186b`；该记录外部截断且含故意触发的备用动作，不是标准局，也不证明长局导出或渲染性能。短测结果 `artifacts/l2-pc-checkpointed-viewer-control-20261115-v1/export/result.json` SHA-256 `798e9d3a298fb2572c89e60f079dfa9476805fbc86c80de33531440dd5954045`。

2026-11-15 13:17:45（北京时间）已对已审计的 `s53-blue-r1` 启动新导出，输入仍为本页下文所述 trace 和摘要；运行目录 `artifacts/l2-pc-checkpointed-long-viewer-20261115-v1/`，进度写入 `viewer.log`，输出和凭证由同目录保存。启动记录 `launch.json` SHA-256 `235c55e8e9933f8072d2247f339a1fc026fda9cf7bf93b1eb1f8faef6df8e099`；进程身份为监督器 PID 108160、worker PID 108161，boot ID `549f8062-3f42-466f-a389-9a61cf9d9261`，PID 1 起始 tick `1141147`，二者起始 tick 均为 `4052977`。该进程不跨 WSL 关闭；恢复前须核对这些身份及连续凭证，不能只看旧日志。

导出以 nice 19 固定在逻辑 CPU 30，地址空间上限 8 GiB；写每段及编码各段前检查 Linux、Windows C/D 各自剩余空间不得低于 4 GiB。此检查是分段时的保护，不保证中间时刻不会耗尽磁盘。启动时可用内存约 13.52 GiB、Windows C 约 12.72 GiB、D 约 57.77 GiB；18 秒处 worker 驻留内存约 505 MiB，均只是点采样。导出与首批第三局完整重放并发，属于矩阵运行期负载，可能影响墙钟时间；没有启动并行矩阵对局。导出器 SHA-256 `2b3d68b21d0379d61d52b55ea7ee8a9627c9982e0fbcec5fd83f0d7dff3d4da7`，启动脚本 SHA-256 `7180dba8404854a8b29ddf410c130c5ef54d0d530e4820005f17a6212b5354c0`；后续完成情况见上文。

13:35:56（北京时间）另一次独立前缀链检查通过前三段，覆盖 tick 0–1500，三段合计 19281727 字节，链尾 SHA-256 `3edc0303058820109d53dcbf532a14cca2d38d8e0d750ecbacdef0b3c6bda060`；检查绑定上述原 trace 和导出器，尚无最终凭证或 HTML。检查记录 `initial-chain-check-20261115-v1.json` SHA-256 `48c91804b4b14440f80b00a9d61695bc1722af8ddbe28030b6275911a97e134a`。检查耗时 3.396 秒、低优先级使用导出 CPU，属于并发负载；此前短测试过真实进程中断续接，长记录中断后的实际续接尚未发生。

为后续长局浏览器验收准备了 `artifacts/l2-browser-cft-157-20261114/check-long-viewer-20261115-v1.mjs`（SHA-256 `6a4fbfa0a0b7102e9d7e6845642e9ef916650640c263a2bd5f866cfe284164b4`），记录初始化、四个时间点的跳转耗时、播放／暂停以及浏览器性能指标，并在中间时间点检查 12 个玩家视角和前后单步。用上述 12 tick 短样本试运行通过，时间点为 3、6、11、12；中间视角截图已人工查看，未捕获运行时异常或控制台错误。结果 `long-check-short-control-20261115-v1/result.json` SHA-256 `e98304bdea75d3a33e9c945e00f20159d1c2efabf045bc2c2be955ff816e4906`；浏览器关闭前约 1.96 秒，使用导出 CPU 和低优先级，属于矩阵并发负载。短样本检查不代表长局性能或视觉验收。

## 此前单进程导出及浏览器准备

在等待用户选择剩余矩阵预算期间，对已审计的 `s53-blue-r1` 记录单独执行长局界面导出验证；这不启动新对局，也不改变已完成的单局计时。输入 trace SHA-256 为 `83d180b26974b4b28ae2a8b23ce1b7a4713d115f326dbb15b8910d1eb0d5272f`，运行时仍为候选代码指纹 `b18864be74abc6babf82c104cead84ef9ed449440c11178eece2ffa00f9120f1`。

用户随后选择串行矩阵执行；为避免 CPU 竞争，导出工作进程于 2026-11-13 21:12:20（北京时间）暂停，最后发布进度为 tick 1050。`pause-20261113-v1.json` 保存了 boot ID、进程身份和暂停时刻。WSL 于 21:36:59 关闭，系统日志记录该工作进程及监督器被终止；原进程不再存活，也不再占用内存，旧状态文件的 `replaying` 不是当前状态。监督器原墙钟包含暂停时间，不能直接作为实际导出耗时；后续需重新安排长局验证。

导出器调用该运行时既有的完整重放及界面观察收集逻辑，并记录每 50 tick 的通过进度；只有从 tick 0 完整重放、结果与已审计摘要一致且输入哈希保持不变后，才编码并发布最终 `viewer.html`。导出包含全世界诊断数据，仍只用于本地诊断。进程以低优先级运行，设置 8 GiB 地址空间上限；这是本次验证的资源限制，不是正式容量或已证明足够的上界。若达到限制或失败，应保留日志并如实报告，不能把未完成导出当作界面通过。

此前运行的资源采样中，最后发布进度为 tick 400 的点采样记录驻留内存 528668 KiB；暂停时最后发布 tick 1050，驻留内存为 570616 KiB，进程报告的驻留高水位为 688556 KiB。8 GiB 限制作用于虚拟地址空间，不等同于驻留内存；这些前期点采样及高水位不能推断完整 12343 tick 或最终编码阶段的峰值。

运行目录为 `artifacts/l2-pc-long-viewer-20261113-v1/`：`launch.json` 记录启动身份与固定输入，`progress.jsonl` 记录重放、编码和结束状态，`monitor-status.json` 与 `resource-samples.jsonl` 记录进程及内存采样，`viewer.log` 和 `time.txt` 在失败或退出时提供诊断。监测器只观察既有进程，不启动或恢复对局；采样可能漏掉最后一个间隔。核对进程须结合启动时的 boot ID 和进程起始时刻，不能只凭旧状态文件判断存活；进程不跨 WSL 停止或主机重启恢复。

启动前，以相同环境和 8 GiB 限额完整重放 12 tick 受控样例，输出 `short-control.html` 与此前已做浏览器检查的样例逐字节一致，SHA-256 `04c4ba41216ea6e523b517750d54ad0388df7644200b261aaf9fd31568c2186b`。另将该短记录与另一局摘要故意错配，导出器拒绝且未生成 HTML；两次进度记录同在运行目录。此短测不证明长局性能。

启动脚本 `artifacts/l2-pc-long-viewer-launch-20261113-v1.py`、导出脚本 `artifacts/l2-pc-viewer-verify-export-20261113-v1.py`、监测脚本 `artifacts/l2-pc-long-viewer-monitor-20261113-v1.py` 的 SHA-256 分别为 `be4e441471af78c216bed4292429ac2fcae4ab52a6cbb8d678b8522108625a17`、`bc5cd0aa62b518299f615cda0cfa1f1ae403731c8acf104d1a858ecf23cc0f65`、`82fd99539a046865c4755a2c48d190add47f5a2d90a5d97143c2e5f123476f0e`。导出尚未完成；长局文件大小、内存、界面交互与真实浏览器渲染尚未验证。此工作与剩余矩阵预算分开，若日后与对局并发，须在计时解释中列明负载。

2026-11-13 检查时，WSL 环境未发现 Linux 浏览器或 Playwright；Windows Edge 文件存在，但从该环境调用 `--version` 时 WSL 互操作返回超时。这不说明 Windows 上的浏览器本身不可用，也不影响此前的短样例浏览器证据。

2026-11-14 WSL 重启后再次检查，Linux 侧仍未发现上述浏览器；宿主进程命名空间中执行只读 `cmd.exe /c ver` 达到 8 秒时限仍无输出，Linux 侧未发现该检查的残留进程。沙箱内同一检查则因 WSL 互操作 socket 权限失败。此结果仅说明本次执行环境中的互操作检查未成功，不能据此断定 Windows 或浏览器本身故障；该短检查与矩阵对局并发，应计入运行期负载说明。

2026-11-14 03:34–03:42 为后续长局验收准备了项目目录内的 [Chrome for Testing](https://github.com/GoogleChromeLabs/chrome-for-testing) 157.0.8103.78 Linux 无头浏览器。官方归档长度及服务端 MD5 已核对，归档 SHA-256 为 `f90329720fb61e5a76da9b6b509b6ad12a484c9c5df0359403e935177c6d153a`；缺失的 NSPR、NSS 和 ALSA 库从 Ubuntu 软件源下载，按本机包索引中的 SHA-256 核验后只解压到 `artifacts/l2-browser-cft-157-20261114/deps/`，未安装系统包。归档来源、版本、校验值和包清单保存在该目录的 `download-metadata.json`、`ubuntu-package-metadata.txt` 和 `verified-packages.json`。浏览器启动时使用自身沙箱和临时独立配置；执行环境的外层沙箱会拒绝启动所需系统调用，因此短测在宿主进程命名空间运行，未使用浏览器的 `--no-sandbox` 选项。

首次截图发现环境缺少中文字体，界面文字显示方框。隔离字体配置 `fonts.conf` 只为该测试链接本机 `/mnt/c/Windows/Fonts/msyh.ttc`，其 SHA-256 为 `d79c55e68b1131eea0cc1c47be4f572d964f28c682e143db2ad09c1e4cb07a3f`；复测截图中文可读。这项配置依赖该 Windows 字体文件继续存在，不改变系统字体设置。

对上述 12 tick 短样本重新执行浏览器检查：输入 HTML 在检查前后 SHA-256 保持 `04c4ba41216ea6e523b517750d54ad0388df7644200b261aaf9fd31568c2186b`；13 个视角选项存在，12 个玩家视角可切换，前进／后退、拖动至末尾以及播放／暂停均有预期响应，未捕获到 JavaScript 运行时异常。已查看完整世界与 `yellow_3` 玩家视角截图；该检查验证短样本的界面交互，不单独证明所有玩家观察的内容正确，也不代表长局 HTML 已导出或通过性能与视觉验收。结果和截图位于 `artifacts/l2-browser-cft-157-20261114/short-interactions-v1/`，结果 SHA-256 `3274356471e395dd841eb0f8a8ecf57c704551e5576d516c1cf265204b51d372`。可复用检查脚本 `artifacts/l2-browser-cft-157-20261114/check-viewer.mjs` SHA-256 `451cf621d773dd5368332582cd487ec99da4a30343856e7f8848edecf2de7619`；输入哈希故意不匹配时，脚本在创建输出目录和启动浏览器前拒绝。浏览器下载、少量库／字体准备及短时检查与首局恢复核验并发，属于矩阵运行期负载；没有启动第二局或长局导出。
