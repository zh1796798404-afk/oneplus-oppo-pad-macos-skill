# 原生 macOS 安装、高速代理、断点续装与在线升级指南

对应上游项目：[yzddmr6/onepluspad-2pro-macos](https://github.com/yzddmr6/onepluspad-2pro-macos)（`v1.0.0` 及后续版本）。

---

## 一、获取并校验官方 `installer.img`

推荐直接运行内置脚本下载并校验 `installer.img` 与官方 **`PREBUILT-SHA256SUMS`**。脚本钉住已核验的版本/大小/SHA-256（当前 `v1.0.1`）；缺少清单、哈希不符、任一资产失败都会非零退出。成功后提供固定入口 `./work/installer.img`（同级有 `PREBUILT-SHA256SUMS`），并保留 `./work/installer/<tag>/installer.img`：
```bash
# Windows 用 python，macOS / Linux 用 python3
python3 scripts/fetch_official_assets.py --out ./work --installer-only
```

若上游发布未钉住的新 release，脚本默认拒绝；确认新版本可信后才显式追加 `--allow-unpinned-assets`，并阅读 `work/download-manifest.json` 中的 `pinned`/`sha256` 字段。

若手动下载：
1. 访问官方最新 Release：https://github.com/yzddmr6/onepluspad-2pro-macos/releases/latest
2. 下载 **`installer.img`**（约 96 MiB）和 **`PREBUILT-SHA256SUMS`**。
   * `v1.0.0` 起同一个 `installer.img` 自动根据分区表识别 **一加平板 2 Pro（`OPD2413`）**、**OPPO Pad 4 Pro（`OPD2409`）** 与 **OnePlus Pad 3（`OPD2415`）**，支持 8/12/16 GB 内存与 256/512 GB 存储。
3. 把 `installer.img` 与 `PREBUILT-SHA256SUMS` 放在同一目录，交给体检脚本验证（或直接用 `--expected-sha256` 传可信哈希）：
   ```bash
   python3 scripts/check_environment_and_device.py --installer ./你的目录/installer.img
   ```
   仅当 SHA-256 与清单/钉住值一致时才会显示校验通过；只打印哈希不算验证。

---

## 二、刷机前最后一次三项硬指标体检

让平板进入 **Bootloader Fastboot** 并连上电脑，运行：

```bash
python3 scripts/check_environment_and_device.py --installer ./work/installer.img
```

**退出码必须为 0**（脚本汇总“阻断项”；非零时不要继续）。installer 必须通过 SHA-256 验证；Fastboot 三个变量必须被精确解析并满足：
| 检查项 | 必须结果 | 若不对怎么处理 |
| --- | --- | --- |
| `is-userspace` | **`no`** | 若是 `yes`（在 `fastbootd`），先跑 `fastboot -s <SERIAL> reboot bootloader` 再查；如果一闪弹回安卓，立刻停止并排查引导是否异常 |
| `current-slot` | **`a`** | 未装过 macOS 时若为 `b`，必须回 [`slot-b-to-slot-a.md`](./slot-b-to-slot-a.md) 走全量包切回 A 槽；空值/读取失败同样阻断 |
| `unlocked` | **`yes`** | 若为 `no`，回到阶段 3 完成 Bootloader 解锁 |

校验全绿后，执行**唯一一条电脑命令**（仅临时把安装环境加载到平板内存，不直接改写分区）：

```bash
fastboot -s <SERIAL> boot ./work/installer.img
```
仅当上一步退出码为 0 时才执行；若只打印“可执行命令”而脚本本身非零退出，说明存在其它阻断项，禁止启动。

---

## 三、平板触控屏操作要点（防龟速与断电！）

1. **立刻换原装大功率充电器**：平板亮起触控安装界面后，**拔掉电脑 USB 线，改插原装充电器**！安装过程需下载约 13 GiB 文件并持续组装写盘，电量低于 30% 且未插充电器时安装器会拒绝写盘，中途断电会导致重启恢复流程。
2. **选布局与自定义分区大小**：
   * 推荐选 **`Android + macOS` 双系统**；点 **「调整大小」** 可自由拖动滑块调整 Android 预留空间（如 512 GB 机型可给 Android 留 128 GB、macOS 约 331 GB，或按需保留 16–64 GB 最小占位）。
   * 地区选「简体中文 · 中国大陆」，按提示设置管理员用户名与密码（若留默认，装好后务必用 `passwd` 修改）。
3. **关键：Wi-Fi 屏一定要填局域网 HTTP 代理！**
   * 平板需要从 GitHub 下载约 110–140 MiB 预构建包，以及从 Apple CDN 下载约 13 GiB macOS 恢复镜像与解密密钥。
   * **真实踩坑**：国内直连 GitHub 常常只有 **50–90 KB/s** 甚至卡死在 `0.0 / 0.1 GiB`；Apple CDN 也可能到 12–13 GB 时龟速卡住。
   * **正确配置**：
     1. 确保电脑和平板连的是**同一个 Wi-Fi**；
     2. 在电脑代理客户端（Clash / Mihomo / v2rayN / Shadowrocket / iKuuu 等）中打开 **「允许局域网连接 / Allow LAN」**；
     3. **Windows 防火墙检查**：若开启 Allow LAN 后 `check_environment_and_device.py` 仍提示局域网不可达，打开 Windows **设置 → 网络和 Internet → WLAN → 当前 Wi-Fi**，将网络配置文件改为 **「专用网络」**（或在 Windows 防火墙允许代理程序通过专用网络）；
     4. 在平板 Wi-Fi 界面的 **「HTTP 代理（可选）」** 填入 `check_environment_and_device.py` 测出的 **`电脑局域网IP:端口`**（如 `192.168.1.100:7890` 或 `192.168.1.100:12000`）；
     5. 建议电脑保持不休眠，防止锁屏断代理（**Windows** 可在「电源和睡眠」将接电休眠临时改为「从不」；**macOS** 可在终端运行 `caffeinate -d -i`），直到平板下载完成进入组装系统盘阶段。
4. **按住「按住 2 秒开始」开始安装**：
   * 下载（约 10–25 分钟，取决于网速）→ 组装系统盘（约 10–15 分钟）→ 写入启动引导 → 自动重启进入原生 macOS 桌面！

---

## 四、中途断电 / 卡在下载更新界面的救援方案

### 情况 A：安装中途不小心关机 / 断电
* **不要选「全新安装」重头下！**
* 重新让平板进 Bootloader Fastboot（长按电源键+音量下键约 10 秒）→ 电脑再跑一次 `fastboot -s <SERIAL> boot installer.img`；
* 平板会自动识别上次未完成的安装状态，选择界面第一项继续即可**自动复用已下载的 12+ GiB 缓存**，直接从断点继续完成组装和写盘。

### 情况 B：在线更新时忘填代理卡在 `0.0 / 0.1 GiB`，且长按电源键没反应
* 此时平板安装环境正在运行，并且通过 USB-C 暴露了内置 CDC 串口（Windows 为 `COMx`，macOS 为 `/dev/cu.usbmodem*`，Linux 为 `/dev/ttyACM*`）。
* 用数据线把平板连回电脑，运行本技能内置串口救援脚本（Win/Mac/Linux 全原生支持）：
  ```bash
  # Windows 用 python，macOS / Linux 用 python3
   python3 scripts/rescue_serial_reboot.py
   ```
* 发送前脚本会列出串口并要求确认它确实是平板安装器（人工核对后可用 `--yes` 跳过交互）；它不会盲目向任意 USB 串口写命令。确认后脚本优雅下发 `sync` 并让平板自动重启回 Bootloader Fastboot，然后用已验证的 `./work/installer.img` 再 `fastboot boot`，在 Wi-Fi 屏补填局域网代理即可满速完成升级。

### 情况 C：代理明明填对了、进度停在 40% 或 60% 但速度掉成 `0 KB`（真实高频坑！）
* **典型原因（90% 是这两条之一）**：
  1. **换了新 Wi-Fi 导致电脑局域网 IP 变了**（例如昨天是 `192.168.10.100`，今天换 Wi-Fi 变成 `192.168.1.100`），平板还在连旧 IP；
  2. **电脑代理软件在「智能分流 / 规则模式」把 `github.com` 误放直连，或当前选中节点对 GitHub 间歇性 TLS 瞬断**（实测表现：代理端口返回 `200 Connection established` 后 0.07 秒直接 `SSL_ERROR_SYSCALL` 断连，平板就一直停在 `0 KB`）。
* **10 秒精准排查与修复**：
  1. 在电脑端跑 `python3 scripts/check_environment_and_device.py --test-net`（Windows 用 `python`），核对最新的 **`电脑IP:端口`**，并看「经代理连续 3 次测 GitHub API」是否 **3/3 稳定**；
  2. 如果不是 3/3 稳定：立刻在电脑代理客户端里**切到「全局模式（Global）」并手动换一条稳定的单节点（如香港 / 日本 / 新加坡 IEPL）**，重跑 `--test-net` 确认 3/3 全绿；
  3. 确认平板代理栏填的是最新 IP:端口，点重试或稍等片刻速度就会立刻拉满（通常 1–3 MB/s 以上）。

---

## 五、后续升级新版（`v1.0.0` 及之后，保留全部数据与设置）

1. 开机出现 UniXNU 启动菜单时，点选 **「安装与更新」**；
2. 进入后选择 **「检查新版本 / 更新」**；
3. **一定记得在 Wi-Fi 页填好局域网代理**（若已存旧 Wi-Fi，可点切换网络/改代理）；
4. 仅需下载约 **140 MiB** 增量驱动与启动组件，几分钟完成升级，**完整保留你的 macOS 应用、文件和设置，以及原厂 Android**。
