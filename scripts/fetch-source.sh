#!/usr/bin/env bash
# Fetch the realme official Android-12 (4.14.186) kernel source and BakaSU.
set -euo pipefail

KERNEL_REPO="${KERNEL_REPO:-https://github.com/realme-kernel-opensource/realme_X7_X7Pro_X7ProExtreme_X7-5G_Q2Pro_V15_V5_Q2_Narzo30pro-5G_7-5G-AndroidS-kernel-source.git}"
BAKASU_REPO="${BAKASU_REPO:-https://github.com/Baka-SU/BakaSU.git}"
BAKASU_REF="${BAKASU_REF:-v4.2.0-rc3}"

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
KDIR="$ROOT/kernel"

echo "::group::clone kernel source"
rm -rf "$KDIR"
# --depth=1 keeps the 226 MB single-commit snapshot cheap on CI
git clone --depth=1 "$KERNEL_REPO" "$KDIR"
git -C "$KDIR" log --oneline -1
echo "::endgroup::"

echo "::group::clone BakaSU ($BAKASU_REF)"
rm -rf "$KDIR/KernelSU"
# BakaSU is small, clone fully so we can check out any tag
git clone --quiet "$BAKASU_REPO" "$KDIR/KernelSU"
git -C "$KDIR/KernelSU" checkout --quiet "$BAKASU_REF" 2>/dev/null \
  || { echo "tag $BAKASU_REF not found, staying on default branch"; }
git -C "$KDIR/KernelSU" log --oneline -1
echo "::endgroup::"

# MTK 4.14 headers reference ../../../../kernel-4.14/...; self-symlink is mandatory
ln -sfn . "$KDIR/kernel-4.14"

test -d "$KDIR/arch/arm64/configs" || { echo "not a kernel tree"; exit 1; }
echo "source ready at $KDIR"
