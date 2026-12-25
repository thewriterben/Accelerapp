"""What the tests of the flash copy share: a chip that is a file, and a bench around it.

Nothing here starts esptool or opens a port. The chip is ``fake_esptool``'s file, its
content is made up from a fixed seed, and the program a reader is given is an empty
file that is never started. A test picks how a read is played: inside the test
(``Bench.play``) or by starting the stand-in as a program (``Bench.child``).
"""

from __future__ import annotations

import contextlib
import functools
import os
import random
import shutil
import subprocess
import sys
from typing import Any, Callable, Iterator, List, Optional, Sequence, Tuple

from accelerapp.firmware import esptool_read, flash_copy

from . import fake_esptool

STAND_IN = os.path.abspath(fake_esptool.__file__)
PORT = fake_esptool.PORT
BLOCK = flash_copy.BLOCK
PIECE = flash_copy.PIECE

#: So many pieces at the start of a made-up flash hold random bytes; the rest is blank.
FILLED = 8


def _plain(block: bytes) -> bytearray:
    """The block without a byte that takes two bytes in a reply."""
    return bytearray(block.replace(b"\xc0", b"\x11").replace(b"\xdb", b"\x11"))


def _stopper(block: bytes, specials: int) -> bytearray:
    """A block whose reply fills whole packets. Its last byte is one of the special ones."""
    made = _plain(block)
    for index in range(specials):
        made[BLOCK - 1 - 7 * index] = 0xDB if index % 2 else 0xC0
    if not fake_esptool.stops(bytes(made)):
        raise ValueError("%d special bytes do not make a block that stops" % specials)
    return made


def _odd(block: bytes) -> bytearray:
    """A block that is read whole without a stop, and stops however it is cut in two."""
    made = _plain(block)
    for index in range(62):
        made[1 + 33 * index] = 0xDB if index % 2 else 0xC0
    made[3000] = 0xDB
    whole = bytes(made)
    cuts = [whole[:4095], whole[1:], whole[:2048]]
    if fake_esptool.stops(whole) or not all(fake_esptool.stops(cut) for cut in cuts):
        raise ValueError("the odd block is not odd")
    return made


def _moved(block: bytes) -> bytearray:
    """A block that would stop by chance, with one special byte fewer."""
    made = bytearray(block)
    for index, value in enumerate(made):
        if value in (0xC0, 0xDB):
            made[index] = 0x11
            break
    return made


@functools.lru_cache(maxsize=None)
def flash(pieces: int = 4, stoppers: Tuple[Tuple[int, int], ...] = (), odd: Tuple[int, ...] = ()):
    """A made-up flash: the same bytes every time, with blocks that stop where asked.

    ``stoppers`` are pairs of an address and a count of special bytes (62, 126 or
    190 make a block that stops); ``odd`` are addresses of blocks that stop only
    when they are cut. No other block stops.
    """
    size = pieces * PIECE
    filled = min(size, FILLED * PIECE)
    data = bytearray(random.Random(20261224).getrandbits(8 * filled).to_bytes(filled, "little"))
    data += b"\xff" * (size - filled)
    planted = dict(stoppers)
    for address in list(planted) + list(odd):
        if address % BLOCK or not 0 <= address < filled:
            raise ValueError("no block with random bytes starts at %s" % hex(address))
    for address in range(0, filled, BLOCK):
        block = bytes(data[address : address + BLOCK])
        if address in planted:
            data[address : address + BLOCK] = _stopper(block, planted[address])
        elif address in odd:
            data[address : address + BLOCK] = _odd(block)
        elif fake_esptool.stops(block):
            data[address : address + BLOCK] = _moved(block)
    return bytes(data)


def stopping_blocks(data: bytes) -> List[int]:
    """The addresses of the blocks whose reply fills whole packets, counted here."""
    found = []
    for address in range(0, len(data), BLOCK):
        if fake_esptool.stops(data[address : address + BLOCK]):
            found.append(address)
    return found


class Played:
    """A run of the stand-in that is played inside the test: no program is started.

    ``Bench.hang`` names a command and how its run hangs: "once" (until it is
    ended), "stuck" (it cannot be ended) or "interrupt" (the person presses Ctrl+C).
    """

    pid = 0

    def __init__(self, bench: "Bench", argv: Sequence[str]) -> None:
        self.bench = bench
        self.argv = list(argv)
        self.stdout = None
        self.returncode: Optional[int] = None
        self.killed = False

    def _hangs(self) -> Optional[str]:
        hang = self.bench.hang
        if hang is not None and hang[0] == self.argv[5]:
            return hang[1]
        return None

    def communicate(self, timeout: Optional[float] = None) -> Tuple[bytes, None]:
        how = self._hangs()
        if how is None:
            code, text = fake_esptool.answer(self.bench.store, self.argv[1:])
            self.returncode = code
            return text.encode("utf-8"), None
        if how == "interrupt" and not self.killed:
            raise KeyboardInterrupt()
        if how == "stuck" or (how == "once" and not self.killed):
            raise subprocess.TimeoutExpired(self.argv, timeout or 0.0)
        self.returncode = -9
        return b"esptool v5.3.1\n", None

    def kill(self) -> None:
        self.killed = True
        self.bench.kills += 1

    def wait(self, timeout: Optional[float] = None) -> Optional[int]:
        if self._hangs() == "stuck":
            raise subprocess.TimeoutExpired(self.argv, timeout or 0.0)
        return self.returncode


class Bench:
    """A folder with a made-up chip, a folder for the copy, and a record of what happened."""

    def __init__(self, folder: Any, tool: Any, copy: Any) -> None:
        self.tool = tool
        self.copy = copy
        self.folder = str(folder)
        self.store = os.path.join(self.folder, "store")
        self.out = os.path.join(self.folder, "out")
        os.mkdir(self.store)
        os.mkdir(self.out)
        # An empty file with the right name. It is given to the reader and never started.
        self.program = os.path.join(self.folder, "esptool")
        with open(self.program, "wb"):
            pass
        self.started: List[Tuple[List[str], dict]] = []
        self.ended: List[int] = []
        self.kills = 0
        self.waits: List[float] = []
        self.hang: Optional[Tuple[str, str]] = None
        self.flash = b""

    def chip(
        self,
        pieces: int = 4,
        stoppers: Sequence[Tuple[int, int]] = (),
        odd: Sequence[int] = (),
    ) -> bytes:
        """Give the stand-in a flash to hold."""
        self.flash = flash(pieces, tuple(stoppers), tuple(odd))
        with open(os.path.join(self.store, fake_esptool.FLASH), "wb") as handle:
            handle.write(self.flash)
        return self.flash

    def play(self, argv: Sequence[str], **options: Any) -> Played:
        """In the place of ``subprocess.Popen``: nothing is started."""
        self.started.append((list(argv), dict(options)))
        return Played(self, argv)

    def child(self, argv: Sequence[str], **options: Any) -> "subprocess.Popen[bytes]":
        """In the place of ``subprocess.Popen``: the stand-in is started as a program."""
        self.started.append((list(argv), dict(options)))
        command = [sys.executable, "-I", "-X", "utf8", STAND_IN, self.store] + list(argv[1:])
        return subprocess.Popen(command, **options)

    def reader(
        self,
        start: Optional[Callable[..., Any]] = None,
        end_family: Optional[Callable[[int], None]] = None,
    ) -> Any:
        """A reader on the stand-in. Unless a test says otherwise, ending a family is only noted."""
        return self.tool.Esptool(
            self.program,
            PORT,
            fake_esptool.CHIP,
            start=start or self.play,
            end_family=end_family or self.ended.append,
        )

    def job(self, reader: Any = None, say: Optional[Callable[[str], None]] = None) -> Any:
        """A copy of the stand-in's flash into the bench's folder. It never waits for real."""
        job = self.copy.Job(self.out, reader or self.reader(), len(self.flash), pause=0.0, say=say)
        job.sleep = self.waits.append
        return job

    def calls(self, word: Optional[str] = None) -> List[str]:
        """What the stand-in was asked, one line per run, or only the runs of one command."""
        try:
            with open(
                os.path.join(self.store, fake_esptool.CALLS), "r", encoding="utf-8"
            ) as handle:
                lines = handle.read().splitlines()
        except FileNotFoundError:
            return []
        if word is None:
            return lines
        return [line for line in lines if line.split(" ")[0] == word]

    def forget_calls(self) -> None:
        try:
            os.remove(os.path.join(self.store, fake_esptool.CALLS))
        except FileNotFoundError:
            pass

    def set(self, name: str, value: Any = "") -> None:
        """Write one of the stand-in's control files."""
        with open(os.path.join(self.store, name + ".txt"), "w", encoding="ascii") as handle:
            handle.write(str(value))

    def unset(self, name: str) -> None:
        try:
            os.remove(os.path.join(self.store, name + ".txt"))
        except FileNotFoundError:
            pass

    def parts(self) -> str:
        return os.path.join(self.out, self.copy.PARTS)

    def in_parts(self) -> List[str]:
        try:
            return sorted(os.listdir(self.parts()))
        except FileNotFoundError:
            return []

    def path(self, name: str) -> str:
        return os.path.join(self.out, name)


@contextlib.contextmanager
def bench(folder: Any, tool: Any = esptool_read, copy: Any = flash_copy) -> Iterator[Bench]:
    """A bench in an empty folder. While it is in use the guard names the stand-in's port.

    The port is a made-up name, and the reader of a bench starts no esptool. What the
    bench wrote is removed when it is left, so that a test run keeps no megabytes.
    """
    before = os.environ.get(tool.GUARD)
    os.environ[tool.GUARD] = PORT
    made = Bench(folder, tool, copy)
    try:
        yield made
    finally:
        shutil.rmtree(made.store, ignore_errors=True)
        shutil.rmtree(made.out, ignore_errors=True)
        if before is None:
            os.environ.pop(tool.GUARD, None)
        else:
            os.environ[tool.GUARD] = before
