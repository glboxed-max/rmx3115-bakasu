#!/usr/bin/env bash
# Configure and build the kernel.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KDIR="$ROOT/kernel"
OUT="$ROOT/out"
DEFCONFIG="${DEFCONFIG:-k6889v1_64_defconfig}"
TC="$ROOT/toolchain"

export PATH="$TC/clang/bin:$TC/gcc64/bin:$TC/gcc32/bin:$PATH"
export ARCH=arm64
export CROSS_COMPILE=aarch64-linux-android-
export CROSS_COMPILE_ARM32=arm-linux-androideabi-
export CLANG_TRIPLE=aarch64-linux-gnu-
export KBUILD_BUILD_USER=ci
export KBUILD_BUILD_HOST=github-actions
export KBUILD_BUILD_VERSION=1
export KBUILD_MODPOST_WARN=1
export CC="ccache clang"
export LD=ld.lld
export AR=llvm-ar
export NM=llvm-nm
export OBJCOPY=llvm-objcopy
export OBJDUMP=llvm-objdump
export STRIP=llvm-strip

mkdir -p "$OUT"
cd "$KDIR"

echo "::group::configure ($DEFCONFIG)"
make -s O="$OUT" "$DEFCONFIG"
# this tree ships scripts/config as a bash script, nothing to build
test -f "$KDIR/scripts/config" || { echo "scripts/config missing"; exit 1; }

CFG="$OUT/.config"

# --- BakaSU / hooking mode (4.14 has no tracepoints -> manual hook only) ---
"$KDIR/scripts/config" --file "$CFG" \
  -e KSU \
  -e KSU_MANUAL_HOOK \
  -e KSU_MANUAL_HOOK_AUTO_SETUID_HOOK \
  -e KSU_MANUAL_HOOK_AUTO_INITRC_HOOK \
  -e KSU_MANUAL_HOOK_AUTO_INPUT_HOOK \
  -e KSU_MULTI_MANAGER_SUPPORT \
  -d KSU_DEBUG \
  -d KSU_SUSFS \
  -d KSU_TRACEPOINT_HOOK

# --- realme VINTF check requires stack protector on this 4.14 kernel ---
"$KDIR/scripts/config" --file "$CFG" \
  -e CC_STACKPROTECTOR \
  -e CC_STACKPROTECTOR_STRONG

# --- module signatures: stock vendor .ko files are unsigned ---
if [ "${DISABLE_MODULE_SIG:-true}" = "true" ]; then
  "$KDIR/scripts/config" --file "$CFG" \
    -d MODULE_SIG -d MODULE_SIG_FORCE -d MODULE_SIG_ALL
fi

# --- modpost / kheaders quirks of this MTK tree ---
"$KDIR/scripts/config" --file "$CFG" \
  -e SECTION_MISMATCH_WARN_ONLY \
  -d IKHEADERS

make -s O="$OUT" olddefconfig

echo "--- effective KSU config ---"
grep -E 'CONFIG_(KSU|CC_STACKPROTECTOR|MODULE_SIG|SECTION_MISMATCH|IKHEADERS)' "$CFG" || true
echo "::endgroup::"

echo "::group::build"
# EXTRA_KCFLAGS is only needed if a future toolchain trips on old code.
KCFLAGS="${EXTRA_KCFLAGS:-}" \
make -j"$(nproc)" O="$OUT" \
  CC="$CC" LD="$LD" AR="$AR" NM="$NM" OBJCOPY="$OBJCOPY" OBJDUMP="$OBJDUMP" STRIP="$STRIP" \
  HOSTCC=gcc HOSTCXX=g++ \
  CLANG_TRIPLE="$CLANG_TRIPLE" \
  CROSS_COMPILE="$CROSS_COMPILE" CROSS_COMPILE_ARM32="$CROSS_COMPILE_ARM32" \
  2>&1 | tee "$ROOT/build.log"
echo "::endgroup::"

test -s "$OUT/arch/arm64/boot/Image.gz" || { echo "no Image.gz produced"; exit 1; }
ls -l "$OUT/arch/arm64/boot/Image.gz"
