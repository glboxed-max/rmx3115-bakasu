#!/usr/bin/env python3
"""
Repack an Android boot.img (header v1/v2, MTK/realme layout) with a new kernel,
keeping the stock ramdisk, dtb, cmdline and AVB footer.

Only the kernel changes, so the device keeps its own ramdisk/dtb — this is the
safe way to ship a kernel for RMX3115 instead of reusing another model's image.

Usage:
  repack_boot.py --stock stock/boot.img --kernel out/Image.gz --out boot-bakasu.img
  repack_boot.py --info boot-bakasu.img
"""
import argparse
import hashlib
import struct
import sys

HDR_FMT = "<8s10I16s512s32s1024sIQIIQ"
HDR_SIZE = struct.calcsize(HDR_FMT)          # 1660 for v2
assert HDR_SIZE == 1660, HDR_SIZE
AVB_MAGIC = b"AVBf"
FOOTER = 64
FOOTER_FMT = ">4sIIQQQ28s"
assert struct.calcsize(FOOTER_FMT) == FOOTER


def align(n, page):
    return (n + page - 1) // page * page


class Boot:
    def __init__(self, data):
        self.raw = data
        (self.magic, self.kernel_size, self.kernel_addr, self.ramdisk_size,
         self.ramdisk_addr, self.second_size, self.second_addr, self.tags_addr,
         self.page_size, self.header_version, self.os_version, self.name,
         self.cmdline, self.id, self.extra_cmdline, self.recovery_dtbo_size,
         self.recovery_dtbo_offset, self.header_size, self.dtb_size,
         self.dtb_addr) = struct.unpack_from(HDR_FMT, data, 0)
        if self.magic != b"ANDROID!":
            sys.exit(f"bad boot magic: {self.magic!r}")
        if self.header_version < 1:
            sys.exit("header v0 is not supported")

        p = self.page_size
        off = p
        self.kernel = data[off:off + self.kernel_size]
        off += align(self.kernel_size, p)
        self.ramdisk = data[off:off + self.ramdisk_size]
        off += align(self.ramdisk_size, p)
        self.second = data[off:off + self.second_size]
        off += align(self.second_size, p)
        self.recovery_dtbo = data[off:off + self.recovery_dtbo_size]
        off += align(self.recovery_dtbo_size, p)
        self.dtb = data[off:off + self.dtb_size]

        self.avb = None
        if len(data) >= FOOTER and data[-FOOTER:-FOOTER + 4] == AVB_MAGIC:
            (magic, maj, minor, orig_size, vb_off, vb_size,
             _res) = struct.unpack_from(FOOTER_FMT, data, len(data) - FOOTER)
            self.avb = {
                "major": maj, "minor": minor, "orig": orig_size,
                "offset": vb_off, "size": vb_size,
                "blob": data[vb_off:vb_off + vb_size],
            }

    def info(self):
        out = [
            ("magic", self.magic.decode()),
            ("header_version", self.header_version),
            ("page_size", self.page_size),
            ("kernel_size", self.kernel_size),
            ("ramdisk_size", self.ramdisk_size),
            ("second_size", self.second_size),
            ("dtb_size", self.dtb_size),
            ("recovery_dtbo_size", self.recovery_dtbo_size),
            ("os_version", hex(self.os_version)),
            ("cmdline", self.cmdline.split(b"\0")[0].decode("utf-8", "replace")),
            ("total_size", len(self.raw)),
            ("avb_footer", bool(self.avb)),
        ]
        if self.avb:
            out += [("avb_major", self.avb["major"]),
                    ("avb_vbmeta_size", self.avb["size"])]
        return out


def build(boot, kernel, os_version=None):
    p = boot.page_size
    parts = [kernel, boot.ramdisk, boot.second, boot.recovery_dtbo, boot.dtb]
    sizes = [len(x) for x in parts]

    digest = hashlib.sha1()
    for x in parts[0:1] + parts[1:2] + parts[2:4]:
        digest.update(x)

    hdr = struct.pack(
        HDR_FMT,
        b"ANDROID!",
        len(kernel), boot.kernel_addr,
        sizes[1], boot.ramdisk_addr,
        sizes[2], boot.second_addr,
        boot.tags_addr, p,
        boot.header_version,
        os_version if os_version is not None else boot.os_version,
        boot.name, boot.cmdline, digest.digest(), boot.extra_cmdline,
        sizes[3], boot.recovery_dtbo_offset,
        boot.header_size if boot.header_size else HDR_SIZE,
        sizes[4], boot.dtb_addr,
    )

    # mkbootimg pads the header out to one page; the kernel starts at page_size,
    # never at sizeof(header). Getting this wrong shifts every section.
    blob = bytearray(hdr)
    blob += b"\0" * (align(len(hdr), p) - len(hdr))

    for chunk in parts:
        chunk = bytes(chunk)
        blob += chunk
        blob += b"\0" * (align(len(chunk), p) - len(chunk))
    return bytes(blob)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--stock")
    ap.add_argument("--kernel")
    ap.add_argument("--out")
    ap.add_argument("--os-version", default=None,
                    help="e.g. 12.0.0 (default: keep stock value)")
    ap.add_argument("--info", nargs="?", const="", default=None)
    a = ap.parse_args()

    if a.info is not None:
        path = a.info or a.stock
        b = Boot(open(path, "rb").read())
        for k, v in b.info():
            print(f"{k:18} {v}")
        return

    if not (a.stock and a.kernel and a.out):
        sys.exit("--stock, --kernel and --out are required")

    stock = open(a.stock, "rb").read()
    boot = Boot(stock)
    kernel = open(a.kernel, "rb").read()

    os_version = None
    if a.os_version:
        ver = [int(x) for x in a.os_version.split(".")] + [0, 0]
        os_version = (ver[0] << 25) | (ver[1] << 18) | (ver[2] << 11)

    image = build(boot, kernel, os_version)
    partition = len(stock)

    print(f"stock   : {partition} bytes, page {boot.page_size}, "
          f"kernel {boot.kernel_size} -> {len(kernel)}")
    print(f"rebuild : {len(image)} bytes (before padding/AVB)")

    if boot.avb:
        vb = boot.avb["blob"]
        blob_avb = bytearray(image)
        target = partition - len(vb) - FOOTER
        if target <= len(blob_avb):
            sys.exit("new image does not fit the stock partition")
        blob_avb += b"\0" * (target - len(blob_avb))
        vb_off = len(blob_avb)
        blob_avb += vb
        footer = struct.pack(FOOTER_FMT, AVB_MAGIC, boot.avb["major"],
                             boot.avb["minor"], len(blob_avb), vb_off,
                             len(vb), b"\0" * 28)
        blob_avb += footer
        image = bytes(blob_avb)
        print(f"avb     : reused {len(vb)}-byte vbmeta at {vb_off}, footer written")
    else:
        image = image + b"\0" * (partition - len(image))
        print("avb     : stock image has no AVB footer, plain padding only")

    open(a.out, "wb").write(image)
    print(f"wrote {a.out}: {len(image)} bytes")
    check = Boot(image)
    print("verify  :", ", ".join(f"{k}={v}" for k, v in check.info()))


if __name__ == "__main__":
    main()
