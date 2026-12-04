#!/usr/bin/env bash
# Wire BakaSU into the kernel tree the same way kernel/setup.sh does,
# then apply the manual hooks and the known-good compat fixes.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KDIR="$ROOT/kernel"

cd "$KDIR"

test -d KernelSU/kernel || { echo "BakaSU source missing (run fetch-source.sh)"; exit 1; }

echo "::group::wire drivers/kernelsu"
ln -sfn ../KernelSU/kernel drivers/kernelsu
grep -q 'kernelsu' drivers/Makefile || printf '\nobj-$(CONFIG_KSU) += kernelsu/\n' >> drivers/Makefile
grep -q 'drivers/kernelsu/Kconfig' drivers/Kconfig || sed -i '/^endmenu/i source "drivers/kernelsu/Kconfig"' drivers/Kconfig
grep -n 'kernelsu' drivers/Makefile drivers/Kconfig | head
echo "::endgroup::"

echo "::group::compat fixes"
# MTK prebuilt's linker script knows .text/.text.hot but not clang's
# .text.unlikely.* orphan section. KernelSU's ksu_install_rc_hook() is marked
# __attribute__((cold)) upstream, so it lands in .text.unlikely and gets linked
# into the freed __init area -> panic on first exec. Dropping the hint is safe.
grep -rl 'ksu_install_rc_hook' KernelSU/kernel 2>/dev/null | while read -r f; do
  if grep -q '__attribute__((cold))' "$f"; then
    sed -i 's/__attribute__((cold))//g' "$f"
    echo "  removed cold attribute: $f"
  fi
done

# Old MTK trees build fine with this; keeps modpost warnings non-fatal.
export KBUILD_MODPOST_WARN=1
echo "::endgroup::"

echo "::group::apply manual hooks"
python3 "$ROOT/scripts/patch_hooks.py" "$KDIR"
echo "::endgroup::"

echo "::group::hook sanity check"
for f in fs/stat.c fs/exec.c fs/open.c kernel/reboot.c; do
  printf '%-16s %s\n' "$f" "$(grep -c 'ksu_handle_' "$f" || true)"
done
echo "::endgroup::"

git -C "$KDIR" --no-pager diff --stat | tail -20
