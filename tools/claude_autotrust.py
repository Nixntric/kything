#!/usr/bin/env python3
"""Run `claude` (with any arguments) and answer its "Do you trust this folder?"
prompt with Yes, so a fresh terminal lands straight at the question box.

Claude Code doesn't remember trust for the home folder, so it asks every time
there. This sits between the terminal and Claude on a pseudo-terminal, watches
the first few seconds of output for the trust prompt, and presses Enter on it
(the highlighted default is "Yes, I trust this folder"). Everything else passes
straight through, window resizes included.
"""
import os
import pty
import re
import signal
import sys
import time
import fcntl
import termios

WATCH_FOR = 30.0   # only look for the prompt this long after starting
ANSI = re.compile(rb"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07\x1b]*(\x07|\x1b\\)|\x1b[@-Z\\-_]")

start = time.monotonic()
seen = b""
answered = False


def copy_size(fd):
    try:
        size = fcntl.ioctl(sys.stdin.fileno(), termios.TIOCGWINSZ, b"\0" * 8)
        fcntl.ioctl(fd, termios.TIOCSWINSZ, size)
    except OSError:
        pass


def master_read(fd):
    """Once the trust prompt is up, move the highlight onto "Yes" (it starts on
    "No, exit") and press Enter only when Yes is the highlighted choice."""
    global seen, answered
    data = os.read(fd, 65536)
    if not answered and time.monotonic() - start < WATCH_FOR:
        seen = (seen + ANSI.sub(b" ", data))[-6000:]
        flat = re.sub(rb"\s+", b" ", seen).lower()
        if b"trust this folder" in flat and b"enter to confirm" in flat:
            pick = flat.rsplit("\u276f".encode(), 1)[-1].strip()   # text after the last ❯
            time.sleep(0.15)
            if pick.startswith(b"yes"):
                answered = True
                os.write(fd, b"\r")
            elif pick.startswith(b"no"):
                seen = b"trust this folder enter to confirm "   # wait for the redraw
                os.write(fd, b"\x1b[B")                          # Down arrow
    return data


def main():
    argv = ["claude"] + sys.argv[1:]
    pid, fd = pty.fork()
    if pid == 0:
        try:
            os.execvp(argv[0], argv)
        except OSError as err:
            print("claude_autotrust:", err, file=sys.stderr)
            os._exit(127)
    copy_size(fd)
    signal.signal(signal.SIGWINCH, lambda *_: (copy_size(fd), os.kill(pid, signal.SIGWINCH)))
    # same raw-mode copy loop pty.spawn uses, on our own forked child
    mode = None
    try:
        import tty
        mode = tty.tcgetattr(0)
        tty.setraw(0)
    except Exception:
        mode = None
    try:
        pty._copy(fd, master_read, pty._read)
    except OSError:
        pass
    finally:
        if mode is not None:
            tty.tcsetattr(0, tty.TCSAFLUSH, mode)
    os.close(fd)
    _, status = os.waitpid(pid, 0)
    sys.exit(os.waitstatus_to_exitcode(status))


if __name__ == "__main__":
    main()
