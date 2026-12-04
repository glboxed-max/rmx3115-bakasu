# RMX3115 BakaSU 内核 · GitHub Actions 自动编译

在 GitHub 云端把 **realme X7 Pro 至尊版（RMX3115 / MT6889 / 内核 4.14.186 / Android 12）**
的内核源码编译成带 **BakaSU** root 的内核。

内核源码用 [realme 官方 Android S 开源仓库](https://github.com/realme-kernel-opensource/realme_X7_X7Pro_X7ProExtreme_X7-5G_Q2Pro_V15_V5_Q2_Narzo30pro-5G_7-5G-AndroidS-kernel-source)，
BakaSU 用 [Baka-SU/BakaSU](https://github.com/Baka-SU/BakaSU) 的 tag。

## 为什么是「手动钩子」模式

4.14 是非 GKI 老内核，BakaSU 的 `CONFIG_KSU_TRACEPOINT_HOOK` 只支持 5.10+，
所以必须 `CONFIG_KSU_MANUAL_HOOK=y`，并在内核源码里插入 4 处钩子：

| 文件 | 钩子 |
|---|---|
| `fs/stat.c` | `ksu_handle_stat` / `ksu_handle_newfstat_ret` |
| `fs/exec.c` | `ksu_handle_execveat` / `ksu_handle_post_execveat` |
| `fs/open.c` | `ksu_handle_faccessat` |
| `kernel/reboot.c` | `ksu_handle_sys_reboot` |

setuid / initrc / input 三条走 `CONFIG_KSU_MANUAL_HOOK_AUTO_*`，由 LSM 自动挂，不用改源码。

## 用法

1. 新建一个空仓库，把本目录内容推上去（`.github/`、`scripts/`、`configs/`、`README.md`）：

   ```bash
   git init
   git add .
   git commit -m "RMX3115 BakaSU kernel CI"
   git branch -M main
   git remote add origin https://github.com/<你>/rmx3115-bakasu.git
   git push -u origin main
   ```

2. （强烈建议）把**你自己的**原厂 `boot.img` 放到 `stock/boot.img` 一起推上去。
   这样 CI 才能产出可直接 `fastboot flash boot` 的 `boot-bakasu.img`：
   它会保留你的 ramdisk / dtb / cmdline，只替换内核，并原样补回 AVB footer。

   提取方法：
   ```bash
   adb shell su -c 'dd if=/dev/block/by-name/boot of=/sdcard/boot.img'  # 已有 root 才行
   # 或者从官方线刷包 RMX3115_11_C.25 里取 boot.img
   ```

3. 仓库 → Actions → **Build BakaSU kernel** → Run workflow。
   可调参数：`bakasu_ref`（默认 `v4.2.0-rc3`）、`defconfig`、是否关模块签名、是否打包 boot。

4. 产物：
   - `Image.gz`：纯内核（给会自己打包的人）
   - `boot-bakasu`：可直接刷的 boot.img（需要 `stock/boot.img`）
   - `build-log`：失败时自动上传 `out/.config` 和 `build.log`

## 刷机

```bash
fastboot flash boot boot-bakasu.img
fastboot reboot
```

刷前务必备份原厂 boot（`fastboot flash boot 原厂boot.img` 可救回）。
刷完装 BakaSU 管理器 APK，打开后应显示已安装。

## 这套 CI 里踩过的坑（都已处理）

| 坑 | 处理 |
|---|---|
| MTK 头文件引用 `../../../../kernel-4.14/...` | `fetch-source.sh` 建 `kernel-4.14 -> .` 自引用软链 |
| clang 把 `.text.unlikely.*` 当孤儿段，链接进 `__init` → 首次 exec 直接 panic | `integrate.sh` 去掉 `ksu_install_rc_hook` 的 `__attribute__((cold))` |
| realme VINTF 兼容性检查 → 锁屏弹「设备内部出现问题」 | 强制 `CONFIG_CC_STACKPROTECTOR_STRONG=y` |
| 关掉会怎样：vendor 未签名模块加载失败 → Wi-Fi / 热点全废 | `MODULE_SIG*` 默认关闭（可关掉该开关） |
| `IKHEADERS` 在老 clang 下的 cpio 路径 bug | 关闭 `CONFIG_IKHEADERS` |
| modpost 在这棵树上报致命错误 | `KBUILD_MODPOST_WARN=1` + `SECTION_MISMATCH_WARN_ONLY=y` |

## 它不保证什么

- 没法在本机验证编译结果：这里只做了脚本/YAML 的静态检查，**第一次 CI 跑很可能还要调 1~2 轮**（MTK 树对工具链版本很敏感，失败日志会带上 `out/.config`）。
- 没开 SUSFS：SUSFS 官方已放弃非 GKI，BakaSU 文档也要求自己移植，先保证能开机拿到 root。
- 不是 GKI，所以管理器里的 LKM 修补对这台无效，只能整内核刷。

## 目录

```
.github/workflows/build-bakasu.yml   工作流（手动触发 + push 触发）
scripts/fetch-source.sh              拉官方源码 + BakaSU
scripts/integrate.sh                 接 drivers/kernelsu、兼容修复、打钩子
scripts/patch_hooks.py               4 处钩子插入（锚点匹配，失败即中断）
scripts/build.sh                     defconfig + scripts/config + make
scripts/package.sh                   收集产物、可选重打包 boot.img
scripts/repack_boot.py               boot v2 解析/重打包 + AVB footer
configs/bakasu.fragment              配置参考
stock/boot.img                       你放原厂 boot 的目录（可选）
```
