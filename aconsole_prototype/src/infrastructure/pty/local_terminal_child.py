"""Attach the inherited PTY before replacing the child with the selected CLI."""

import fcntl
import os
import struct
import sys
import termios

if __name__ == "__main__":
    fd = sys.stdin.fileno()
    _ = fcntl.ioctl(fd, termios.TIOCSCTTY, 0)
    if not all(os.get_terminal_size(fd)):
        _ = fcntl.ioctl(fd, termios.TIOCSWINSZ, struct.pack("HHHH", 24, 80, 0, 0))
    # Process replacement is required to keep this PTY session; no shell is involved.
    os.execv(sys.argv[1], sys.argv[1:])  # noqa: S606
