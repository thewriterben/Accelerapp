"""
Copy the whole flash of a board into a file, in pieces, and check it against the chip.

Why in pieces: with esptool 5.3.1 and its default helper program, a read over the
chip's own USB connection stops at any block of 4,096 bytes whose reply fills whole
USB packets of 64 bytes. ``docs/FLASH_COPY.md`` has the fault, the method, and what
was measured on one board.

The method: the flash is read in pieces of 256 KiB. A read that stops is halved until
one block is left, and that block is read in two parts. A read is kept only when esptool
ended with exit code 0 and its file has the full length. ``finish`` joins the pieces,
has the chip compute the digest of its whole flash, and gives the file its final name
only when esptool reports that the digest matched.

This module starts no program and opens no port: the reader it is given does. It
writes only into the folder it is given, and only files with its own names.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import stat
import time
from collections import Counter
from contextlib import contextmanager
from typing import Any, Callable, Dict, Iterator, List, Optional, Sequence, Tuple

#: Bytes in one block: the helper program answers a read one block at a time.
BLOCK = 0x1000

#: Bytes in one piece. A copy that was cut off goes on at the first piece that is missing.
PIECE = 0x40000

#: Bytes in one packet of the chip's own USB connection.
PACKET = 64

#: The ways one block is read in two parts, in the order they are tried.
CUTS = ((BLOCK - 1, 1), (1, BLOCK - 1), (BLOCK // 2, BLOCK // 2))

#: The names this module uses in the folder a copy is kept in.
IMAGE = "flash-copy.bin"
UNCHECKED = "flash-copy.unchecked.bin"
KEPT_LOG = "flash-copy.attempts.jsonl"
REPORT = "flash-copy.report.json"
LOCK = "flash-copy.lock"
PARTS = "flash-copy.parts"

#: The log of every read, in the parts folder while a copy is being made.
LOG = "attempts.jsonl"

_OWN_FILE = re.compile(r"piece_[0-9a-f]{8}\.bin(\.new)?|attempt-[0-9a-f]{8}-[0-9]+\.tmp")
_SIZE_WORD = re.compile(r"([0-9]+)(KB|MB)", re.IGNORECASE)
_JUNCTION = 0xA0000003


class GiveUp(Exception):
    """The copy or the check stopped. The message says why, and what to do next."""


class CopyRefused(ValueError):
    """Something this module will not work with."""

    def __init__(self, field: str, reason: str) -> None:
        super().__init__(f"{field}: {reason}")
        self.field = field
        self.reason = reason


def flash_size_from(text: Any) -> int:
    """A size as a person writes it: 16MB, 512KB, a number of bytes, or 0x1000000."""
    word = str(text).strip()
    found = _SIZE_WORD.fullmatch(word)
    try:
        if found:
            unit = 1024 if found.group(2).upper() == "KB" else 1024 * 1024
            return int(found.group(1)) * unit
        return int(word, 0)
    except ValueError:
        raise CopyRefused(
            "flash_size", f"{word!r} is not a size: write 16MB, a number of bytes, or 0x1000000"
        ) from None


def escapes(data: bytes) -> int:
    """How many bytes of a reply are sent as two: the two values the framing uses itself."""
    return data.count(0xC0) + data.count(0xDB)


def fills_whole_packets(reply: bytes) -> bool:
    """Is this a reply the default helper program of esptool 5.3.1 stops at?

    A reply goes out as its bytes, one more for each byte the framing escapes,
    and one framing byte at each end.
    """
    return (len(reply) + escapes(reply) + 2) % PACKET == 0


def steady(action: Callable[..., Any], *args: Any) -> Any:
    """Do something with a file, trying again while Windows says it is in use."""
    for wait in (0.05, 0.1, 0.2, 0.3, 0.4):
        try:
            return action(*args)
        except PermissionError:
            time.sleep(wait)
    return action(*args)


def write_whole(path: str, data: bytes) -> None:
    with open(path, "wb") as handle:
        handle.write(data)
        handle.flush()
        os.fsync(handle.fileno())


def read_whole(path: str) -> bytes:
    with open(path, "rb") as handle:
        return handle.read()


def put(path: str, data: bytes) -> None:
    """Write a file under another name first, so that its own name never holds half of it."""
    write_whole(path + ".part", data)
    steady(os.replace, path + ".part", path)


def made_by(records: Sequence[Dict[str, Any]]) -> Dict[int, List[Dict[str, Any]]]:
    """For each piece that was read to its end: the records of the reads that made it.

    A piece can be read more than once, when a run was cut off or when a check
    removed it. Only the last time it was read to its end made the piece that is
    there, so only those records say how it was read.
    """
    made: Dict[int, List[Dict[str, Any]]] = {}
    at: Optional[int] = None
    since: List[Dict[str, Any]] = []
    for record in records:
        if "piece_start" in record:
            at, since = record["piece_start"], []
        elif "piece_read" in record:
            if at is not None and record["piece_read"] == at:
                made[at] = since
            at, since = None, []
        elif at is not None:
            since.append(record)
    return made


def _numbers(records: Sequence[Dict[str, Any]], key: str) -> List[int]:
    found = {record[key] for record in records if isinstance(record.get(key), int)}
    return sorted(found)


def _names(addresses: Sequence[int]) -> str:
    return ", ".join(hex(address) for address in addresses) or "none"


def _is_link(path: str) -> bool:
    """Is this a symbolic link or a junction? Something that is not there is neither."""
    try:
        found = os.lstat(path)
    except OSError:
        return False
    return stat.S_ISLNK(found.st_mode) or getattr(found, "st_reparse_tag", 0) == _JUNCTION


class Job:
    """A copy of one flash, kept in one folder.

    ``reader`` does the reading: an object with the three methods of
    ``esptool_read.Esptool``. ``flash_size`` is the number of bytes the flash is
    said to hold; the chip is asked before anything is read.
    """

    def __init__(
        self,
        out: Any,
        reader: Any,
        flash_size: int,
        pause: float = 2.0,
        say: Optional[Callable[[str], None]] = None,
    ) -> None:
        whole_number = isinstance(flash_size, int) and not isinstance(flash_size, bool)
        if not whole_number or flash_size <= 0 or flash_size % PIECE:
            raise CopyRefused(
                "flash_size", f"{flash_size!r} is not a whole number of pieces of {PIECE} bytes"
            )
        self.out = os.path.abspath(str(out))
        if not os.path.isdir(self.out):
            raise CopyRefused("out", f"{self.out!r} is not a folder")
        self.reader = reader
        self.flash_size = flash_size
        self.pause = pause
        self.say = say if say is not None else _say_nothing
        self.sleep: Callable[[float], Any] = time.sleep
        self.image = os.path.join(self.out, IMAGE)
        self.unchecked = os.path.join(self.out, UNCHECKED)
        self.kept_log = os.path.join(self.out, KEPT_LOG)
        self.report_file = os.path.join(self.out, REPORT)
        self.lock = os.path.join(self.out, LOCK)
        self.parts = os.path.join(self.out, PARTS)
        self.log = os.path.join(self.parts, LOG)
        #: A run gives up above this many reads that stopped.
        self.max_stops = 1500
        #: A read is tried this many times while the port does not answer.
        self.max_link = 6
        #: No read starts after this many seconds of one run.
        self.max_seconds = 40 * 60
        #: The time limit of one read, and of the check of one piece.
        self.read_seconds = 120
        #: The time limit of the check of the whole file.
        self.whole_check_seconds = 600
        self.stops = 0
        self.unreadable = 0
        #: What a person should know about this run and no message said yet.
        self.notes: List[str] = []
        self.keep_lock = False
        self._begun = time.monotonic()
        self._run = secrets.token_hex(4)
        self._reads = 0

    # -- names -----------------------------------------------------------------------

    def addresses(self) -> range:
        return range(0, self.flash_size, PIECE)

    def piece(self, address: int) -> str:
        return os.path.join(self.parts, "piece_%08x.bin" % address)

    def has(self, address: int) -> bool:
        path = self.piece(address)
        return os.path.isfile(path) and os.path.getsize(path) == PIECE

    # -- guards ----------------------------------------------------------------------

    @contextmanager
    def only_one(self) -> Iterator[None]:
        """Keep a second copy or finish out of this folder while one is at work."""
        try:
            os.mkdir(self.lock)
        except FileExistsError:
            raise GiveUp(
                "a copy or finish seems to be running, or one was cut off: %s is there. "
                "If none is running, delete that folder and start again" % self.lock
            ) from None
        try:
            yield
        finally:
            if not self.keep_lock:
                try:
                    steady(os.rmdir, self.lock)
                except OSError as error:
                    self.notes.append(
                        "the lock folder %s could not be removed, delete it by hand: %s"
                        % (self.lock, error)
                    )

    def refuse_links(self) -> None:
        """Refuse to work where one of this module's own names is a link to somewhere else."""
        own = [self.image, self.unchecked, self.kept_log, self.report_file]
        own += [path + ".part" for path in (self.kept_log, self.report_file)]
        own.append(self.parts)
        if os.path.isdir(self.parts) and not _is_link(self.parts):
            own += [os.path.join(self.parts, name) for name in sorted(os.listdir(self.parts))]
        for path in own:
            if _is_link(path):
                raise CopyRefused(
                    "out", f"{path!r} is a link, and this tool follows none in its own folder"
                )

    def refuse_earlier_results(self) -> None:
        for path in (self.kept_log, self.report_file):
            if os.path.lexists(path):
                raise GiveUp(
                    "a log or report of an earlier copy is in the way, move it first: " + path
                )

    def check_flash_size(self) -> None:
        """Ask the chip how large its flash is, and refuse another size than the one given."""
        answer = self.reader.flash_size()
        if answer.left_running:
            self.leftover("the question about the size of the flash")
        if answer.size is None:
            raise GiveUp(
                "the chip did not say how large its flash is, so nothing was read: " + answer.detail
            )
        if answer.size != self.flash_size:
            raise CopyRefused(
                "flash_size",
                "the chip says its flash holds %d bytes, not the %d that were given"
                % (answer.size, self.flash_size),
            )

    def leftover(self, what: str) -> None:
        """A run of esptool reached its time limit, and what it started could not be ended."""
        self.keep_lock = True
        raise GiveUp(
            "%s did not end, and what it started could not be ended: it may still hold "
            "the port. End it by hand, delete the folder %s, then run again" % (what, self.lock)
        )

    # -- the log ---------------------------------------------------------------------

    def note(self, **fields: Any) -> None:
        with open(self.log, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(fields) + "\n")

    def mend_log(self) -> None:
        """End a line that a run was cut off in, so that the next line stands on its own."""
        if not os.path.isfile(self.log) or os.path.getsize(self.log) == 0:
            return
        with open(self.log, "rb+") as handle:
            handle.seek(-1, os.SEEK_END)
            if handle.read(1) != b"\n":
                handle.seek(0, os.SEEK_END)
                handle.write(b"\n")

    def records(self) -> List[Dict[str, Any]]:
        """The lines of the log that can be read. ``unreadable`` counts the others."""
        path = self.log if os.path.isfile(self.log) else self.kept_log
        self.unreadable = 0
        found: List[Dict[str, Any]] = []
        if not os.path.isfile(path):
            return found
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            for line in handle:
                if not line.strip():
                    continue
                try:
                    record = json.loads(line)
                except ValueError:
                    self.unreadable += 1
                    continue
                if isinstance(record, dict):
                    found.append(record)
                else:
                    self.unreadable += 1
        return found

    # -- reading ---------------------------------------------------------------------

    def attempt(self, address: int, size: int) -> Optional[bytes]:
        """One read, tried again while the port does not answer. None when it stopped."""
        for turn in range(self.max_link):
            if time.monotonic() - self._begun > self.max_seconds:
                raise GiveUp("the time limit of this run is reached; run the copy again to go on")
            self._reads += 1
            scratch = os.path.join(self.parts, "attempt-%s-%d.tmp" % (self._run, self._reads))
            read = self.reader.read_flash(address, size, scratch, self.read_seconds)
            self.note(
                addr=address,
                size=size,
                result=read.result,
                seconds=round(read.seconds, 2),
                last=read.last[:120],
            )
            if read.left_running:
                self.leftover("the read at %s" % hex(address))
            if read.result == "ok":
                return read.data
            if read.result == "stopped":
                self.stops += 1
                if self.stops > self.max_stops:
                    raise GiveUp("more than %d reads stopped in this run" % self.max_stops)
                return None
            if read.result == "no-link":
                if turn + 1 < self.max_link:
                    self.sleep(self.pause)
                continue
            if read.result == "timed-out":
                raise GiveUp(
                    "the read at %s did not end within %d seconds and was ended"
                    % (hex(address), self.read_seconds)
                )
            raise GiveUp(
                "the read at %s ended in a way I do not know: %s" % (hex(address), read.detail)
            )
        raise GiveUp(
            "the port did not answer %d times in a row, at %s" % (self.max_link, hex(address))
        )

    def block_in_two(self, address: int) -> bytes:
        """Read one block that stops when it is read whole."""
        for first, second in CUTS:
            one = self.attempt(address, first)
            if one is None:
                continue
            two = self.attempt(address + first, second)
            if two is None:
                continue
            self.note(split=address, cut=[first, second])
            return one + two
        # A read that stopped for another reason can bring the halving to a block
        # that reads whole and stops at every cut.
        whole = self.attempt(address, BLOCK)
        if whole is not None:
            self.note(whole_after_cuts=address)
            return whole
        raise GiveUp("the block at %s stops however it is read" % hex(address))

    def read_range(self, address: int, size: int, holds_a_stop: bool = False) -> bytes:
        """Read a stretch of whole blocks, halving it where a read stops."""
        if not holds_a_stop:
            data = self.attempt(address, size)
            if data is not None:
                return data
        if size == BLOCK:
            return self.block_in_two(address)
        half = (size // BLOCK // 2) * BLOCK
        first = self.attempt(address, half)
        if first is not None:
            return first + self.read_range(address + half, size - half, holds_a_stop=True)
        return self.read_range(address, half, holds_a_stop=True) + self.read_range(
            address + half, size - half
        )

    def copy(self) -> int:
        """Read every piece that is not there yet. Returns how many were read."""
        with self.only_one():
            return self._copy()

    def _copy(self) -> int:
        self.refuse_links()
        if os.path.lexists(self.image):
            raise GiveUp("there is already a checked copy, so nothing is read: " + self.image)
        self.refuse_earlier_results()
        missing = [address for address in self.addresses() if not self.has(address)]
        if not missing:
            return 0
        self._begun = time.monotonic()
        self.check_flash_size()
        if not os.path.isdir(self.parts):
            os.mkdir(self.parts)
        self.mend_log()
        for count, address in enumerate(missing, 1):
            self.note(piece_start=address)
            data = self.read_range(address, PIECE)
            if len(data) != PIECE:
                raise GiveUp("the piece at %s came out with %d bytes" % (hex(address), len(data)))
            fresh = self.piece(address) + ".new"
            write_whole(fresh, data)
            # Written before the piece gets its name: a piece with a name has a record.
            self.note(piece_read=address)
            steady(os.replace, fresh, self.piece(address))
            if count % 4 == 0 or count == len(missing):
                self.say("%d of %d missing pieces read" % (count, len(missing)))
        return len(missing)

    # -- checking --------------------------------------------------------------------

    def finish(self) -> Dict[str, Any]:
        """Join the pieces, check the whole file against the chip, and name it.

        Returns the report. The file gets its final name only after esptool
        reported that the chip's digest of its whole flash matched the file's.
        """
        with self.only_one():
            report = self._finish()
        report["notes"] = list(self.notes)
        return report

    def _finish(self) -> Dict[str, Any]:
        self.refuse_links()
        in_parts = sorted(os.listdir(self.parts)) if os.path.isdir(self.parts) else []
        own = [name for name in in_parts if _OWN_FILE.fullmatch(name) or name == LOG]
        # An earlier finish that was cut off after the file got its name left its
        # pieces or its log behind. That file is checked again, not taken on trust.
        resumed = os.path.lexists(self.image) and bool(own)
        if os.path.lexists(self.image) and not resumed:
            raise GiveUp("there is already a checked copy: " + self.image)
        if not resumed:
            self.refuse_earlier_results()
            missing = [address for address in self.addresses() if not self.has(address)]
            if missing:
                raise GiveUp(
                    "%d pieces are missing, the first at %s; run the copy first"
                    % (len(missing), hex(missing[0]))
                )
        self.check_flash_size()
        target = self.image if resumed else self.unchecked
        if not resumed:
            self.join()
        size = os.path.getsize(target)
        if size != self.flash_size:
            raise GiveUp(
                "the file to check has the wrong size: %d bytes, not %d" % (size, self.flash_size)
            )
        check = self.reader.verify_flash(0, target, self.whole_check_seconds)
        if check.left_running:
            self.leftover("the check of the whole file")
        if check.result != "matched":
            self.not_matched(check, resumed)
        report = self.report(target, check.seconds, resumed)
        if not resumed:
            steady(os.replace, self.unchecked, self.image)
        put(self.report_file, (json.dumps(report, indent=2) + "\n").encode("utf-8"))
        if os.path.isfile(self.log):
            put(self.kept_log, read_whole(self.log))
        left = self.tidy()
        if left:
            report["left_in_parts_folder"] = left
        return report

    def join(self) -> None:
        with open(self.unchecked, "wb") as handle:
            for address in self.addresses():
                handle.write(read_whole(self.piece(address)))
            handle.flush()
            os.fsync(handle.fileno())

    def not_matched(self, check: Any, resumed: bool) -> None:
        """Say why no file gets the final name. Always gives up."""
        if check.result != "differs":
            raise GiveUp(
                "the whole check did not run to its end, nothing was removed; "
                "run finish again: " + check.detail
            )
        if resumed:
            raise GiveUp(
                "the file %s does NOT match the chip now, though it did before; "
                "nothing was removed: %s" % (self.image, check.detail)
            )
        differ, unsure = self.pieces_that_differ()
        for address in differ:
            steady(os.remove, self.piece(address))
        if not differ and not unsure:
            raise GiveUp(
                "the whole file does NOT match the chip, although every piece matches it "
                "when checked alone; nothing was removed. One way this could happen, not "
                "seen so far: the flash changes between two runs, for example firmware "
                "that writes to its own flash after each reset. Run finish again"
            )
        raise GiveUp(
            "the whole file does NOT match the chip. Pieces that differ, removed so that "
            "the copy reads them again: %s. Pieces whose own check did not run: %s"
            % (_names(differ), _names(unsure))
        )

    def pieces_that_differ(self) -> Tuple[List[int], List[int]]:
        """Check each piece against the chip: those that differ, and those not checked."""
        differ: List[int] = []
        unsure: List[int] = []
        for address in self.addresses():
            check = self.reader.verify_flash(address, self.piece(address), self.read_seconds)
            if check.left_running:
                self.leftover("the check of the piece at %s" % hex(address))
            if check.result == "differs":
                differ.append(address)
            elif check.result != "matched":
                unsure.append(address)
        return differ, unsure

    def report(self, target: str, check_seconds: float, resumed: bool) -> Dict[str, Any]:
        """What the checked file holds, and how it was read."""
        digest = hashlib.sha256()
        blank = b"\xff" * BLOCK
        predicted: List[int] = []
        not_blank = 0
        last_not_blank: Optional[int] = None
        with open(target, "rb") as handle:
            for address in range(0, self.flash_size, BLOCK):
                block = handle.read(BLOCK)
                digest.update(block)
                if fills_whole_packets(block):
                    predicted.append(address)
                if block != blank:
                    not_blank += 1
                    last_not_blank = address
        records = self.records()
        made = made_by(records)
        kept = [record for address in self.addresses() for record in made.get(address, [])]
        split = _numbers(kept, "split")
        whole = _numbers(kept, "whole_after_cuts")
        no_record = [address for address in self.addresses() if address not in made]
        reads = [record for record in records if isinstance(record.get("result"), str)]
        results = Counter(record["result"] for record in reads)
        seconds = [record.get("seconds") for record in reads]
        known = ("ok", "stopped", "no-link")
        return {
            "bytes": self.flash_size,
            "sha256": digest.hexdigest(),
            "whole_check_seconds": round(check_seconds, 1),
            "blocks": self.flash_size // BLOCK,
            "blocks_not_blank": not_blank,
            "last_block_not_blank": None if last_not_blank is None else hex(last_not_blank),
            "blocks_predicted_to_stop": [hex(address) for address in predicted],
            "blocks_read_in_two_parts": [hex(address) for address in split],
            "blocks_read_whole_after_cuts": [hex(address) for address in whole],
            "split_but_not_predicted": [hex(a) for a in sorted(set(split) - set(predicted))],
            "predicted_but_not_split": [hex(a) for a in sorted(set(predicted) - set(split))],
            # None: the log does not say how every piece was read.
            "prediction_matches": None if no_record else split == predicted,
            "pieces": len(self.addresses()),
            "pieces_without_a_read_record": [hex(address) for address in no_record],
            "reads": len(reads),
            "reads_ok": results["ok"],
            "reads_stopped": results["stopped"],
            "reads_no_link": results["no-link"],
            "reads_other": len(reads) - sum(results[result] for result in known),
            "seconds_in_reads": round(sum(s for s in seconds if isinstance(s, (int, float))), 1),
            "log_lines_unreadable": self.unreadable,
            "finished_after_an_interrupted_finish": resumed,
            "notes": list(self.notes),
        }

    def tidy(self) -> List[str]:
        """Remove this module's own files from the parts folder. Returns the names that stay."""
        if not os.path.isdir(self.parts):
            return []
        for name in sorted(os.listdir(self.parts)):
            if _OWN_FILE.fullmatch(name) or name == LOG:
                try:
                    steady(os.remove, os.path.join(self.parts, name))
                except OSError:
                    pass
        left = sorted(os.listdir(self.parts))
        if not left:
            try:
                steady(os.rmdir, self.parts)
            except OSError:
                pass
        return left


def _say_nothing(line: str) -> None:
    del line
