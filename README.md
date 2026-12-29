# 一加平板 2 Pro / OPPO Pad 4 Pro 刷入 macOS 全流程 Agent Skill（支持 Windows / macOS / Linux 电脑）

> **电脑系统全兼容：支持 Windows / macOS / Linux 电脑连接平板操作！**
> （标题里的 `macOS` 指的是**刷进平板里的目标系统**，**不是**要求你必须用苹果电脑——不管你手里是 **Windows 电脑、MacBook 还是 Linux 电脑**，都能直接用这个 Skill！）

把本 Skill 装给你的 AI Agent（**Antigravity / Claude Code / Codex / Cursor / OpenClaw** 等），用数据线把平板连上电脑，让 AI 手把手带你走完：**电脑与驱动体检 → B 槽切回 A 槽 → 解锁包安全解包与防误刷校验 → 黄金冷备份 → Bootloader 解锁 → 局域网代理高速刷入原生 macOS（双系统 / 单系统） → 装机后避坑与在线升级** 全流程。

基于真机实测与上游开源项目 [yzddmr6/onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos) 整理，专门面向**零基础小白**。

---

## 适用平板与电脑要求

### 1. 支持的平板型号

| 机型 | 型号代号 | 处理器 | 存储与内存 | 原厂系统要求 |
| --- | --- | --- | --- | --- |
| **一加平板 2 Pro** | `OPD2413`（含海外版 `24976`） | 骁龙 8 至尊版（SM8750 / 8E） | 8/12/16 GB + 256/512 GB | **ColorOS 15 / 16（严禁升级到 ColorOS 17！）** |
| **OPPO Pad 4 Pro** | `OPD2409` | 骁龙 8 至尊版（SM8750 / 8E） | 8/12/16 GB + 256/512 GB | **ColorOS 15 / 16（严禁升级到 ColorOS 17！）** |

### 2. 支持的电脑系统（三端全原生支持）

| 你的电脑系统 | 支持情况 | 本 Skill 为你解决的痛点 |
| --- | --- | --- |
| **Windows 10 / 11** | ✅ 支持（逻辑有跨平台单测；串口救援未在 Windows 真机回归） | 自动检查 `adb`/`fastboot`、引导处理设备管理器 Fastboot 黄色感叹号驱动、排查 Windows 防火墙拦截局域网代理；统一支持 `OPD2413` 与 `OPD2409` 双机型（不再受部分工具只认一加不认 OPPO 限制），免运行未知 `.exe`、防误杀报毒，且刷前强制冷备份原厂关键分区 + 原生 COM 串口救援（Win64 HANDLE 原型已修正，发送前需人工确认串口） |
| **macOS（Apple Silicon / Intel）** | ✅ 支持 | 纯 Python 标准库脚本；当前版本在 Apple Silicon macOS 上实测开发，Intel 未单独真机回归。内置静态解包器直接提取社区 SM8750 解锁 `.exe` 并校验，全程原生完成解锁与刷机 |
| **Linux（Ubuntu 等）** | ✅ 支持（逻辑有跨平台单测；真机串口需按发行版验证） | 同样免 Windows 静态解包、全套 Python 标准库脚本零依赖运行，支持 udev 与 `/dev/ttyACM*` 串口救援 |

### 3. 核心安全红线
* 仓库的编排流程、脚本与文档采用 MIT 许可；另在 [`assets/8e-extracted/`](./assets/8e-extracted/) 内置 **3 个**从社区 SM8750（8E）解锁包静态提取、未经修改的二进制载荷（`abl_ubl.img`、`base.apk`（Shark）、`KernelSU.apk`），每个文件的来源、签名指纹与 SHA-256 见 [`assets/8e-extracted/PROVENANCE.md`](./assets/8e-extracted/PROVENANCE.md) 和 [`SHA256SUMS.txt`](./assets/8e-extracted/SHA256SUMS.txt)。**这三个第三方二进制不属于 MIT 许可范围**，版权归各自权利人所有，仅供本流程离线使用；如权利人提出异议会立即移除。
* 仓库仍**不包含** `installer.img`、原厂全量 OTA、Apple 系统镜像或任何单机校准备份；冷备份仍强制只读导出原厂分区到你的电脑。
* 解锁前强制把原厂 `abl_a/b`、`persist`（出厂校准）、`ocdt`、`engineering_cdt*`、A/B 两套 `boot` / `init_boot` / `vendor_boot` / `dtbo` 及全部 `vbmeta*` 只读冷备份到电脑；每个文件都要与设备端哈希一致，**任一项失败立即中止、绝不继续刷写**。写入前核对 `abl_a/b` 实际容量必须为 1 MiB；双槽写入带回读校验，任一步失败/异常即恢复两槽并逐槽回读验证，恢复失败会保留设备端备份并打印人工恢复命令。

---

## 一分钟安装给你的 AI Agent

### 方式一：一行命令通用安装（Windows / macOS / Linux 通用，推荐）

在 **Windows PowerShell / 命令提示符** 或 **macOS / Linux 终端** 执行：

```bash
npx skills add zh1796798404-afk/oneplus-oppo-pad-macos-skill -g -y
```

*(支持 Antigravity、Claude Code、Codex、Cursor、Windsurf 等主流 Agent 自动发现。)*

### 方式二：手动 Clone 到全局 Skills 目录

**Windows PowerShell：**
```powershell
git clone https://github.com/zh1796798404-afk/oneplus-oppo-pad-macos-skill.git "$env:USERPROFILE\.agents\skills\oneplus-oppo-pad-macos"
```

**macOS / Linux：**
```bash
git clone https://github.com/zh1796798404-afk/oneplus-oppo-pad-macos-skill.git \
  ~/.agents/skills/oneplus-oppo-pad-macos
```

*(若你的工具只读专用目录，也可按需 clone 到 `~/.gemini/config/skills/oneplus-oppo-pad-macos` 或 `~/.claude/skills/oneplus-oppo-pad-macos`。)*

---

## 安装后怎么用？（小白直接复制发给 Agent）

装好 Skill 后，新开一个 Agent 对话，直接复制下面任意一句发给它即可：

* **全新开荒（平板刚到手 / 还没到手先准备）**：
  > 我准备给我的 **一加平板 2 Pro（或 OPPO Pad 4 Pro）** 刷入原生 macOS，我是小白，电脑是 **Windows（或 MacBook）**，请按 `oneplus-oppo-pad-macos` 技能从头体检、准备文件并带我走完解锁 BL 和双系统刷机全流程。

* **卡在 B 槽 / 本地安装变灰**：
  > 我的平板插上电脑查出来在 B 槽，请帮我按技能里的 B 槽切回 A 槽流程处理，不要直接强切槽位。

* **卡在平板更新/下载界面或下载速度只有几十 KB**：
  > 我的平板在 macOS 安装/更新界面卡住不动了，或者下载特别慢，请帮我按技能排查电脑局域网代理并恢复重启。

---

## 刷机前文件来源总览（哪些已内置、哪些需下载）

本仓库不打包 `installer.img`、原厂全量 OTA、Apple 系统镜像或完整解锁 `.exe`；为了离线也能直接用，仅在 [`assets/8e-extracted/`](./assets/8e-extracted/) 内置了下面 3 个已静态提取的载荷。它们来自社区解锁包，版权归原作者/厂商，不在 MIT 许可范围内，详见 [`PROVENANCE.md`](./assets/8e-extracted/PROVENANCE.md)。其余文件按下表获取：

| 文件 | 获取方式 | 说明 |
| --- | --- | --- |
| **内置 8E 载荷：`abl_ubl.img` + `base.apk`（Shark）+ `KernelSU.apk`** | **已随仓库提供**：[`assets/8e-extracted/`](./assets/8e-extracted/) | 从社区 SM8750 解锁包静态提取的原文件。`abl_ubl.img` 为 1 MiB、SHA-256 `2ecda4c7…f20a72`，与脚本内置基准一致；`base.apk` 为 Shark `com.shark.kty` 2.6.26；`KernelSU.apk` 为 `me.weishu.kernelsu` v3.3.1。完整 SHA-256 见 [`SHA256SUMS.txt`](./assets/8e-extracted/SHA256SUMS.txt)，签名指纹见 [`PROVENANCE.md`](./assets/8e-extracted/PROVENANCE.md) |
| **官方 `installer.img` + `PREBUILT-SHA256SUMS`** | **Agent 一键自动下载并校验**（`scripts/fetch_official_assets.py`） | 从 [yzddmr6/onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos/releases/latest) 拉取；仓库钉住已核对的 tag/大小/SHA-256（当前 `v1.0.1`），缺少清单或哈希不符直接失败；未钉住的新版需显式 `--allow-unpinned-assets`。下载后同时提供稳定入口 `./work/installer.img` 与同级 `PREBUILT-SHA256SUMS` |
| **开源备选 APK**（`Shizuku` / `KernelSU-Next` / `Oplus-Multi-Root`） | **Agent 一键自动下载并校验**（`scripts/fetch_official_assets.py`） | 钉住已验证版本、精确字节数与 SHA-256，并校验 ZIP/CRC；未钉住的新版默认拒绝；任一请求资产失败非零退出，结果写入 `download-manifest.json` |
| **ADB / Fastboot 与驱动** | 免费官方获取：[Platform-Tools](https://developer.android.com/tools/releases/platform-tools) / [Google USB 驱动](https://developer.android.com/studio/run/win-usb) | Agent 会指导按 Windows / macOS / Linux 一键安装 |
| **其他/更新版社区 SM8750（8E）解锁包**（可选，内置版不适用时） | 在酷安搜索「一加平板 2 Pro / OPPO Pad 4 Pro 8E 解锁」下载 | 下载后把 `.exe` 或 `.zip` 路径交给 Agent，用本技能脚本**纯静态解包并校验 ABL**（全程无需运行 `.exe`）；随后把阶段 3 的 `--extracted` 指向新目录，严禁混用 8E5 |
| **同版本官方全量包**（仅 B 槽机器需要） | 仅当体检发现处于 B 槽（`_b`）时按指引下载 | 用 `scripts/verify_ota_payload.py --device … --expect-build …` 做 metadata 硬门禁 + 包内完整性；只有外部可信 SHA-256 匹配才称为“来源认证”，自洽结果不会冒充官方正品 |

---

## 本 Skill 内置了什么？（6 个入口脚本 + 1 个共享模块 + 测试，全部仅用 Python 标准库，Python 3.8+）

| 文件 / 目录 | 作用 |
| --- | --- |
| [`SKILL.md`](./SKILL.md) | 完整的 6 阶段 Agent 编排流程、强制暂停确认门禁、Win/Mac/Linux 全平台分流引导 |
| [`assets/8e-extracted/`](./assets/8e-extracted/) | 随仓库内置的 3 个 SM8750（8E）载荷：`abl_ubl.img`、`base.apk`（Shark 2.6.26）、`KernelSU.apk`（v3.3.1），附 [`SHA256SUMS.txt`](./assets/8e-extracted/SHA256SUMS.txt) 与 [`PROVENANCE.md`](./assets/8e-extracted/PROVENANCE.md)；第三方二进制，不在 MIT 许可内 |
| [`scripts/pad_common.py`](./scripts/pad_common.py) | 共享安全规则：统一机型白名单、ColorOS/Android 版本 fail-closed 判定、Fastboot `getvar` 精确解析、SHA-256 清单解析 |
| [`scripts/check_environment_and_device.py`](./scripts/check_environment_and_device.py) | 跨平台只读体检：`adb`/`fastboot`/代理检测；`installer.img` 必须匹配可信哈希（`--expected-sha256` / 同级 `PREBUILT-SHA256SUMS` / 钉住值）才给出可执行 `fastboot boot` 命令；机型/版本/槽位/Fastboot 精确校验；**退出码 0=无阻断项，1=有阻断项**（另加 `--test-net` 才做连续 3 次 GitHub 稳定性测试） |
| [`scripts/fetch_official_assets.py`](./scripts/fetch_official_assets.py) | 下载并校验 `installer.img` 与开源备选 APK：钉住 tag/资产名/字节数/SHA-256 + ZIP CRC，输出 `download-manifest.json`；哈希不符/缺清单/任一资产失败均非零退出；`--dry-run` 只查询；`--allow-unpinned-assets` 才接受未钉住的新版 |
| [`scripts/extract_unlock_exe.py`](./scripts/extract_unlock_exe.py) | 纯 Python 静态解包 `.exe`/`.zip`：要求精确 1 MiB 的 ARM32 ELF ABL、已知 SM8750 SHA-256、三件套齐全、APK CRC 通过；未知 ABL 哈希默认失败，只有显式 `--allow-custom-abl-sha256` 才放行；带解压大小上限 |
| [`scripts/cold_backup_and_flash_abl.py`](./scripts/cold_backup_and_flash_abl.py) | 黄金冷备份 + 双槽 ABL 事务刷写与解锁：共享版本检测、槽位空值拒绝、APK 哈希钉住、备份逐文件核对设备端哈希且失败即停、分区容量精确校验、写入后整分区回读、异常时双槽恢复并回读验证、解锁必须回读 `unlocked: yes` 才报成功 |
| [`scripts/verify_ota_payload.py`](./scripts/verify_ota_payload.py) | 全量包校验：`--device`、`--expect-build` 必填，metadata 必须为 AB、机型/版本精确匹配且非 ColorOS 17；包内自洽与外部可信哈希（`--expected-sha256`）分层报告，未认证只返回 exit 3，需显式 `--accept-unauthenticated-source` 才继续；校验失败 exit 1 |
| [`scripts/rescue_serial_reboot.py`](./scripts/rescue_serial_reboot.py) | 安装器/更新器卡死时通过 USB CDC 串口重启回 Bootloader（Windows `COMx` 的 Win64 HANDLE 原型已显式声明；macOS `/dev/cu.usbmodem*`、Linux `/dev/ttyACM*`）。发送前必须交互确认或显式 `--yes`；Windows 端仍需实机回归 |
| [`tests/`](./tests/) | 零依赖 `unittest` 回归测试（60 项）：假 OTA/假 ABL 负向样例、备份哈希不一致、写入/回读异常回滚、Fastboot 解析缺失、解锁未确认、串口确认等门禁；运行 `python3 -m unittest discover -s tests -v` |
| [`references/slot-b-to-slot-a.md`](./references/slot-b-to-slot-a.md) | B 槽切回 A 槽实战指南（含「本地安装变灰」一键解法） |
| [`references/unlock-and-backup.md`](./references/unlock-and-backup.md) | 工具准备、Windows 驱动排查、8E vs 8E5 防误刷、Shizuku USB 一键激活、Shark `exit=13` 重试与黄金冷备份详解 |
| [`references/install-and-upgrade.md`](./references/install-and-upgrade.md) | 局域网高速代理配置（含 Windows 防火墙放行指南）、触控分区、中断续装（复用缓存）与 `v1.0.0+` 无电脑在线升级 |
| [`references/post-install-faq.md`](./references/post-install-faq.md) | 装机后必看 FAQ（关于本机型号说明、Apple Music 跳歌解法、麦克风电流声排查、原装 SUPERVOOC 80% 旁路供电、严禁安卓端系统更新、恢复原厂） |

---

## 致谢与免责声明

* 原生 macOS 移植项目与全部底层驱动均归功于 [**yzddmr6/onepluspad-2pro-macos**](https://github.com/yzddmr6/onepluspad-2pro-macos) 及所有社区贡献者。
* 刷机与解锁 Bootloader 会清空设备数据并存在操作风险，请在充分备份个人数据后按步骤确认执行；任何破坏性写入操作均需用户本人确认。
* 本次逻辑加固已通过离线单元/模拟测试；未连接真机执行写入。真实设备上的最终验证仍取决于你的具体 ColorOS 版本、USB 线材与供电状态，首次执行请按阶段提示逐步确认。
