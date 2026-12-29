# Bootloader 解锁、安全静态解包与黄金冷备份指南（Windows / macOS / Linux 通用）

本指南适用于 **一加平板 2 Pro（`OPD2413`）** 与 **OPPO Pad 4 Pro（`OPD2409`）**，均搭载高通骁龙 8 至尊版（**SM8750 / 8E**）。**Windows、macOS、Linux 电脑均可直接按本指南操作**（Windows 终端将命令里的 `python3` 替换为 `python` 即可）。

---

## 一、所需文件与获取方式

> **本仓库已内置 3 个已提取的 SM8750（8E）载荷**：[`assets/8e-extracted/`](../assets/8e-extracted/) 下的 `abl_ubl.img`、`KernelSU.apk`、`base.apk`（Shark 2.6.26），由维护者从社区解锁包静态提取且未修改。它们属于第三方二进制（工程 ABL 为厂商签名固件，Shark 为闭源提权工具），**不属于仓库 MIT 许可范围**，版权归各自权利人；来源自述、APK 包名/签名证书指纹与逐项识别结果见 [`PROVENANCE.md`](../assets/8e-extracted/PROVENANCE.md)，SHA-256 清单见 [`SHA256SUMS.txt`](../assets/8e-extracted/SHA256SUMS.txt)。如内置版本不适用，也可按下文自行获取新版并静态解包。

### 1. 社区 SM8750（8E）解锁载荷（仓库已内置；也可自取新版）
* **直接使用内置版**：在仓库根目录执行 `(cd assets/8e-extracted && shasum -a 256 -c SHA256SUMS.txt)`，看到 3 个 `OK` 后，把阶段 3 命令的 `--extracted` 指向 `assets/8e-extracted` 即可；Windows 用 `certutil -hashfile <文件> SHA256` 逐项对照 [`SHA256SUMS.txt`](../assets/8e-extracted/SHA256SUMS.txt)。内置 `abl_ubl.img` 的 SHA-256 已与两个脚本里的 `KNOWN_SM8750_ABL_SHA256` 一致，`base.apk` 经 `aapt`/`apksigner` 识别为 `com.shark.kty` 2.6.26（个人证书 `PYB110 OneClick Tool` 签名，仅 arm64-v8a 原生代码），`KernelSU.apk` 为 `me.weishu.kernelsu` v3.3.1（`CN=KernelSU` 证书签名）。
* **或自行获取其他/更新版**：在酷安（搜索「一加平板 2 Pro 解锁」「OPPO Pad 4 Pro 8E 解锁」等最新实测贴）获取适用于 **欧加真骁龙 8E（SM8750）** 的一键解锁包（常见为 PyInstaller 打包的 `.exe` 或 `.zip`，内含 1 MiB 工程 `abl_ubl.img`、`KernelSU.apk` 与 `base.apk` / Shark）。获取后按下文第二节静态解包，并把 `--extracted` 指向新目录；不要与 `8E5` 文件混放。
* **⚠️ 致命防呆警告（绝对不能搞混！）**：
  - **严禁使用 `8E5`（骁龙 8 Elite Gen 5 / SM8850）的解锁工具！** 刷错 `abl` 会直接黑砖。
  - 若下载的压缩包里同时有「一加 pad2pro 专用」「欧加真 8E 解锁文件」「8E5 解锁」，**立刻删掉 `8E5` 目录**，只留 SM8750（8E）文件。
  - 实测中，部分「一加 pad2pro 专用.exe」脚本逻辑写死了只认 `OPD2413`，会拒绝 `OPD2409`，但两者内嵌的 SM8750 工程 `abl_ubl.img` 字节级一致——使用本 Skill 的静态解包器 + `cold_backup_and_flash_abl.py` 可安全统一支持 `OPD2413` 和 `OPD2409` 双机型。

### 2. 官方开源备选 APK 与工具直达链接（可用脚本一键拉取并校验）
可直接运行 `python3 scripts/fetch_official_assets.py --out ./work`（Windows 用 `python`）自动下载并校验以下全部开源文件，也可按需手动从官方地址下载：
* **Google Android SDK Platform-Tools（`adb` / `fastboot`）**：https://developer.android.com/tools/releases/platform-tools
* **Windows Google USB 驱动（Fastboot 黄色感叹号用）**：https://developer.android.com/studio/run/win-usb
* **Shizuku（`RikkaApps/Shizuku`）**：https://github.com/RikkaApps/Shizuku/releases/latest （供 Shark 提权授权使用；本技能脚本支持通过 USB ADB 直接运行 `start.sh` 一键免配对激活）
* **KernelSU-Next（`KernelSU-Next/KernelSU-Next`）**：https://github.com/KernelSU-Next/KernelSU-Next/releases/latest （若原版 KernelSU 管理器不兼容当前内核，可直接顶上）
* **Oplus-Multi-Root（`touchscale/Oplus-Multi-Root`）**：https://github.com/touchscale/Oplus-Multi-Root/releases/latest （万一当前 ColorOS 16 小版本内核未被 Shark 收录时的开源备选提权工具）
* *(下载提醒：通过代理从 GitHub 下载 APK 时，务必校验精确大小并用 `zipfile.testzip()` 验证完整，避免代理静默截断。)*

---

## 二、全平台纯 Python 静态解包 `.exe`（Windows / macOS / Linux 通用）

不管你是 Windows（避免未知 `.exe` 被杀毒软件拦截或脚本只认单一机型），还是 macOS / Linux（没有 Windows 电脑），都推荐直接用本技能内置的纯 Python 静态解包脚本，**绝不执行 `.exe`**：

```bash
# Windows 用 python，macOS / Linux 用 python3
python3 scripts/extract_unlock_exe.py /path/to/欧加真8E解锁文件.exe --out ./work/8e-extracted
```

脚本会：
1. 以只读二进制方式解析 PyInstaller CArchive（或 `.zip`）；
2. 自动提取 `abl_ubl.img`、`KernelSU.apk`、`base.apk`（Shark）；
3. 校验 `abl_ubl.img` 必须满足：精确 `1,048,576` 字节（1 MiB）、合法 32 位小端 ARM ELF 可执行文件、不含 8E5/SM8850 特征，并核对社区广泛验证的 SM8750 工程 ABL SHA-256。哈希不匹配默认视为失败、非零退出；只有显式加 `--allow-custom-abl-sha256` 才会放行自定义镜像，且随后 `cold_backup_and_flash_abl.py` 仍需再次显式加同名开关；
4. 必须同时提取出 `KernelSU.apk` 与 `base.apk`（或 `Shark.apk`），并对每个 `.apk` 运行 `zipfile.testzip()`；缺文件或 CRC 失败即失败；
5. 归档单文件/总量有上限，畸形或超大条目会被拒绝。

---

## 三、执行临时 Root、黄金冷备份与解锁

确保平板已开启 **USB 调试** + **OEM 解锁**、当前处于 **A 槽（`_a`）**、并且已备份重要资料，然后在 skill 根目录运行（用内置载荷；若你已自行解包新版，把 `--extracted` 改为 `./work/8e-extracted`）：

```bash
python3 scripts/cold_backup_and_flash_abl.py \
  --extracted assets/8e-extracted \
  --backup-dir ./work/tablet-backup \
  --extra-apk-dir ./work/backup-apk
```

### Windows 专属高频坑：ADB 能认，但重启到 Fastboot 后 `fastboot devices` 为空
* 这是 Windows 最常见的问题（缺少 Fastboot 驱动，**不是**平板变砖）：
  1. 保持平板停在 Fastboot 并插着线，右键 Windows「开始」按钮 → 打开 **「设备管理器」**；
  2. 看 **「其他设备」** 下有没有带黄色感叹号的 `Android` / `Fastboot` / `OPD24xx`；
  3. **最省事解法**：打开 Windows **设置 → Windows 更新 → 高级选项 → 可选更新 → 驱动程序更新**，勾选并安装 `Google, Inc. - Other hardware - Android Bootloader Interface`（或安装 OPPO / 一加官方 USB 驱动）；
  4. 装完后再跑 `fastboot devices` 就能立刻看到平板序列号了。

### 实测高频坑位提醒

1. **Shizuku 一键 USB 激活**：
   * 正常流程里 Shizuku 会让你折腾「无线调试配对码」；脚本装好 Shizuku 后会自动在平板上拉起一次 Shizuku 并用 USB ADB 执行 `sh /storage/emulated/0/Android/data/moe.shizuku.privileged.api/start.sh` 直接激活，一步省事。
   * 如果提示 `start.sh` 尚未生成，先在平板屏幕上点开一次 Shizuku 主界面，再重跑脚本或点击「无线调试启动」即可。
2. **Shark 第一次点「一键越狱」常报 `exit=13` / `KernelSU module not loaded`**：
   * **完全正常！** 按 Shark 手册说明，**直接再点一次「一键越狱」**，第二次通常会立刻加载成功并显示「工作中 [越狱模式]」。
3. **一定要在 KernelSU 里给 `Shell` 授权**：
   * 提权成功后，打开 KernelSU 管理器 → 底部「超级用户」→ 找到 **`Shell (com.android.shell)`** 打开授权开关，电脑端脚本才拥有 `su -c` 权限进行只读备份与刷写。
4. **不要给安卓刷永久 Root**：
   * 千万不要在 KernelSU 里点「安装 / 修补 `init_boot`」去装永久 Root！我们的临时 Root 仅用于当前会话导出冷备份和刷 `abl_a/b`，重启后原厂安卓依然干干净净。
5. **永久保留 `--backup-dir` 黄金冷备份**：
   * 脚本会在刷写任何字节之前，先把设备上实际存在的以下关键分区全部只读拉回电脑，并对每个文件核对“设备端远程备份 SHA-256 == 本地拉取文件 SHA-256”，随后写 `BACKUP-SHA256SUMS.txt`、`backup-manifest.json`：
     - `stock_abl_a.img`、`stock_abl_b.img`（原厂引导，误升 ColorOS 17 或回锁救命用）
     - `stock_persist.img`（单机出厂传感器/无线/DRM 校准，丢了不可再生！）
     - `stock_ocdt.img`、`stock_engineering_cdt*.img`
     - A/B 两套 `stock_boot_*.img`、`stock_init_boot_*.img`、`stock_vendor_boot_*.img`、`stock_dtbo_*.img` 以及全部 `stock_vbmeta*.img`
   * **任一分区缺失/读取失败/拉取失败/哈希缺失或不一致都会立即中止，不会继续确认刷写**。本地备份目录权限 700、文件 600；设备端 `abl_*.bak` 在拉取后收回 600 权限，仅保留到双槽事务闭环。
   * 提醒用户把这个时间戳文件夹长期留存或传到个人网盘加密备份，**绝不公开分享**（含单机校准信息）。
6. **写入容量与回滚**：
   * 写入前脚本会经 `blockdev --getsize64`（失败则读 sysfs 扇区数）确认 `abl_a/b` 实际容量都恰为 `1,048,576` 字节；不匹配/读不到即拒绝写入。
   * 双槽写入任一步失败、回读哈希缺失或不一致、异常/中断，都会自动恢复 **abl_a 与 abl_b 两槽**并逐槽回读整分区哈希核对原厂备份；还原也失败时会保留设备端备份并打印人工恢复命令。
7. **解锁确认与重启进安卓向导怎么办？**
   * 执行 `fastboot flashing unlock` 后，平板弹出英文解锁确认画面：**按两下音量下键选中 `UNLOCK THE BOOTLOADER`，再按一下电源键确认**。
   * 确认后平板会清盘并可能重启进入安卓开机向导（或反复提示 5 秒警告进向导）：
     - 如果长按「电源键 + 音量下键 10 秒」仍然进了安卓开机向导：别纠结盲按组合键，**直接一路快速跳过安卓开机向导进入桌面**（不用连网、不用登录账号）→ 再次连点 7 次版本号开 USB 调试；若 `adb -s <序列号> shell getprop ro.boot.flash.locked` 返回 `0`，说明已解锁（脚本此时也会回读确认）→ 再执行 `adb reboot bootloader` 稳进真正的 Bootloader Fastboot！
     - 进了 Fastboot 后立刻用体检脚本核对 `is-userspace: no`、`current-slot: a`、`unlocked: yes`。
