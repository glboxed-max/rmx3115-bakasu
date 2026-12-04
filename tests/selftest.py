#!/usr/bin/env python3
"""
Offline self-test for the CI helpers. Does not need a kernel tree or a device.

  python3 tests/selftest.py
"""
import pathlib
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parent.parent
PATCHER = ROOT / "scripts" / "patch_hooks.py"
REPACK = ROOT / "scripts" / "repack_boot.py"

STAT_C = """\
#include <linux/stat.h>

SYSCALL_DEFINE4(newfstatat, int, dfd, const char __user *, filename,
		struct stat __user *, statbuf, int, flag)
{
	struct kstat stat;
	int error;

	error = vfs_fstatat(dfd, filename, &stat, flag);
	if (error)
		return error;
	return cp_new_stat(&stat, statbuf);
}

SYSCALL_DEFINE4(fstatat64, int, dfd, const char __user *, filename,
		struct stat64 __user *, statbuf, int, flag)
{
	struct kstat stat;
	int error;

	error = vfs_fstatat(dfd, filename, &stat, flag);
	if (error)
		return error;
	return cp_new_stat64(&stat, statbuf);
}

#if defined(__ARCH_WANT_STAT64) || defined(__ARCH_WANT_COMPAT_STAT64)
SYSCALL_DEFINE2(fstat64, unsigned long, fd, struct stat64 __user *, statbuf)
{
	struct kstat stat;
	int error = vfs_fstat(fd, &stat);

	if (!error)
		error = cp_new_stat64(&stat, statbuf);

	return error;
}
#endif

SYSCALL_DEFINE2(newfstat, unsigned int, fd, struct stat __user *, statbuf)
{
	struct kstat stat;
	int error;

	error = vfs_fstat(fd, &stat);
	if (error)
		return error;
	error = cp_new_stat(&stat, statbuf);
	return error;
}
"""

EXEC_C = """\
static int do_execveat_common(int fd, struct filename *filename,
			      struct user_arg_ptr argv,
			      struct user_arg_ptr envp,
			      int flags)
{
	struct files_struct *displaced;
	int retval;

	if (IS_ERR(filename))
		return PTR_ERR(filename);

	retval = 0;

out_ret:
	putname(filename);
	return retval;
}
"""

OPEN_C = """\
SYSCALL_DEFINE3(faccessat, int, dfd, const char __user *, filename, int, mode)
{
	int res;
	unsigned int lookup_flags = LOOKUP_FOLLOW;

	if (mode & ~S_IRWXO)
		return -EINVAL;
	return 0;
}
"""

REBOOT_C = """\
SYSCALL_DEFINE4(reboot, int, magic1, int, magic2, unsigned int, cmd,
		void __user *, arg)
{
	char buffer[256];
	int ret = 0;

	if (!ns_capable(pid_ns->user_ns, CAP_SYS_BOOT))
		return -EPERM;
	return ret;
}
"""


def build_fake_tree(base: pathlib.Path):
    files = {
        "fs/stat.c": STAT_C,
        "fs/exec.c": EXEC_C,
        "fs/open.c": OPEN_C,
        "kernel/reboot.c": REBOOT_C,
    }
    (base / "Makefile").write_text("# fake\n")
    for rel, text in files.items():
        p = base / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    return files


def test_hooks():
    with tempfile.TemporaryDirectory() as td:
        tree = pathlib.Path(td)
        build_fake_tree(tree)

        r = subprocess.run([sys.executable, str(PATCHER), str(tree)],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr

        checks = {
            "fs/stat.c": ["ksu_handle_stat(&dfd, &filename, &flag);",
                          "ksu_handle_newfstat_ret(&fd, &statbuf);",
                          "ksu_handle_fstat64_ret(&fd, &statbuf);",
                          "extern int ksu_handle_stat("],
            "fs/exec.c": ["ksu_handle_execveat(&fd, &filename, &argv, &envp, &flags);",
                          "ksu_handle_post_execveat("],
            "fs/open.c": ["ksu_handle_faccessat(&dfd, &filename, &mode, NULL);"],
            "kernel/reboot.c": ["ksu_handle_sys_reboot(magic1, magic2, cmd, &arg);"],
        }
        for rel, needles in checks.items():
            text = (tree / rel).read_text()
            for n in needles:
                assert n in text, f"{rel}: missing {n}"

        # stat.c: the newfstatat call must land before vfs_fstatat,
        # and the fstat64/newfstat ret hook must be inside their syscalls
        stat = (tree / "fs/stat.c").read_text()
        assert stat.count("ksu_handle_stat(&dfd") == 2, "expected 2 stat hooks"
        idx_newfstat = stat.index("SYSCALL_DEFINE2(newfstat")
        idx_ret = stat.index("ksu_handle_newfstat_ret(&fd")
        assert idx_ret > idx_newfstat

        # exec: post hook must be before putname
        ex = (tree / "fs/exec.c").read_text()
        assert ex.index("ksu_handle_post_execveat(") < ex.index("putname(filename);")

        # idempotent: second run must not duplicate
        r2 = subprocess.run([sys.executable, str(PATCHER), str(tree)],
                            capture_output=True, text=True)
        assert r2.returncode == 0, r2.stdout + r2.stderr
        assert (tree / "fs/stat.c").read_text().count("ksu_handle_stat(&dfd") == 2
        print("hook patcher: OK (idempotent)")

        # failure path: break an anchor on purpose
        (tree / "kernel/reboot.c").write_text(
            REBOOT_C.replace("int ret = 0;", "int ret = 0 ;").replace(
                "SYSCALL_DEFINE4(reboot", "SYSCALL_DEFINE4(do_reboot"))
        r3 = subprocess.run([sys.executable, str(PATCHER), str(tree)],
                            capture_output=True, text=True)
        assert r3.returncode != 0, "patcher should fail on a missing anchor"
        assert "HOOK PATCH FAILED" in r3.stderr
        print("hook patcher: OK (fails loudly)")


HDR = "<8s10I16s512s32s1024sIQIIQ"
FOOTER = ">4sIIQQQ28s"


def make_boot(kernel: bytes, ramdisk: bytes, dtb: bytes, page=2048,
              partition=65536, vbmeta=b"AVB0" + b"\x11" * 124):
    import hashlib
    kh = hashlib.sha1(kernel + ramdisk + dtb).digest()

    def al(n):
        return (n + page - 1) // page * page

    hdr = struct.pack(HDR, b"ANDROID!", len(kernel), 0x80000, len(ramdisk),
                      0x7c80000, 0, 0, 0xbc80000, page, 2,
                      (12 << 25), b"rmx3115", b"bootopt=64S3", kh,
                      b"", 0, 0, 1660, len(dtb), 0xbc80000)
    body = bytearray(hdr)
    body += b"\0" * (al(len(hdr)) - len(hdr))   # header occupies one page
    for chunk in (kernel, ramdisk, dtb):
        body += chunk + b"\0" * (al(len(chunk)) - len(chunk))
    vb_off = partition - len(vbmeta) - 64
    body += b"\0" * (vb_off - len(body))
    body += vbmeta
    body += struct.pack(FOOTER, b"AVBf", 1, 2, len(body), vb_off, len(vbmeta), b"\0" * 28)
    assert len(body) == partition, (len(body), partition)
    return bytes(body)


def test_repack():
    kernel, ramdisk, dtb = b"K" * 5000, b"R" * 3000, b"D" * 1000
    stock = make_boot(kernel, ramdisk, dtb)
    with tempfile.TemporaryDirectory() as td:
        td = pathlib.Path(td)
        (td / "stock.img").write_bytes(stock)
        (td / "Image.gz").write_bytes(b"N" * 7000)
        r = subprocess.run([sys.executable, str(REPACK),
                            "--stock", str(td / "stock.img"),
                            "--kernel", str(td / "Image.gz"),
                            "--out", str(td / "boot.img")],
                           capture_output=True, text=True)
        assert r.returncode == 0, r.stdout + r.stderr
        out = (td / "boot.img").read_bytes()
        assert len(out) == len(stock), (len(out), len(stock))
        (magic, ksize, _a, rsize, _b, _c, _d, _e, page, ver, *_rest) = \
            struct.unpack_from(HDR, out, 0)
        assert magic == b"ANDROID!" and ver == 2 and page == 2048
        assert ksize == 7000, ksize
        assert rsize == len(ramdisk)
        assert out[-64:-60] == b"AVBf", "AVB footer lost"
        # ramdisk and dtb survive byte-for-byte
        body = bytearray(out[2048:])
        assert ramdisk in out and dtb in out
        print("boot repack: OK (kernel swapped, ramdisk/dtb/AVB kept)")

        r = subprocess.run([sys.executable, str(REPACK), "--info", str(td / "boot.img")],
                           capture_output=True, text=True)
        assert r.returncode == 0 and "avb_footer" in r.stdout
        print("boot info: OK")


if __name__ == "__main__":
    test_hooks()
    test_repack()
    print("\nall self-tests passed")
