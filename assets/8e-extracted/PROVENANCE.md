# 内置 8E（SM8750）载荷：来源、指纹与许可说明

本目录的 3 个二进制文件由仓库维护者于 2026-12-29 从其本机已解包的社区 SM8750（8E）解锁工具目录 `8e-extracted` 提供，用于让 Skill 在离线或不便再找解锁包时直接完成「临时 Root → 冷备份 → 刷写工程 ABL」。它们是从第三方解锁包中静态提取的原始字节，**未修改、未重打包**。

> **许可**：仓库的脚本与文档采用 MIT 许可；本目录的 3 个二进制**不属于 MIT 许可范围**，版权归各自原作者/厂商所有，仅按现状提供用于本流程，不含任何担保。若权利人认为不宜再分发，请联系仓库维护者移除或改为外部下载。
>
> **来源边界**：以上来源为维护者自述；本次上传只独立核对了文件哈希、ELF/ZIP 结构、APK 包名与签名证书自洽性，**没有追溯原始解锁 `.exe` 的发布者或验证厂商签名链**。其中 `base.apk`（Shark）是闭源第三方提权工具，只能通过提取出的原生库文件名猜测其内核利用范围，**不能把「能通过 ZIP 校验」理解为「对任意 ColorOS 版本安全」**。

## 校验值

在仓库根目录执行 `cd assets/8e-extracted && shasum -a 256 -c SHA256SUMS.txt`（Windows 可用 `certutil -hashfile <文件> SHA256` 逐项对照）。

| 文件 | 大小（字节） | SHA-256 |
| --- | ---: | --- |
| `abl_ubl.img` | 1,048,576 | `2ecda4c71c893b27863aade8c74d273720a94ef0b89188dc9cb4d313ccf20a72` |
| `base.apk` | 24,651,412 | `6e2610a8cd3c64812e0ce3ffafd352af5621c21537c68f5ea83155054dd60409` |
| `KernelSU.apk` | 13,637,206 | `b4a059ace71de2fa65cc7f12b1c58d55fc23ab25e057ee4230ce779742abe450` |

## 逐项识别结果

### `abl_ubl.img` —— 工程 ABL（用于临时提权后刷入 `abl_a` / `abl_b`）
* 结构：ELF 32-bit LSB executable，ARM（`e_machine=0x28`），statically linked，无 section header；大小精确 1 MiB。
* 二进制内可见字符串：`OPLUS SM8750 Attestation0v0`。
* SHA-256 与 `scripts/extract_unlock_exe.py`、`scripts/cold_backup_and_flash_abl.py` 中早已写死的 `KNOWN_SM8750_ABL_SHA256` **完全一致**，即社区验证的那一版镜像。
* 它仍是厂商签名的工程引导，不是可自行审计的开源固件；仅适用于 SM8750（8E）的一加平板 2 Pro（OPD2413）/ OPPO Pad 4 Pro（OPD2409），**绝不能用于 SM8850（8E5）**。

### `KernelSU.apk` —— KernelSU 管理器
* `aapt dump badging`：包名 `me.weishu.kernelsu`，`versionName=v3.3.1`，`versionCode=32680`，`minSdkVersion=31`，`targetSdkVersion=37`；原生库声明 `arm64-v8a / riscv64 / x86_64`；应用标签 `KernelSU`。
* `apksigner verify`：**Verifies**，APK Signature Scheme v2 通过（无 v1/v3）；签名者 DN `CN=KernelSU, OU=KernelSU, O=KernelSU, L=KernelSU`，签名证书 SHA-256 `c371061b19d8c7d7d6133c6a9bafe198fa944e50c1b31c9d8daa8d7f1fc2d2d6`。
* 本流程里它只作为管理器安装，用于给 `Shell (com.android.shell)` 授权；**不要**用它给原厂 Android 修补/刷入永久 Root。

### `base.apk` —— Shark 临时提权工具（闭源）
* `aapt dump badging`：包名 `com.shark.kty`，`versionName=2.6.26`，`versionCode=129`，`minSdkVersion=33`，`targetSdkVersion=37`；应用标签 `Shark`；原生代码仅 `arm64-v8a`。包内含大量随内核版本命名的 `libk*.so` 与 `libadb.so`、`libhybridmount.so` 等原生库，属于面向欧加系内核的临时提权载荷。
* `apksigner verify`：**Verifies**，APK Signature Scheme v2 通过（无 v1/v3）；签名者 DN `CN=PYB110 OneClick Tool, OU=Personal, O=PYB110, C=CN`（个人证书，非 OPPO/一加官方签名），签名证书 SHA-256 `1e1df9ced8ef251bc56344904f0de375e6eaf51e4ee586b717e4e16b8bf5a5c9`。
* 这是**闭源**第三方工具，需要授予其临时 Root 权限才能工作。请只在明确要执行本流程的平板上安装；如后续版本或安全扫描（VirusTotal 等）有告警，以更新后的版本/来源为准重新评估，不要盲目信任本目录副本。

## 脚本如何使用这 3 个文件

```bash
# 在 skill 根目录：先校验
(cd assets/8e-extracted && shasum -a 256 -c SHA256SUMS.txt)

# 用内置载荷跑冷备份 + 刷写；仍会执行机型/槽位/ColorOS 17 拦截与逐步确认
python3 scripts/cold_backup_and_flash_abl.py \
  --extracted assets/8e-extracted \
  --backup-dir ./work/tablet-backup \
  --extra-apk-dir ./work/backup-apk
```

若脚本不在 skill 根目录运行，请把 `assets/8e-extracted` 换成 `<skill安装目录的绝对路径>/assets/8e-extracted`。
