# OnePlus Pad 2 Pro / OPPO Pad 4 Pro 原生 macOS 解锁与刷机全流程 Agent Skill

> 把这个 Skill 装给你的 AI Agent（**Antigravity / Claude Code / Codex / Cursor / OpenClaw** 等），插上数据线，让 AI 手把手带你走完 **前期体检 → B 槽切回 A 槽 → 纯 Mac/Win/Linux 无损解包与冷备份 → Bootloader 解锁 → 一键刷入原生 macOS（双系统 / 单系统） → 装机后避坑与在线升级** 全流程。

基于真机实测与上游开源项目 [yzddmr6/onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos) 整理，专门面向**零基础小白**和**手里只有 MacBook、没有 Windows 电脑**的用户。

---

## 适用机型与系统要求

| 机型 | 型号代号 | 处理器 | 存储与内存 | 原厂系统要求 |
| --- | --- | --- | --- | --- |
| **一加平板 2 Pro** | `OPD2413`（含刷海外版 `24976`） | 骁龙 8 至尊版（SM8750 / 8E） | 8/12/16 GB + 256/512 GB | **ColorOS 15 / 16（严禁升级到 ColorOS 17！）** |
| **OPPO Pad 4 Pro** | `OPD2409` | 骁龙 8 至尊版（SM8750 / 8E） | 8/12/16 GB + 256/512 GB | **ColorOS 15 / 16（严禁升级到 ColorOS 17！）** |

* **电脑系统**：**macOS（Apple Silicon / Intel）、Windows、Linux 全平台均支持**。
  * 只有 MacBook 也没有关系——内置的纯 Python 静态解包器可直接安全解包社区 SM8750 解锁 `.exe`，**不需要 Windows，不需要虚拟机，不需要运行任何 `.exe`**。
* **核心安全红线**：
  * 本仓库**不包含、不分发任何原厂专有固件、Apple 系统镜像、第三方解锁二进制或单机校准文件**，仅提供开源编排流程、跨平台只读体检/校验脚本与安全防呆工具。
  * 解锁前强制把原厂 `abl_a` / `abl_b`、`persist`（出厂校准）、`ocdt`、`boot_a` / `init_boot_a` / `vendor_boot_a`、`vbmeta*` 全套只读冷备份到你的电脑，刷写后立即回读校验 SHA-256，不一致自动还原。

---

## 一分钟安装给你的 AI Agent

### 方式一：一行命令通用安装（推荐，支持 Antigravity / Claude Code / Codex / Cursor 等）

```bash
npx skills add zh1796798404-afk/oneplus-oppo-pad-macos-skill -g -y
```

### 方式二：手动 Clone 到全局 Skills 目录

```bash
# 通用标准目录（Antigravity / Claude Code / Codex 等自动发现）
git clone https://github.com/zh1796798404-afk/oneplus-oppo-pad-macos-skill.git \
  ~/.agents/skills/oneplus-oppo-pad-macos
```

*(若你的工具只读专用目录，也可按需 clone 到 `~/.gemini/config/skills/oneplus-oppo-pad-macos` 或 `~/.claude/skills/oneplus-oppo-pad-macos`。)*

---

## 安装后怎么用？（小白直接复制这句话发给 Agent）

装好 Skill 后，重启或新开一个 Agent 对话，直接把下面任意一句发给它即可：

* **全新开荒（平板刚到手 / 还没买到手先准备）**：
  > 我准备给我的 **OPPO Pad 4 Pro（或一加平板 2 Pro）** 刷入原生 macOS，我是小白，电脑是 MacBook（或 Windows），请按 `oneplus-oppo-pad-macos` 技能从头体检、准备文件并带我走完解锁 BL 和双系统刷机全流程。

* **卡在 B 槽 / 本地安装变灰**：
  > 我的平板插上电脑查出来在 B 槽，请帮我按技能里的 B 槽切回 A 槽流程处理，不要直接强切槽位。

* **卡在平板更新/下载界面或重启进不去 Fastboot**：
  > 我的平板在 macOS 安装/更新界面卡住不动了，或者下载速度只有几十 KB，请帮我按技能排查代理并用串口/Fastboot 恢复。

---

## 本 Skill 内置了什么？

| 文件 / 目录 | 作用 |
| --- | --- |
| [`SKILL.md`](./SKILL.md) | 完整的 6 阶段 Agent 执行工作流、强制暂停确认门禁、常见坑位自动分流 |
| [`scripts/check_environment_and_device.py`](./scripts/check_environment_and_device.py) | 跨平台只读一键体检：检查 `adb`/`fastboot`/代理连通性 + 机型识别 + ColorOS 17 拦截 + A/B 槽位 + Fastboot 三项硬指标 |
| [`scripts/extract_unlock_exe.py`](./scripts/extract_unlock_exe.py) | 纯 Python 静态解包器（无需 Windows）：从社区 SM8750 解锁 `.exe` 或 `.zip` 安全提取 `abl_ubl.img` 与 APK，自动拦截 8E5 错包与损坏包 |
| [`scripts/cold_backup_and_flash_abl.py`](./scripts/cold_backup_and_flash_abl.py) | 交互式黄金冷备份 + `abl_a/abl_b` 双槽刷写 + 回读 SHA-256 校验与自动回滚保护（支持 `OPD2413` & `OPD2409`） |
| [`scripts/verify_ota_payload.py`](./scripts/verify_ota_payload.py) | 同版本官方全量包真校验：读取 `payload_properties.txt` 的 `FILE_HASH` 核对 `payload.bin` 真实 SHA-256 |
| [`scripts/rescue_serial_reboot.py`](./scripts/rescue_serial_reboot.py) | 安装器/更新器卡死时通过 USB CDC 串口安全重启回 Bootloader Fastboot 的救援脚本 |
| [`references/slot-b-to-slot-a.md`](./references/slot-b-to-slot-a.md) | B 槽切回 A 槽实战指南（含「本地安装变灰」一键解法） |
| [`references/unlock-and-backup.md`](./references/unlock-and-backup.md) | 工具准备、8E vs 8E5 防误刷、Shizuku USB 一键激活、Shark `exit=13` 重试与黄金冷备份详解 |
| [`references/install-and-upgrade.md`](./references/install-and-upgrade.md) | 局域网高速代理配置、触控分区、中断续装（复用已下载缓存）与 `v1.0.0+` 无电脑在线升级 |
| [`references/post-install-faq.md`](./references/post-install-faq.md) | 装机后必看 FAQ（关于本机型号说明、Apple Music 跳歌解法、麦克风电流声排查、原装 SUPERVOOC 80% 旁路供电、严禁安卓端系统更新、恢复原厂） |

---

## 致谢与免责声明

* 原生 macOS 移植项目与全部底层驱动均归功于 [**yzddmr6/onepluspad-2pro-macos**](https://github.com/yzddmr6/onepluspad-2pro-macos) 及所有社区贡献者。
* 刷机与解锁 Bootloader 会清空设备数据并存在操作风险，请在充分备份个人数据后按步骤确认执行；任何破坏性写入操作均需用户本人确认。
