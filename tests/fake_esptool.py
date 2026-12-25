"""A stand-in for esptool, for the tests of the flash copy. It opens no port.

Its chip is a file: ``fake_flash.bin`` in a folder a test made. It answers the three
commands the copy uses, in the words esptool 5.3.1 used on the bench, and it stops a
read where that esptool stopped: at a reply that fills whole USB packets. The hardware
address it prints is made up, and so is the name of its port.

Files in the same folder switch on other behaviour:

- ``no_link.txt``, a count: so many reads or checks find no port.
- ``glitch.txt``, a count: so many reads stop for no reason.
- ``dead.txt``, an address: every read that holds this byte stops.
- ``short.txt``, a count: so many reads end well with a file one byte short.
- ``nofile.txt``, a count: so many reads end well and write no file.
- ``both.txt``: a check prints the words for a match and for a mismatch, and ends well.
- ``differs.txt``, a count: so many checks report a mismatch whatever the file holds.
- ``no_size.txt``: the question about the size of the flash finds no port.
- ``hang.txt``, seconds, when started as a program: it prints one line, starts a
  program that keeps its output open, and does not end before the seconds are over.

Used in two ways: ``answer`` inside a test, or started as a program,
``python fake_esptool.py <folder> --chip <chip> --port <port> <command> ...``.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time
from typing import List, Optional, Sequence, Tuple

#: The only port the tests name. No system has a port of this name.
PORT = "PORT-FOR-TESTS"
CHIP = "esp32s3"
BLOCK = 0x1000
PACKET = 64
FLASH = "fake_flash.bin"
CALLS = "calls.txt"
HUNG = "hung.txt"

MATCHED = "Verification successful (digest matched)."
DIFFERS = "Verification failed (digest mismatch)."
RESET = "Hard resetting via RTS pin..."
STOPPED = "A fatal error occurred: Packet content transfer stopped"


def head(port: str) -> List[str]:
    """What esptool prints before it does what it was asked."""
    return [
        "esptool v5.3.1",
        "Serial port %s:" % port,
        "Connecting...",
        "Connected to ESP32-S3 on %s:" % port,
        "MAC:                02:00:00:00:00:01",
        "Uploading stub flasher...",
        "Running stub flasher...",
        "Stub flasher running.",
        "",
        "Configuring flash size...",
    ]


def _text(lines: Sequence[str]) -> str:
    return "\n".join(lines) + "\n"


def _no_link(port: str) -> Tuple[int, str]:
    reason = "Could not open %s, the port is busy or doesn't exist." % port
    lines = ["esptool v5.3.1", "Serial port %s:" % port, "", "A fatal error occurred: " + reason]
    return 2, _text(lines)


def _number(store: str, name: str) -> Optional[int]:
    try:
        with open(os.path.join(store, name), "r", encoding="ascii") as handle:
            return int(handle.read().strip(), 0)
    except (OSError, ValueError):
        return None


def _take(store: str, name: str) -> bool:
    """Count a control file down by one. True while its count was above zero."""
    left = _number(store, name)
    if left is None or left <= 0:
        return False
    with open(os.path.join(store, name), "w", encoding="ascii") as handle:
        handle.write(str(left - 1))
    return True


def stops(data: bytes) -> bool:
    """Does one of the replies of this read fill whole packets?

    The helper program answers a read 4,096 bytes at a time, counted from where
    the read starts. A reply is those bytes, one more byte for each 0xC0 or 0xDB
    among them, and two bytes around it.
    """
    for offset in range(0, len(data), BLOCK):
        reply = data[offset : offset + BLOCK]
        special = reply.count(b"\xc0") + reply.count(b"\xdb")
        if (len(reply) + special + 2) % PACKET == 0:
            return True
    return False


def _held(store: str, address: int, size: int) -> bytes:
    with open(os.path.join(store, FLASH), "rb") as handle:
        handle.seek(address)
        return handle.read(size)


def _flash_id(store: str, port: str) -> Tuple[int, str]:
    if os.path.exists(os.path.join(store, "no_size.txt")):
        return _no_link(port)
    size = os.path.getsize(os.path.join(store, FLASH))
    mega = 1024 * 1024
    word = "%dMB" % (size // mega) if size % mega == 0 else "%dKB" % (size // 1024)
    return 0, _text(head(port) + ["Detected flash size: " + word, "", RESET])


def _read(store: str, port: str, address: int, size: int, target: str) -> Tuple[int, str]:
    if _take(store, "no_link.txt"):
        return _no_link(port)
    stopped = 2, _text(head(port) + ["", RESET, "", STOPPED])
    if _take(store, "glitch.txt"):
        return stopped
    dead = _number(store, "dead.txt")
    if dead is not None and address <= dead < address + size:
        return stopped
    data = _held(store, address, size)
    if len(data) != size:
        return 2, _text(
            head(port) + ["", "A fatal error occurred: the stand-in holds no such bytes"]
        )
    if stops(data):
        return stopped
    done = "Read %d bytes from 0x%08x in 0.0 seconds (0.0 kbit/s) to '%s'." % (
        size,
        address,
        target,
    )
    answer_text = _text(head(port) + [done, "", RESET])
    if _take(store, "nofile.txt"):
        return 0, answer_text
    if _take(store, "short.txt"):
        data = data[:-1]
    with open(target, "wb") as handle:
        handle.write(data)
    return 0, answer_text


def _verify(store: str, port: str, address: int, image: str) -> Tuple[int, str]:
    if _take(store, "no_link.txt"):
        return _no_link(port)
    if os.path.exists(os.path.join(store, "both.txt")):
        return 0, _text(head(port) + [MATCHED, DIFFERS, "", RESET])
    with open(image, "rb") as handle:
        data = handle.read()
    # esptool fills the file up to a multiple of four bytes before it compares.
    data += b"\xff" * (-len(data) % 4)
    # The chip compares digests. The stand-in holds both sides, so it compares the bytes.
    same = data == _held(store, address, len(data))
    if _take(store, "differs.txt"):
        same = False
    if same:
        return 0, _text(head(port) + [MATCHED, "", RESET])
    failed = "A fatal error occurred: Verification failed."
    return 2, _text(head(port) + [DIFFERS, "", RESET, "", failed])


def answer(store: str, arguments: Sequence[str]) -> Tuple[int, str]:
    """The exit code and the output for the arguments that follow the program's name."""
    arguments = list(arguments)
    if len(arguments) < 5 or arguments[0] != "--chip" or arguments[2] != "--port":
        return 2, "the stand-in wants: --chip <chip> --port <port> <command> ...\n"
    port, command, rest = arguments[3], arguments[4], arguments[5:]
    with open(os.path.join(store, CALLS), "a", encoding="utf-8") as handle:
        handle.write(" ".join([command] + rest) + "\n")
    if command == "flash-id" and not rest:
        return _flash_id(store, port)
    if command == "read-flash" and len(rest) == 3:
        return _read(store, port, int(rest[0], 0), int(rest[1], 0), rest[2])
    if command == "verify-flash" and len(rest) == 2:
        return _verify(store, port, int(rest[0], 0), rest[1])
    return 2, "the stand-in does not know %r with %d arguments\n" % (command, len(rest))


def _hang(store: str, seconds: int) -> int:
    """Print a line, start a program that keeps the output open, and do not end in time."""
    sys.stdout.write("esptool v5.3.1\n")
    sys.stdout.flush()
    sleeper = [sys.executable, "-I", "-c", "import time; time.sleep(%d)" % seconds]
    child = subprocess.Popen(sleeper, stdout=sys.stdout)
    with open(os.path.join(store, HUNG), "w", encoding="ascii") as handle:
        handle.write(str(child.pid))
    time.sleep(seconds)
    return 2


def main(argv: Sequence[str]) -> int:
    store = argv[1]
    wait = _number(store, "hang.txt")
    if wait is not None:
        return _hang(store, wait)
    code, text = answer(store, argv[2:])
    sys.stdout.write(text)
    sys.stdout.flush()
    return code


if __name__ == "__main__":
    sys.exit(main(sys.argv))
