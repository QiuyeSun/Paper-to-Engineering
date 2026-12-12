"""Run a command confined by Landlock: writes only below --rw paths, reads only below --ro / --rw paths.

    python landbox.py --rw DIR [--rw DIR ...] --ro DIR [...] [--port 20171] -- command args...

Used on hosts where an unprivileged user cannot create namespaces (bubblewrap is unavailable).  Needs Linux >= 5.13;
TCP connects are limited to the listed ports on Linux >= 6.7.  Fails closed: no Landlock, no run."""
import ctypes
import os
import struct
import sys

libc = ctypes.CDLL(None, use_errno=True)
CREATE, ADD, RESTRICT = 444, 445, 446
FS = {1: (1 << 13) - 1, 2: (1 << 14) - 1, 3: (1 << 15) - 1, 4: (1 << 15) - 1}
EXEC, READ_FILE, READ_DIR = 1, 4, 8
RO = EXEC | READ_FILE | READ_DIR
FILE_OK = EXEC | 2 | READ_FILE | (1 << 14) | (1 << 15)


def call(n, *a):
    r = libc.syscall(n, *a)
    if r < 0:
        e = ctypes.get_errno()
        sys.exit(f"landbox: syscall {n} failed: {os.strerror(e)}")
    return r


def main():
    argv = sys.argv[1:]
    cut = argv.index("--")
    opts, cmd = argv[:cut], argv[cut + 1:]
    rw, ro, ports = [], [], []
    for k, v in zip(opts[::2], opts[1::2]):
        {"--rw": rw, "--ro": ro, "--port": ports}[k].append(v)
    abi = libc.syscall(CREATE, None, 0, 1)
    if abi < 1:
        sys.exit("landbox: Landlock is not available on this kernel")
    fs = FS[min(abi, 4)] if abi < 5 else (1 << 16) - 1
    net = 2 if abi >= 4 and ports else 0  # CONNECT_TCP
    attr = struct.pack("QQ", fs, net) if abi >= 4 else struct.pack("Q", fs)
    rs = call(CREATE, attr, ctypes.c_size_t(len(attr)), 0)
    for paths, acc in ((ro, RO), (rw, fs)):
        for p in paths:
            p = os.path.realpath(os.path.expanduser(p))
            if not os.path.exists(p):
                continue
            fd = os.open(p, os.O_PATH | os.O_CLOEXEC)
            a = acc & fs
            if not os.path.isdir(p):
                a &= FILE_OK
            call(ADD, rs, 1, struct.pack("=Qi", a, fd), 0)
            os.close(fd)
    for p in ports if net else []:
        call(ADD, rs, 2, struct.pack("QQ", 2, int(p)), 0)
    if libc.prctl(38, 1, 0, 0, 0):
        sys.exit("landbox: no_new_privs failed")
    call(RESTRICT, rs, 0)
    os.execvp(cmd[0], cmd)


main()
