# 装机后必看 FAQ 与避坑清单（基于 v1.0.0 实测）

---

## 1. 为什么 OPPO Pad 4 Pro 在「关于本机」里显示 `OnePlus Pad 2 Pro`？
* **完全正常，不是刷错了版本！**
* 上游项目用同一份 `boards/erhai/board.toml` 给一加平板 2 Pro（`OPD2413`）、OPPO Pad 4 Pro（`OPD2409`）和 OnePlus Pad 3（`OPD2415`）出包，设备树里的展示名（`product-name`）统一写的是 `OnePlus Pad 2 Pro`。
* 底层安装器已经按你的分区表精确识别了 `OPD2409` 并安全分区，两者屏幕、处理器、电池、Wi-Fi、声卡和充电硬件几乎完全同源，**对性能和兼容性零影响**。

---

## 2. 双系统的安卓端能不能更新 ColorOS 系统？
* **绝对不要在双系统里的 Android 中点系统更新！**
* 原因：
  1. ColorOS 虚拟 A/B OTA 会把新系统写进 A 槽动态分区甚至改写 `boot_a`，导致菜单里的 Android 闪一下 Logo 黑屏再也起不来，或开机菜单直接消失（见上游真实翻车记录 [#970](https://github.com/yzddmr6/onepluspad-2pro-macos/issues/970)）。
  2. 如果升到 **ColorOS 17**，新引导会封锁 Bootloader Fastboot，导致日后无法用 `installer.img` 恢复或救砖。
* **建议**：抽空切一次安卓，进 **设置 → 软件更新 → 右上角设置**，把 **「WLAN 自动下载」与「夜间自动更新」全部关闭**。
* *(注：macOS 端通过开机菜单「安装与更新」升级 `onepluspad-2pro-macos` 新版本完全安全，可以放心跟进。)*

---

## 3. Apple Music 登录成功，但点播歌曲一直循环跳歌不放声？
* **已知硬件底层限制（上游 [#431](https://github.com/yzddmr6/onepluspad-2pro-macos/issues/431) / [#718](https://github.com/yzddmr6/onepluspad-2pro-macos/issues/718)），不是刷机问题，官方明确不会绕过。**
* **原因**：macOS 自带「音乐」App 和 Safari 播放 Apple Music 订阅曲库时走苹果 **FairPlay 版权加密（DRM）**，解密密钥仅发给带苹果安全芯片的真 Mac/iOS 设备，骁龙平板申请密钥会报 `-42765` 并自动跳下一首。
* **实测可用的替代方案**：
  1. **最推荐（作者官方推荐）**：安装 **Chrome（或 Edge）**，打开 https://music.apple.com 登录畅听（Chrome 走通用 Widevine 协议，不受影响；可点 Chrome 菜单「将网页安装为应用」固定到程序坞）。
  2. **自带音乐 App 离线法**：在音乐设置里关闭「无损音频」，将歌曲按普通音质（AAC）下载到本地后可播（但在线播放和无损离线均不可用）。
  3. **其他软件**：网易云音乐、QQ 音乐、Spotify、Cider 及本地无损文件全部完全正常。
* *(同理，Apple TV+ 付费流媒体及 App Store 加密的 iPhone/iPad 应用也可能因 FairPlay 无法播放/打开。)*

---

## 4. 自带录音（语音备忘录）有底噪 / 电流声怎么办？
* **排查与改善顺序**：
  1. **先拔掉充电器与数据线用纯电池录 5 秒**：模拟麦克风（AMIC）易受充电电源纹波干扰，拔线后若明显变轻则主要是电源干扰。
  2. **调低系统输入音量**：打开 **系统设置 → 声音 → 输入**，将输入音量拉低到 **20%–35%** 左右（驱动当前采原始 48 kHz 无降噪裸声，且固定硬件增益偏高）。
  3. **开启语音备忘录「优化录音」**：录完点开该条录音 → 右上角滑块设置图标 → 打开「优化录音」即可消除大部分底噪。
  4. **全局实时 AI 降噪（彻底治本）**：安装纯 CPU 本地跑 DeepFilterNet3 的开源免费虚拟麦克风（如 [Sotto](https://github.com/naga-pavan12/sotto/releases/latest)），不依赖苹果神经网络芯片、不联网，在系统声音输入中选中虚拟麦即可全局实时消除底噪。
  5. **会议/外设**：腾讯会议/飞书/Zoom 里把软件自带音频降噪调到最高；或外接 USB-C 麦克风。（注：蓝牙耳机麦克风存在上游已知问题 [#710](https://github.com/yzddmr6/onepluspad-2pro-macos/issues/710)，暂不建议依赖蓝牙麦。）

---

## 5. `v1.0.0` 旁路供电怎么开启？
* 打开 **系统设置 → 电池 → 充电上限**（支持 **55%–100%**，长期插电推荐 **80%**）。
* 搭配 **原装 OPPO / 一加 SUPERVOOC 充电器**：充到上限后自动进入真电荷泵旁路模式，输出电流跟随平板负载动态变化，整机直吃电源、电池几乎不充不放（若重负载把电芯烤到 ≥ 43 °C，驱动会先安全暂停高压电荷泵并保持停充，降回 40 °C 以下自动恢复）。
* 搭配第三方普通 PD / PPS 充电器：到达上限同样会停充、改由主电源通路供电保护电池。

---

## 6. 以后不想用了，怎么彻底恢复原厂 Android？
* 开机进入 UniXNU 启动菜单 → **「安装与更新」** → 选择 **「恢复 Android」**（无需 Wi-Fi，约几分钟即可还原原厂启动三件套与原厂分区表；**注意会清空平板全部数据**，Bootloader 保持解锁状态）。
* **注意**：如果你当初没有刷过原厂 `abl` 的改动则恢复后即原厂系统；若你刷了社区工程 `abl_ubl.img` 且打算彻底回锁还原：
  - **警告**：在未刷回你电脑冷备份里的**原厂 `stock_abl_a.img` / `stock_abl_b.img`** 且未确认所有系统分区完全恢复原厂官方签名之前，**绝对不要贸然执行 `fastboot flashing lock`**，否则回锁后可能无法开机变砖！恢复原厂后平时保持已解锁状态即可正常使用原厂 ColorOS。

---

## 7. 日常小技巧
* **修改默认启动系统**：开机菜单进「安装与更新 → 这台平板 → 默认系统」，可自由设默认进 macOS 还是 Android。
* **系统内一键重启切换**：macOS 顶部状态栏自带控制面板可直接点重启到 Android，或在终端跑 `sudo boot-switch next android` / `sudo boot-switch next menu`。
* **核对系统版本**：
  ```bash
  sw_vers
  ioreg -p IODeviceTree -n chosen -r -l | grep system-firmware-version
  ```
