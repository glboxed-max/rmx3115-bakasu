#!/usr/bin/env bash
# Collect artifacts; if stock/boot.img is present, also produce a flashable boot.img
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
OUT="$ROOT/out"
DIST="$ROOT/dist"
mkdir -p "$DIST"

IMG="$OUT/arch/arm64/boot/Image.gz"
test -s "$IMG" || { echo "missing $IMG"; exit 1; }
cp "$IMG" "$DIST/Image.gz"
sha256sum "$IMG" | tee "$DIST/Image.gz.sha256"

STOCK="$ROOT/stock/boot.img"
if [ "${PACKAGE_BOOT:-true}" = "true" ] && [ -s "$STOCK" ]; then
  echo "::group::repack boot.img from stock"
  python3 "$ROOT/scripts/repack_boot.py" \
    --stock "$STOCK" \
    --kernel "$IMG" \
    --out "$DIST/boot-bakasu.img" \
    --os-version 12.0.0 | tee "$DIST/boot-repack.log"
  echo "::endgroup::"
  python3 "$ROOT/scripts/repack_boot.py" --info "$DIST/boot-bakasu.img" | tee "$DIST/boot-info.txt"
  sha256sum "$DIST/boot-bakasu.img" >> "$DIST/boot-bakasu.img.sha256"
else
  echo "no stock/boot.img -> skipping boot.img packaging"
  cat > "$DIST/README.txt" <<'TXT'
Only Image.gz was built.

To also get a flashable boot.img, put your own stock boot.img at:
    stock/boot.img
and re-run the workflow. The script keeps your ramdisk/dtb/cmdline and only
swaps the kernel in, then restores the AVB footer.

Do NOT flash another model's boot.img.
TXT
fi

ls -l "$DIST"
