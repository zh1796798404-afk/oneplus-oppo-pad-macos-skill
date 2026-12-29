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
| **Windows 10 / 11** | ✅ **完全支持** | 自动检查 `adb`/`fastboot`、引导处理设备管理器 Fastboot 黄色感叹号驱动、排查 Windows 防火墙拦截局域网代理；统一支持 `OPD2413` 与 `OPD2409` 双机型（不再受部分工具只认一加不认 OPPO 限制），免运行未知 `.exe`、防误杀报毒，且刷前强制冷备份原厂关键分区 + 原生 COM 串口救援 |
| **macOS（Apple Silicon / Intel）** | ✅ **完全支持** | 无需借 Windows 电脑、无需装虚拟机——内置纯 Python 静态解包器直接提取社区 SM8750 解锁 `.exe` 并校验，全程在 Mac 原生完成解锁与刷机 |
| **Linux（Ubuntu 等）** | ✅ **完全支持** | 同样免 Windows 静态解包、全套 Python 标准库脚本零依赖运行，支持 udev 与 `/dev/ttyACM*` 串口救援 |

### 3. 核心安全红线
* 仓库的编排流程、脚本与文档采用 MIT 许可；另在 [`assets/8e-extracted/`](./assets/8e-extracted/) 内置 **3 个**从社区 SM8750（8E）解锁包静态提取、未经修改的二进制载荷（`abl_ubl.img`、`base.apk`（Shark）、`KernelSU.apk`），每个文件的来源、签名指纹与 SHA-256 见 [`assets/8e-extracted/PROVENANCE.md`](./assets/8e-extracted/PROVENANCE.md) 和 [`SHA256SUMS.txt`](./assets/8e-extracted/SHA256SUMS.txt)。**这三个第三方二进制不属于 MIT 许可范围**，版权归各自权利人所有，仅供本流程离线使用；如权利人提出异议会立即移除。
* 仓库仍**不包含** `installer.img`、原厂全量 OTA、Apple 系统镜像或任何单机校准备份；冷备份仍强制只读导出原厂分区到你的电脑。
* 解锁前强制把原厂 `abl_a` / `abl_b`、`persist`（出厂校准）、`ocdt`、`boot_a` / `init_boot_a` / `vendor_boot_a`、`vbmeta*` 全套只读冷备份到你的电脑，刷写后立即回读校验 SHA-256，不一致自动还原。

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
| **官方 `installer.img` + `PREBUILT-SHA256SUMS`** | **Agent 一键自动下载并校验**（`scripts/fetch_official_assets.py`） | 自动从 [yzddmr6/onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos/releases/latest) 拉取最新版并核对 SHA-256 |
| **开源备选 APK**（`Shizuku` / `KernelSU-Next` / `Oplus-Multi-Root`） | **Agent 一键自动下载并校验**（`scripts/fetch_official_assets.py`） | 自动从各开源项目官方 Releases 拉取并校验 ZIP 完整性 |
| **ADB / Fastboot 与驱动** | 免费官方获取：[Platform-Tools](https://developer.android.com/tools/releases/platform-tools) / [Google USB 驱动](https://developer.android.com/studio/run/win-usb) | Agent 会指导按 Windows / macOS / Linux 一键安装 |
| **其他/更新版社区 SM8750（8E）解锁包**（可选，内置版不适用时） | 在酷安搜索「一加平板 2 Pro / OPPO Pad 4 Pro 8E 解锁」下载 | 下载后把 `.exe` 或 `.zip` 路径交给 Agent，用本技能脚本**纯静态解包并校验 ABL**（全程无需运行 `.exe`）；随后把阶段 3 的 `--extracted` 指向新目录，严禁混用 8E5 |
| **同版本官方全量包**（仅 B 槽机器需要） | 仅当体检发现处于 B 槽（`_b`）时按指引下载 | 用 `scripts/verify_ota_payload.py` 核对 `payload.bin` 真实 SHA-256 后本地安装切回 A 槽 |

---

## 本 Skill 内置了什么？（全部 6 个脚本均为零依赖 Python 3，Win/Mac/Linux 通用）

| 文件 / 目录 | 作用 |
| --- | --- |
| [`SKILL.md`](./SKILL.md) | 完整的 6 阶段 Agent 编排流程、强制暂停确认门禁、Win/Mac/Linux 全平台分流引导 |
| [`assets/8e-extracted/`](./assets/8e-extracted/) | 随仓库内置的 3 个 SM8750（8E）载荷：`abl_ubl.img`、`base.apk`（Shark 2.6.26）、`KernelSU.apk`（v3.3.1），附 [`SHA256SUMS.txt`](./assets/8e-extracted/SHA256SUMS.txt) 与 [`PROVENANCE.md`](./assets/8e-extracted/PROVENANCE.md)；第三方二进制，不在 MIT 许可内 |
| [`scripts/check_environment_and_device.py`](./scripts/check_environment_and_device.py) | 跨平台只读一键体检：检查 `adb`/`fastboot`/代理连通性（含连续 3 次 GitHub 稳定性防瞬断测速）+ 机型识别 + ColorOS 17 拦截 + A/B 槽位 + Fastboot 三项硬指标 |
| [`scripts/fetch_official_assets.py`](./scripts/fetch_official_assets.py) | 一键从官方 GitHub Releases 拉取最新版 `installer.img`（自动核对 `PREBUILT-SHA256SUMS`）与开源备选 APK（`Shizuku` / `KernelSU-Next` / `Oplus-Multi-Root`）并做完整校验 |
| [`scripts/extract_unlock_exe.py`](./scripts/extract_unlock_exe.py) | 跨平台纯 Python 静态解包器（Win/Mac/Linux 通用，绝不运行 `.exe`）：从社区 SM8750 解锁 `.exe` 或 `.zip` 安全提取 `abl_ubl.img` 与 APK，自动拦截 8E5 错包与损坏包 |
| [`scripts/cold_backup_and_flash_abl.py`](./scripts/cold_backup_and_flash_abl.py) | 交互式黄金冷备份 + `abl_a/abl_b` 双槽刷写 + 回读 SHA-256 校验与自动回滚保护（同时支持 `OPD2413` & `OPD2409`） |
| [`scripts/verify_ota_payload.py`](./scripts/verify_ota_payload.py) | 同版本官方全量包真校验：读取 `payload_properties.txt` 的 `FILE_HASH` 核对 `payload.bin` 真实 SHA-256 |
| [`scripts/rescue_serial_reboot.py`](./scripts/rescue_serial_reboot.py) | 安装器/更新器卡死时通过 USB CDC 串口安全重启回 Bootloader Fastboot（原生支持 Windows `COMx`、macOS `/dev/cu.usbmodem*` 与 Linux `/dev/ttyACM*`） |
| [`references/slot-b-to-slot-a.md`](./references/slot-b-to-slot-a.md) | B 槽切回 A 槽实战指南（含「本地安装变灰」一键解法） |
| [`references/unlock-and-backup.md`](./references/unlock-and-backup.md) | 工具准备、Windows 驱动排查、8E vs 8E5 防误刷、Shizuku USB 一键激活、Shark `exit=13` 重试与黄金冷备份详解 |
| [`references/install-and-upgrade.md`](./references/install-and-upgrade.md) | 局域网高速代理配置（含 Windows 防火墙放行指南）、触控分区、中断续装（复用缓存）与 `v1.0.0+` 无电脑在线升级 |
| [`references/post-install-faq.md`](./references/post-install-faq.md) | 装机后必看 FAQ（关于本机型号说明、Apple Music 跳歌解法、麦克风电流声排查、原装 SUPERVOOC 80% 旁路供电、严禁安卓端系统更新、恢复原厂） |

---

## 致谢与免责声明

* 原生 macOS 移植项目与全部底层驱动均归功于 [**yzddmr6/onepluspad-2pro-macos**](https://github.com/yzddmr6/onepluspad-2pro-macos) 及所有社区贡献者。
* 刷机与解锁 Bootloader 会清空设备数据并存在操作风险，请在充分备份个人数据后按步骤确认执行；任何破坏性写入操作均需用户本人确认。
