#!/usr/bin/env python3
"""
Insert BakaSU manual hooks into a 4.14 kernel tree.

Anchored on real statement text (not line numbers) so it survives small source
differences, and it fails loudly when an anchor is missing instead of producing
a tree that silently lacks a hook.

Covers the "required" hooks from https://bakasu.org/guide/manual-integrate:
  fs/stat.c      ksu_handle_stat / ksu_handle_newfstat_ret
  fs/exec.c      ksu_handle_execveat / ksu_handle_post_execveat
  fs/open.c      ksu_handle_faccessat
  kernel/reboot.c ksu_handle_sys_reboot

setuid / initrc / input hooks are handled at runtime through the
CONFIG_KSU_MANUAL_HOOK_AUTO_* options (enabled in the config fragment).
"""
import sys
import pathlib

KDIR = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "kernel")
MARK = "ksu_handle_"

errors = []


def read(rel):
    p = KDIR / rel
    if not p.exists():
        errors.append(f"missing file: {rel}")
        return None, None
    return p, p.read_text(encoding="utf-8", errors="surrogateescape")


def write(p, text):
    # force LF: the patcher runs on the Windows dev box too, and CRLF in a
    # kernel tree makes the whole file show up in every diff
    with open(p, "w", encoding="utf-8", errors="surrogateescape", newline="\n") as f:
        f.write(text)


def insert_before(text, anchor, snippet, where, occurrence=None):
    idx = -1
    start = 0
    found = []
    while True:
        i = text.find(anchor, start)
        if i < 0:
            break
        found.append(i)
        start = i + 1
    if not found:
        errors.append(f"{where}: anchor not found -> {anchor.splitlines()[0]!r}")
        return text
    idx = found[0] if occurrence is None or occurrence == 0 else (
        found[occurrence] if occurrence < len(found) else found[-1])
    # insert at the beginning of the anchor's line so its indentation survives
    line_start = text.rfind("\n", 0, idx) + 1
    return text[:line_start] + snippet + text[line_start:]


def insert_at_line_start(text, idx, snippet):
    """Insert before the line that idx falls on."""
    ls = text.rfind("\n", 0, idx) + 1
    return text[:ls] + snippet + text[ls:]


def insert_after_line(text, anchor, snippet, where):
    """Insert after the whole line containing anchor (keeps C89 declaration order)."""
    i = text.find(anchor)
    if i < 0:
        errors.append(f"{where}: anchor not found -> {anchor!r}")
        return text
    eol = text.find("\n", i)
    if eol < 0:
        errors.append(f"{where}: no newline after anchor")
        return text
    return text[:eol + 1] + snippet + text[eol + 1:]


def hook_stat():
    p, t = read("fs/stat.c")
    if t is None:
        return
    if MARK in t:
        print("  fs/stat.c: already hooked, skip")
        return

    decl = """#ifdef CONFIG_KSU_MANUAL_HOOK
__attribute__((hot))
extern int ksu_handle_stat(int *dfd, const char __user **filename_user, int *flags);
extern void ksu_handle_newfstat_ret(unsigned int *fd, struct stat __user **statbuf_ptr);
#if defined(__ARCH_WANT_STAT64) || defined(__ARCH_WANT_COMPAT_STAT64)
extern void ksu_handle_fstat64_ret(unsigned long *fd, struct stat64 __user **statbuf_ptr);
#endif
#endif

"""
    t = insert_before(t, "SYSCALL_DEFINE4(newfstatat", decl, "fs/stat.c decl")

    call = """#ifdef CONFIG_KSU_MANUAL_HOOK
	ksu_handle_stat(&dfd, &filename, &flag);
#endif
"""
    # newfstatat
    t = insert_before(t, "error = vfs_fstatat(dfd, filename, &stat, flag);",
                      call, "fs/stat.c newfstatat call")

    # fstatat64 (32-bit su); optional
    if "SYSCALL_DEFINE4(fstatat64" in t:
        i = t.find("SYSCALL_DEFINE4(fstatat64")
        j = t.find("error = vfs_fstatat(dfd, filename, &stat, flag);", i)
        if j > 0:
            t = insert_at_line_start(t, j, call)

    # newfstat: hook the return so userspace gets the spoofed struct
    ret = """#ifdef CONFIG_KSU_MANUAL_HOOK
	ksu_handle_newfstat_ret(&fd, &statbuf);
#endif
"""
    i = t.find("SYSCALL_DEFINE2(newfstat")
    j = t.find("return error;", i) if i > 0 else -1
    if j > 0:
        t = insert_at_line_start(t, j, ret)
    else:
        errors.append("fs/stat.c: newfstat return anchor not found")

    # BakaSU's manual_hook_check.mk hard-fails without this one (32-bit su)
    ret64 = """#ifdef CONFIG_KSU_MANUAL_HOOK
	ksu_handle_fstat64_ret(&fd, &statbuf);
#endif
"""
    f64 = t.find("SYSCALL_DEFINE2(fstat64")
    c64 = t.find("cp_new_stat64(&stat, statbuf);", f64) if f64 > 0 else -1
    r64 = t.find("return error;", c64) if c64 > 0 else -1
    if r64 > 0:
        t = insert_at_line_start(t, r64, ret64)
    else:
        errors.append("fs/stat.c: fstat64/cp_new_stat64 anchor not found")

    write(p, t)
    print("  fs/stat.c: hooked")


def hook_exec():
    p, t = read("fs/exec.c")
    if t is None:
        return
    if MARK in t:
        print("  fs/exec.c: already hooked, skip")
        return

    decl = """#ifdef CONFIG_KSU_MANUAL_HOOK
__attribute__((hot))
extern int ksu_handle_execveat(int *fd, struct filename **filename_ptr,
				void *argv, void *envp, int *flags);
__attribute__((hot))
extern int ksu_handle_post_execveat(int *fd, struct filename **filename_ptr,
				void *argv, void *envp, int *flags, int *retval);
#endif

"""
    t = insert_before(t, "static int do_execveat_common", decl, "fs/exec.c decl")

    # after local declarations inside do_execveat_common
    fi = t.find("static int do_execveat_common")
    anchor = "int retval;"
    ri = t.find(anchor, fi)
    if ri < 0:
        errors.append("fs/exec.c: 'int retval;' not found in do_execveat_common")
    else:
        ri += len(anchor)
        pre = """
#ifdef CONFIG_KSU_MANUAL_HOOK
	ksu_handle_execveat(&fd, &filename, &argv, &envp, &flags);
#endif"""
        t = t[:ri] + pre + t[ri:]

    post = """#ifdef CONFIG_KSU_MANUAL_HOOK
	ksu_handle_post_execveat(&fd, &filename, &argv, &envp, &flags, &retval);
#endif
"""
    oi = t.find("out_ret:")
    pi = t.find("putname(filename);", oi) if oi > 0 else -1
    if pi > 0:
        t = insert_at_line_start(t, pi, post)
    else:
        errors.append("fs/exec.c: out_ret/putname anchor not found")

    write(p, t)
    print("  fs/exec.c: hooked")


def hook_open():
    p, t = read("fs/open.c")
    if t is None:
        return
    if MARK in t:
        print("  fs/open.c: already hooked, skip")
        return

    decl = """#ifdef CONFIG_KSU_MANUAL_HOOK
__attribute__((hot))
extern int ksu_handle_faccessat(int *dfd, const char __user **filename_user,
				int *mode, int *flags);
#endif

"""
    t = insert_before(t, "SYSCALL_DEFINE3(faccessat", decl, "fs/open.c decl")

    call = """#ifdef CONFIG_KSU_MANUAL_HOOK
	ksu_handle_faccessat(&dfd, &filename, &mode, NULL);
#endif
"""
    fi = t.find("SYSCALL_DEFINE3(faccessat")
    anchor = "unsigned int lookup_flags = LOOKUP_FOLLOW;"
    # must search *after* the syscall: the same declaration exists in
    # do_sys_truncate() earlier in this file
    ai = t.find(anchor, fi) if fi > 0 else -1
    if ai > 0:
        # 4.14 builds with -Wdeclaration-after-statement, so the call goes after
        # the last local declaration, not before it
        eol = t.find("\n", ai)
        t = t[:eol + 1] + call + t[eol + 1:]
    else:
        errors.append("fs/open.c: faccessat lookup_flags anchor not found")

    write(p, t)
    print("  fs/open.c: hooked")


def hook_reboot():
    p, t = read("kernel/reboot.c")
    if t is None:
        return
    if MARK in t:
        print("  kernel/reboot.c: already hooked, skip")
        return

    decl = """#ifdef CONFIG_KSU_MANUAL_HOOK
extern int ksu_handle_sys_reboot(int magic1, int magic2, unsigned int cmd, void __user **arg);
#endif

"""
    t = insert_before(t, "SYSCALL_DEFINE4(reboot", decl, "kernel/reboot.c decl")

    call = """#ifdef CONFIG_KSU_MANUAL_HOOK
	ksu_handle_sys_reboot(magic1, magic2, cmd, &arg);
#endif
"""
    fi = t.find("SYSCALL_DEFINE4(reboot")
    ai = t.find("int ret = 0;", fi)
    if ai > 0:
        ai += len("int ret = 0;")
        t = t[:ai] + "\n" + call + t[ai:]
    else:
        errors.append("kernel/reboot.c: 'int ret = 0;' anchor not found")

    write(p, t)
    print("  kernel/reboot.c: hooked")


def main():
    if not (KDIR / "Makefile").exists():
        sys.exit(f"{KDIR} does not look like a kernel tree")
    print(f"patching hooks in {KDIR}")
    hook_stat()
    hook_exec()
    hook_open()
    hook_reboot()

    if errors:
        print("\nHOOK PATCH FAILED:", file=sys.stderr)
        for e in errors:
            print("  - " + e, file=sys.stderr)
        print("\nBakaSU checks hooks at compile time; fix the anchors before building.",
              file=sys.stderr)
        sys.exit(1)
    print("all required hooks applied")


if __name__ == "__main__":
    main()
