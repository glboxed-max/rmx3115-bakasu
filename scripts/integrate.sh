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
# MTK's linker script knows .text/.text.hot but not clang's .text.unlikely.*
# orphan section. Any __attribute__((cold)) helper can get linked into the freed
# __init area -> panic on first exec. Removing the hint is safe, so strip it from
# BakaSU sources (older trees hit this in ksu_install_rc_hook()).
# NOTE: keep this tolerant of "no match" - the script runs with pipefail.
cold_files=$(grep -rl '__attribute__((cold))' KernelSU/kernel 2>/dev/null || true)
if [ -n "$cold_files" ]; then
  echo "$cold_files" | while read -r f; do
    sed -i 's/__attribute__((cold))//g' "$f"
    echo "  stripped cold: $f"
  done
else
  echo "  no __attribute__((cold)) in BakaSU sources, nothing to do"
fi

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
