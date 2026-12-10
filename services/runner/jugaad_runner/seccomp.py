"""A small seccomp-BPF deny-list for sandboxed jobs (x86_64 only).

Defence in depth on top of bubblewrap's namespaces: syscalls that are only useful
for escaping or attacking the kernel (ptrace, mount, kernel modules, keyrings, bpf,
userfaultfd, io_uring, new namespaces, ...) fail with EPERM. Any other architecture
or the x32 ABI kills the process. The program is handed to `bwrap --seccomp FD`.

Syscall numbers come from the kernel's `asm/unistd_64.h`; `tests/test_seccomp.py`
re-checks every number against that header when it is installed.
"""

from __future__ import annotations

import platform
import struct

AUDIT_ARCH_X86_64 = 0xC000003E
X32_SYSCALL_BIT = 0x40000000
SECCOMP_RET_KILL_PROCESS = 0x80000000
SECCOMP_RET_ERRNO = 0x00050000
SECCOMP_RET_ALLOW = 0x7FFF0000
EPERM = 1

# classic BPF opcodes
BPF_LD_W_ABS = 0x20  # BPF_LD | BPF_W | BPF_ABS
BPF_JEQ_K = 0x15  # BPF_JMP | BPF_JEQ | BPF_K
BPF_JGE_K = 0x35  # BPF_JMP | BPF_JGE | BPF_K
BPF_RET_K = 0x06  # BPF_RET | BPF_K

# offsets in struct seccomp_data
OFF_NR = 0
OFF_ARCH = 4

DENIED_X86_64: dict[str, int] = {
    "ptrace": 101,
    "syslog": 103,
    "adjtimex": 159,
    "settimeofday": 164,
    "mount": 165,
    "umount2": 166,
    "swapon": 167,
    "swapoff": 168,
    "reboot": 169,
    "sethostname": 170,
    "setdomainname": 171,
    "iopl": 172,
    "ioperm": 173,
    "init_module": 175,
    "delete_module": 176,
    "quotactl": 179,
    "pivot_root": 155,
    "chroot": 161,
    "acct": 163,
    "vhangup": 153,
    "lookup_dcookie": 212,
    "clock_settime": 227,
    "kexec_load": 246,
    "add_key": 248,
    "request_key": 249,
    "keyctl": 250,
    "unshare": 272,
    "perf_event_open": 298,
    "name_to_handle_at": 303,
    "open_by_handle_at": 304,
    "clock_adjtime": 305,
    "setns": 308,
    "process_vm_readv": 310,
    "process_vm_writev": 311,
    "finit_module": 313,
    "kexec_file_load": 320,
    "bpf": 321,
    "userfaultfd": 323,
    "io_uring_setup": 425,
    "io_uring_enter": 426,
    "io_uring_register": 427,
    "open_tree": 428,
    "move_mount": 429,
    "fsopen": 430,
    "fsconfig": 431,
    "fsmount": 432,
    "fspick": 433,
    "mount_setattr": 442,
}


def supported() -> bool:
    return platform.system() == "Linux" and platform.machine() == "x86_64"


def _insn(code: int, jt: int, jf: int, k: int) -> bytes:
    return struct.pack("=HBBI", code, jt, jf, k)


def build_filter() -> bytes:
    """Compile the deny-list to a `struct sock_filter[]` byte string."""
    if not supported():
        raise RuntimeError("the seccomp filter is only defined for Linux x86_64")
    numbers = sorted(set(DENIED_X86_64.values()))
    prog: list[bytes] = [
        _insn(BPF_LD_W_ABS, 0, 0, OFF_ARCH),
        _insn(BPF_JEQ_K, 1, 0, AUDIT_ARCH_X86_64),
        _insn(BPF_RET_K, 0, 0, SECCOMP_RET_KILL_PROCESS),
        _insn(BPF_LD_W_ABS, 0, 0, OFF_NR),
        # x32 ABI syscalls carry bit 30; refuse them outright.
        _insn(BPF_JGE_K, 0, 1, X32_SYSCALL_BIT),
        _insn(BPF_RET_K, 0, 0, SECCOMP_RET_KILL_PROCESS),
    ]
    deny_index = len(prog) + len(numbers) + 1  # after the checks and the ALLOW return
    for nr in numbers:
        here = len(prog)
        jump = deny_index - (here + 1)
        if jump > 255:
            raise RuntimeError("seccomp program too long for 8-bit jump offsets")
        prog.append(_insn(BPF_JEQ_K, jump, 0, nr))
    prog.append(_insn(BPF_RET_K, 0, 0, SECCOMP_RET_ALLOW))
    prog.append(_insn(BPF_RET_K, 0, 0, SECCOMP_RET_ERRNO | EPERM))
    return b"".join(prog)
