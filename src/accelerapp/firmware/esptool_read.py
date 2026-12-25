"""
Start esptool for reading only, and say how each run ended.

esptool is the program that talks to the boot loader of an Espressif chip. This
module starts it for three commands, none of which writes to the chip:
``read-flash``, ``verify-flash`` and ``flash-id``. It is the one place in this
package where esptool starts, and it holds every piece of esptool's wording the
package depends on.

What it never does: it starts no command that is not in ``READ_ONLY``; it starts
nothing unless the environment variable ``XR_BOARD`` names the port it was
given; it looks for no esptool and for no port; it downloads nothing. The chip's
hardware address is taken out of the output before anything else sees it.

``docs/FLASH_COPY.md`` says what this was run with and what was never tried.
"""

from __future__ import annotations

import os
import re
import signal
import subprocess
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Optional, Pattern, Sequence, Tuple

#: The esptool commands this module starts. None of them writes to the chip.
READ_ONLY = ("read-flash", "verify-flash", "flash-id")

#: The environment variable that has to name the port before esptool starts.
GUARD = "XR_BOARD"

#: The file names an esptool program can have.
PROGRAM_FILES = ("esptool", "esptool.exe")

#: esptool's words when a read stops part of the way.
STOP_WORDS = ("Packet content transfer stopped", "Serial data stream stopped")

#: Words, in lower case, of a run that never got to talk to the chip.
LINK_WORDS = (
    "could not open",
    "failed to connect",
    "no serial data received",
    "port is busy",
    "doesn't exist",
    "write timeout",
    "clearcommerror",
)

#: What verify-flash prints when the chip's digest equals the file's, and when not.
MATCHED = "Verification successful (digest matched)."
DIFFERS = "Verification failed (digest mismatch)."

#: Seconds to wait for the output to close after a run was ended at its time limit.
GRACE = 10.0

_PORT = re.compile(r"[A-Za-z0-9/][A-Za-z0-9/._:-]*")
_CHIP = re.compile(r"esp[0-9a-z]+")
_HARDWARE_ADDRESS = re.compile(rb"[0-9A-Fa-f]{2}(?::[0-9A-Fa-f]{2}){5,7}")
_COLOUR = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]")
_FLASH_SIZE = re.compile(r"Detected flash size:\s*(\d+)\s*(KB|MB)\b")


class ReadRefused(ValueError):
    """Something this module will not start esptool with."""

    def __init__(self, field: str, reason: str) -> None:
        super().__init__(f"{field}: {reason}")
        self.field = field
        self.reason = reason


@dataclass(frozen=True)
class Run:
    """One run of esptool, as it ended."""

    #: The exit code, or None when the run was ended at its time limit.
    code: Optional[int]
    #: The output: one entry for each line that is not empty, colour codes removed.
    lines: Tuple[str, ...]
    seconds: float
    #: True when something the run started could not be ended. It may still hold the port.
    left_running: bool = False

    @property
    def text(self) -> str:
        return "\n".join(self.lines)

    @property
    def last(self) -> str:
        return self.lines[-1] if self.lines else ""


@dataclass(frozen=True)
class Read:
    """How a read-flash ended."""

    #: "ok", "stopped", "no-link", "timed-out" or "other".
    result: str
    #: The bytes that were read, for "ok" only.
    data: Optional[bytes]
    seconds: float
    #: The last line esptool printed.
    last: str
    #: For every result but "ok": what happened.
    detail: str = ""
    left_running: bool = False


@dataclass(frozen=True)
class Check:
    """How a verify-flash ended."""

    #: "matched", "differs" or "unsure".
    result: str
    seconds: float
    detail: str = ""
    left_running: bool = False


@dataclass(frozen=True)
class FlashSize:
    """What flash-id said about the size of the flash."""

    #: The size in bytes, or None when the chip's answer could not be read.
    size: Optional[int]
    detail: str = ""
    left_running: bool = False


def end_family_of(pid: int) -> None:
    """End a program and everything it started. Raises when that could not be asked for."""
    if pid <= 1:
        # 0 would mean this process's own group, and 1 the first process of the system.
        raise ProcessLookupError(f"{pid} is not a program this module started")
    if os.name == "nt":
        root = os.environ.get("SystemRoot", "C:\\Windows")
        subprocess.run(
            [os.path.join(root, "System32", "taskkill.exe"), "/PID", str(pid), "/T", "/F"],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            check=False,
        )
    else:
        # The program was started in a session of its own, so its group has its number.
        os.killpg(pid, signal.SIGKILL)


def _check_program(program: Any) -> str:
    path = str(program)
    name = os.path.basename(path)
    if os.name == "nt":
        name = name.lower()
    if not os.path.isabs(path) or name not in PROGRAM_FILES:
        raise ReadRefused(
            "esptool", f"{path!r} is not the full path of a file named esptool or esptool.exe"
        )
    if not os.path.isfile(path):
        raise ReadRefused("esptool", f"{path!r} is not a file")
    return path


def _check_word(field: str, value: Any, pattern: Pattern[str]) -> str:
    text = str(value)
    if not pattern.fullmatch(text):
        raise ReadRefused(field, f"{text!r} is not a {field} this module passes on to esptool")
    return text


def _argument(value: Any) -> str:
    """A number, or the full path of a file. Nothing else follows a command."""
    if isinstance(value, int) and not isinstance(value, bool):
        if value < 0:
            raise ReadRefused("argument", f"{value} is below zero")
        return hex(value)
    path = str(value)
    if not os.path.isabs(path):
        raise ReadRefused("argument", f"{path!r} is neither a number nor the full path of a file")
    return path


def _lines(raw: bytes) -> List[str]:
    text = _COLOUR.sub("", raw.decode("utf-8", "replace"))
    return [line.strip() for line in re.split(r"[\r\n]+", text) if line.strip()]


def _ending(run: Run, seconds: float) -> str:
    """How a run ended, for a message."""
    if run.code is None:
        return f"it did not end within {seconds:g} seconds and was ended"
    return f"exit code {run.code}: " + " / ".join(run.lines[-3:])[:300]


def _forget(path: str) -> None:
    try:
        os.remove(path)
    except OSError:
        pass


def _let_go(process: Any) -> None:
    """Stop waiting for a program whose output never closed."""

    def close() -> None:
        # On Windows this waits for the reader that communicate() left behind.
        try:
            process.stdout.close()
        except (AttributeError, OSError, ValueError):
            pass

    threading.Thread(target=close, daemon=True).start()
    try:
        process.wait(timeout=5)
    except (OSError, subprocess.SubprocessError):
        pass


class Esptool:
    """esptool for one port and one type of chip, for reading only.

    ``start`` is what starts the program, ``subprocess.Popen`` unless a test
    gives another. ``end_family`` ends a program and everything it started.
    """

    def __init__(
        self,
        program: Any,
        port: Any,
        chip: Any,
        start: Optional[Callable[..., Any]] = None,
        end_family: Optional[Callable[[int], None]] = None,
    ) -> None:
        self.program = _check_program(program)
        self.port = _check_word("port", port, _PORT)
        # The type of chip is always passed on: esptool then refuses another chip.
        self.chip = _check_word("chip", chip, _CHIP)
        self.grace = GRACE
        self._start = start if start is not None else subprocess.Popen
        self._end_family = end_family if end_family is not None else end_family_of

    def run(self, command: str, arguments: Sequence[Any], seconds: float) -> Run:
        """Start esptool with one read-only command and wait until it ends."""
        if command not in READ_ONLY:
            raise ReadRefused("command", f"{command!r} is not a read-only command")
        if os.environ.get(GUARD) != self.port:
            raise ReadRefused(
                GUARD,
                f"esptool starts only when the environment variable {GUARD} is set to {self.port}",
            )
        argv = [self.program, "--chip", self.chip, "--port", self.port, command]
        argv += [_argument(value) for value in arguments]
        options: Dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.PIPE,
            "stderr": subprocess.STDOUT,
        }
        if os.name != "nt":
            # A session of its own, so that the whole family can be ended at the time limit.
            options["start_new_session"] = True
        begun = time.monotonic()
        process = self._start(argv, **options)
        left_running = False
        try:
            raw, _ = process.communicate(timeout=seconds)
            code = process.returncode
        except subprocess.TimeoutExpired:
            raw, left_running = self._end(process)
            code = None
        except BaseException:
            # A session of its own does not get the terminal's Ctrl+C: end it here.
            self._end(process)
            raise
        raw = _HARDWARE_ADDRESS.sub(b"(left out)", raw or b"")
        return Run(code, tuple(_lines(raw)), time.monotonic() - begun, left_running)

    def _end(self, process: Any) -> Tuple[bytes, bool]:
        """End a run and all it started. The second value: is something still running?

        esptool can be a starter whose child holds the output and the port, so
        ending the one program that was started is not enough.
        """
        try:
            self._end_family(process.pid)
        except (OSError, subprocess.SubprocessError):
            pass  # the program itself is still ended, below
        try:
            process.kill()
        except OSError:
            pass
        try:
            raw, _ = process.communicate(timeout=self.grace)
            return raw or b"", False
        except subprocess.TimeoutExpired:
            pass
        # The output did not close: something of the family still has it open.
        _let_go(process)
        return b"", True

    def read_flash(self, address: int, size: int, scratch: str, seconds: float = 120.0) -> Read:
        """Read a stretch of the flash. esptool checks what it read against the chip.

        ``scratch`` is the full path of a file that is not there yet. esptool writes
        the bytes into it, and it is removed again before this returns. "ok" means
        that esptool ended well and that the file held exactly ``size`` bytes.
        """
        if os.path.lexists(scratch):
            raise ReadRefused("scratch", f"{scratch!r} is already there")
        try:
            run = self.run("read-flash", [address, size, scratch], seconds)
            result, detail, data = self._read_result(run, scratch, size, seconds)
        finally:
            _forget(scratch)
        return Read(result, data, run.seconds, run.last, detail, run.left_running)

    @staticmethod
    def _read_result(
        run: Run, scratch: str, size: int, seconds: float
    ) -> Tuple[str, str, Optional[bytes]]:
        low = run.text.lower()
        stop = any(word in run.text for word in STOP_WORDS)
        if run.code is None:
            return "timed-out", _ending(run, seconds), None
        if run.code == 0:
            if not os.path.isfile(scratch):
                return "other", "esptool ended with exit code 0 but wrote no file", None
            with open(scratch, "rb") as handle:
                data = handle.read()
            if len(data) != size:
                wrong = f"exit code 0 but the file has {len(data)} bytes, wanted {size}"
                return "other", "esptool ended with " + wrong, None
            return "ok", "", data
        if stop and "stub flasher running" in low:
            return "stopped", run.last, None
        if stop or any(word in low for word in LINK_WORDS):
            return "no-link", run.last, None
        return "other", _ending(run, seconds), None

    def verify_flash(self, address: int, image: str, seconds: float = 600.0) -> Check:
        """Have the chip compare a stretch of its flash with a file.

        The chip computes the digest of its own flash; esptool compares it with
        the file's. "matched" needs a good exit, the words for a match and no
        words for a mismatch.
        """
        run = self.run("verify-flash", [address, image], seconds)
        matched = MATCHED in run.text
        differs = DIFFERS in run.text
        if run.code == 0 and matched and not differs:
            result = "matched"
        elif run.code not in (0, None) and differs and not matched:
            result = "differs"
        else:
            result = "unsure"
        return Check(result, run.seconds, _ending(run, seconds), run.left_running)

    def flash_size(self, seconds: float = 60.0) -> FlashSize:
        """Ask the chip how large its flash is."""
        run = self.run("flash-id", [], seconds)
        found = _FLASH_SIZE.search(run.text) if run.code == 0 else None
        if found is None:
            return FlashSize(None, _ending(run, seconds), run.left_running)
        unit = 1024 if found.group(2) == "KB" else 1024 * 1024
        return FlashSize(int(found.group(1)) * unit, found.group(0), run.left_running)
