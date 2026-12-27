"""
Bus scan check: does the I2C bus hold the parts the project's manifest names?

A small test sketch, one for each board in ``test_sketches``, scans the I2C bus
that parts plug into and prints what answered. :func:`check_bus_scan` reads that
output and compares it with the addresses the parts catalogue gives.
``docs/BUS_SCAN.md`` records the choices made here.

This module is text in, data out. It opens no file, no serial port and no
network connection, and starts no program.

**What the device prints is untrusted.** It is read by a strict grammar, and no
text from it is ever repeated: a result holds numbers read from the scan, and
names that came from the manifest and the build preview. A line that is not in
the grammar is counted, never shown.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Any, Dict, List, Mapping, Optional, Tuple

from .first_test import Findings

# ---------------------------------------------------------------------------
# The grammar of the sketch's output. Every pattern is used with ``fullmatch``:
# ``re.match`` with a trailing ``$`` accepts a value that ends in a newline.
# Digits are spelled out because ``\d`` accepts digits that are not ASCII.
# ---------------------------------------------------------------------------

_BEGIN = re.compile(
    r"OBC-BUS-SCAN v1 begin board=([a-z0-9][a-z0-9._-]{0,63}) "
    r"sda=([A-Z0-9]{1,16}) scl=([A-Z0-9]{1,16}) scan=([1-9][0-9]{0,9})"
)
_FOUND = re.compile(r"found 0x([0-9A-F]{2})")
_ERROR = re.compile(r"error 0x([0-9A-F]{2}) code=([1-9][0-9]{0,2})")
_START_FAILED = "bus start-failed"
_END = re.compile(
    r"OBC-BUS-SCAN v1 end scan=([1-9][0-9]{0,9}) found=([0-9]{1,3}) errors=([0-9]{1,3})"
)

#: The addresses the sketch scans: the ones the I2C specification leaves to
#: devices.
FIRST_ADDRESS = 0x08
LAST_ADDRESS = 0x77

#: A capture longer than this is refused, not cut short. A scan with an error
#: at every address is under 3,000 characters.
MAX_CAPTURE = 1_000_000

# ``$defs`` of OpenBuildCore's ``schema/project.v1.schema.json`` (read at its
# main on 2026-12-21), restated so that a name printed from here has a known
# shape whatever file it came from.
_PROJECT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
_REF = re.compile(r"[A-Za-z][A-Za-z0-9_]{0,15}")
_PART_ID = re.compile(r"(?:boards|electronic|mechanical|material)/[a-z0-9][a-z0-9._-]{0,63}")


class BusScanRefused(ValueError):
    """The scan cannot be judged. ``field`` names the input, ``reason`` says why.

    This is not a failed check: it says what the check is missing.
    """

    def __init__(self, field: str, reason: str):
        super().__init__(f"{field}: {reason}")
        self.field = field
        self.reason = reason


@dataclass(frozen=True)
class Scan:
    """One whole scan, from its begin line to its end line."""

    board: str
    sda: str
    scl: str
    number: int
    start_failed: bool
    found: Tuple[int, ...]
    #: Each address the bus gave an error at, with the core's code.
    errors: Tuple[Tuple[int, int], ...]


@dataclass(frozen=True)
class PartResult:
    """One part the manifest puts on the scanned bus."""

    ref: str
    part_id: str
    optional: bool
    #: Every address the part's record says it can answer on.
    addresses: Tuple[int, ...]
    #: The one it answers on as shipped; ``None`` when the record states none.
    default: Optional[int]
    #: Where it answered; ``None`` when it did not.
    answered: Optional[int]


@dataclass(frozen=True)
class Swap:
    """The one alternate part a preview was made with (OpenBuildCore's ``--swap``)."""

    ref: str
    #: The part the manifest lists under ``ref``.
    listed: str
    #: The alternate that was fitted in its place.
    fitted: str

    def as_dict(self) -> Dict[str, str]:
        """The swap under the names OpenBuildCore's preview gives it."""
        return {"ref": self.ref, "from": self.listed, "to": self.fitted}


@dataclass(frozen=True)
class BusScanResult:
    """The outcome of a check. ``problems`` is empty exactly when it passed."""

    project_id: str
    parts: Tuple[PartResult, ...]
    #: Addresses that answered and belong to no part on this bus.
    extra: Tuple[int, ...]
    problems: Tuple[str, ...]
    notes: Tuple[str, ...]
    #: The kind and the text of each problem, and of a silent optional part. The module
    #: `first_test` has the steps for them. Not in `as_dict`, so not in a saved result.
    to_try: Tuple[Tuple[str, str], ...] = ()
    #: The swap the preview was made with. ``None`` when the parts are the listed ones.
    swap: Optional[Swap] = None

    @property
    def passed(self) -> bool:
        return not self.problems

    def as_dict(self) -> Dict[str, Any]:
        """The result as plain data, ready for JSON. It has ``swap`` only after a swap."""
        swapped = {} if self.swap is None else {"swap": self.swap.as_dict()}
        return {
            "project_id": self.project_id,
            "passed": self.passed,
            "parts": [
                {
                    "ref": part.ref,
                    "part_id": part.part_id,
                    "optional": part.optional,
                    "addresses": list(part.addresses),
                    "default": part.default,
                    "answered": part.answered,
                }
                for part in self.parts
            ],
            "extra": list(self.extra),
            "problems": list(self.problems),
            "notes": list(self.notes),
            **swapped,
        }


def _hex(address: int) -> str:
    return f"0x{address:02X}"


def _hexes(addresses: Any) -> str:
    return ", ".join(_hex(address) for address in addresses)


# ---------------------------------------------------------------------------
# Reading the capture
# ---------------------------------------------------------------------------


def _read_block(begin: Any, body: List[str], end: Any) -> Optional[Scan]:
    """The scan between a begin and an end line, or ``None`` if any of it is off."""
    found: List[int] = []
    errors: List[Tuple[int, int]] = []
    start_failed = False
    last = FIRST_ADDRESS - 1
    for line in body:
        if line == _START_FAILED:
            start_failed = True
            continue
        match = _FOUND.fullmatch(line) or _ERROR.fullmatch(line)
        if match is None:
            return None
        address = int(match.group(1), 16)
        # The sketch asks each address once, in order.
        if not last < address <= LAST_ADDRESS:
            return None
        last = address
        if match.re is _FOUND:
            found.append(address)
        else:
            errors.append((address, int(match.group(2))))
    if start_failed and len(body) != 1:
        return None
    # The end line repeats the scan's number and its counts, so a line lost
    # between the two shows.
    if (end.group(1), int(end.group(2)), int(end.group(3))) != (
        begin.group(4),
        len(found),
        len(errors),
    ):
        return None
    return Scan(
        board=begin.group(1),
        sda=begin.group(2),
        scl=begin.group(3),
        number=int(begin.group(4)),
        start_failed=start_failed,
        found=tuple(found),
        errors=tuple(errors),
    )


def read_scans(capture: str) -> Tuple[Tuple[Scan, ...], int]:
    """Every whole scan in a serial capture, and how many were damaged.

    A capture may start and stop in the middle of a scan: lines before the
    first begin line and a scan still running at the end are neither whole nor
    damaged. A scan is damaged when a line inside it is not in the grammar, when
    its counts do not match its lines, or when another begins before it ends.
    """
    if not isinstance(capture, str):
        raise BusScanRefused("capture", f"must be text, got {type(capture).__name__}")
    if len(capture) > MAX_CAPTURE:
        raise BusScanRefused("capture", f"is longer than {MAX_CAPTURE} characters")
    scans: List[Scan] = []
    damaged = 0
    begin = None
    body: List[str] = []
    # Serial monitors save line ends in more than one way, so any run of CR and
    # LF is one. Not splitlines(): it also splits on characters a device could
    # print inside a line, such as a form feed.
    for line in re.split("[\r\n]+", capture):
        started = _BEGIN.fullmatch(line)
        if started is not None:
            if begin is not None:
                damaged += 1
            begin, body = started, []
            continue
        if begin is None:
            continue
        end = _END.fullmatch(line)
        if end is None:
            body.append(line)
            continue
        scan = _read_block(begin, body, end)
        if scan is None:
            damaged += 1
        else:
            scans.append(scan)
        begin = None
    return tuple(scans), damaged


# ---------------------------------------------------------------------------
# Reading what the project expects
# ---------------------------------------------------------------------------


def _shaped(field: str, value: Any, pattern: Any, what: str) -> str:
    if not isinstance(value, str) or pattern.fullmatch(value) is None:
        raise BusScanRefused(field, f"holds a {what} that is not in the manifest schema's form")
    return value


def _mapping(field: str, value: Any, what: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise BusScanRefused(field, f"{what} is not an object")
    return value


def _listed(field: str, value: Any, what: str) -> List[Any]:
    if not isinstance(value, list):
        raise BusScanRefused(field, f"{what} is not a list")
    return value


def _bom_of(manifest: Mapping[str, Any]) -> Dict[str, Tuple[str, bool, Any]]:
    """Each bill of materials line's part id, whether it is optional and its quantity, by ref."""
    lines = {}
    for entry in _listed("manifest", manifest.get("bom"), "bom"):
        line = _mapping("manifest", entry, "a bom line")
        ref = _shaped("manifest", line.get("ref"), _REF, "ref")
        part_id = _shaped("manifest", line.get("part_id"), _PART_ID, "part id")
        optional = line.get("optional")
        if not isinstance(optional, bool):
            raise BusScanRefused("manifest", f"{ref} does not say whether it is optional")
        if ref in lines:
            raise BusScanRefused("manifest", f"names {ref} twice in its bill of materials")
        lines[ref] = (part_id, optional, line.get("qty"))
    return lines


def _scanned_nets(manifest: Mapping[str, Any], board_ref: str, pin: str) -> List[str]:
    """The nets the manifest wires one of the board's pins to."""
    end = f"{board_ref}.{pin}"
    nets = []
    for entry in _listed("manifest", manifest.get("wiring"), "wiring"):
        wire = _mapping("manifest", entry, "a wire")
        if end in (wire.get("from"), wire.get("to")) and wire.get("net") not in nets:
            nets.append(wire.get("net"))
    return nets


def _check_clock(module: Mapping[str, Any], ref: str, clock_nets: List[str]) -> None:
    """Refuse a part whose clock pin is not on the net the sketch clocks."""
    # The preview has null here when the part's record lists no clock pin.
    pins = _listed("preview", module.get("clock") or [], "a module's clock pins")
    for entry in pins:
        pin = _mapping("preview", entry, "a clock pin")
        if any(net in clock_nets for net in _listed("preview", pin.get("nets"), "a pin's nets")):
            return
    raise BusScanRefused("preview", f"does not show the clock of {ref} on the bus the sketch scans")


def _is_address(value: Any) -> bool:
    return type(value) is int and FIRST_ADDRESS <= value <= LAST_ADDRESS


def swap_argument(text: Any) -> Tuple[str, str]:
    """The ref and the alternate of a swap written as OpenBuildCore's ``--swap`` takes it."""
    ref, equals, alternate = text.partition("=") if isinstance(text, str) else ("", "", "")
    if not equals or _REF.fullmatch(ref) is None or _PART_ID.fullmatch(alternate) is None:
        raise BusScanRefused(
            "swap", "is not REF=ALTERNATE, such as U2=electronic/sparkfun-15440-bme280-qwiic"
        )
    return ref, alternate


def _swap_of(manifest: Mapping[str, Any], preview: Mapping[str, Any]) -> Optional[Swap]:
    """The swap a preview was made with, checked against the manifest. ``None`` without one."""
    if preview.get("swap") is None:
        return None
    block = _mapping("preview", preview["swap"], "swap")
    ref = _shaped("preview", block.get("ref"), _REF, "ref")
    if block.get("from") is None:
        # OpenBuildCore names no listed part in the block of a swap it refused.
        raise BusScanRefused("preview", "is of a swap that OpenBuildCore refused")
    listed = _shaped("preview", block.get("from"), _PART_ID, "part id")
    fitted = _shaped("preview", block.get("to"), _PART_ID, "part id")
    bom = _bom_of(manifest)
    if ref not in bom:
        raise BusScanRefused("preview", f"swaps {ref}, which is not in the manifest's bom")
    if bom[ref][0] != listed:
        raise BusScanRefused("preview", f"swaps another part as {ref} than the manifest lists")
    if listed.startswith("boards/") or fitted.startswith("boards/"):
        raise BusScanRefused(
            "preview",
            f"swaps the board {ref}. The scan's pins and the built program are the listed "
            "board's, so another board needs a firmware plan of its own",
        )
    return Swap(ref, listed, fitted)


def _expected_part(
    module: Any,
    bom: Mapping[str, Tuple[str, bool, Any]],
    clock_nets: List[str],
    swap: Optional[Swap] = None,
) -> PartResult:
    """One module of the preview's bus, not yet looked for."""
    entry = _mapping("preview", module, "a module of the bus")
    ref = _shaped("preview", entry.get("ref"), _REF, "ref")
    part_id = _shaped("preview", entry.get("part_id"), _PART_ID, "part id")
    if ref not in bom:
        raise BusScanRefused("preview", f"{ref} is not in the manifest's bill of materials")
    if swap is not None and swap.ref == ref:
        if swap.fitted != part_id:
            raise BusScanRefused("preview", f"has another part as {ref} than its swap names")
    elif bom[ref][0] != part_id:
        raise BusScanRefused("preview", f"has another part as {ref} than the manifest does")
    if type(bom[ref][2]) is not int or bom[ref][2] != 1:
        raise BusScanRefused(
            "manifest", f"does not say there is one {ref}, and a scan cannot count"
        )
    _check_clock(entry, ref, clock_nets)
    addresses = entry.get("addresses")
    if not isinstance(addresses, list) or not addresses:
        raise BusScanRefused("preview", f"the record of {ref} ({part_id}) states no I2C address")
    default = entry.get("default")
    if not all(_is_address(address) for address in addresses) or (
        default is not None and not (_is_address(default) and default in addresses)
    ):
        raise BusScanRefused(
            "preview",
            f"the addresses of {ref} ({part_id}) are not all whole numbers from "
            f"{_hex(FIRST_ADDRESS)} to {_hex(LAST_ADDRESS)} with the default among them",
        )
    return PartResult(
        ref=ref,
        part_id=part_id,
        optional=bom[ref][1],
        addresses=tuple(addresses),
        default=default,
        answered=None,
    )


def _expected_parts(
    manifest: Mapping[str, Any], preview: Mapping[str, Any], scan: Scan, swap: Optional[Swap]
) -> List[PartResult]:
    """The parts the project puts on the bus this scan was made on."""
    bom = _bom_of(manifest)
    boards = [ref for ref, (part_id, _, _) in bom.items() if part_id == f"boards/{scan.board}"]
    if len(boards) != 1:
        raise BusScanRefused(
            "capture",
            "the scan is from the test sketch of a board the manifest "
            + ("does not name" if not boards else "names more than once"),
        )
    nets = _scanned_nets(manifest, boards[0], scan.sda)
    clock_nets = _scanned_nets(manifest, boards[0], scan.scl)
    if not nets or not clock_nets:
        raise BusScanRefused("manifest", "does not wire both pins of the bus the sketch scans")
    i2c = _mapping("preview", preview.get("i2c"), "i2c")
    if i2c.get("status") != "recorded":
        raise BusScanRefused("preview", "records no I2C buses for this project")
    buses = [
        bus
        for bus in _listed("preview", i2c.get("buses"), "i2c.buses")
        if _mapping("preview", bus, "a bus").get("net") in nets
    ]
    if len(buses) != 1:
        raise BusScanRefused(
            "preview",
            f"has {len(buses)} buses on the pins the sketch scans, and the check reads one",
        )
    for unread in _listed("preview", buses[0].get("unread"), "a bus's unread list"):
        ref = _shaped("preview", unread, _REF, "ref")
        if ref != boards[0]:
            raise BusScanRefused(
                "preview", f"could not read the pins of {ref}, which is wired to this bus"
            )
    parts = [
        _expected_part(module, bom, clock_nets, swap)
        for module in _listed("preview", buses[0].get("modules"), "a bus's modules")
    ]
    for index, first in enumerate(parts):
        for second in parts[index + 1 :]:
            shared = sorted(set(first.addresses) & set(second.addresses))
            if shared:
                raise BusScanRefused(
                    "preview",
                    f"{first.ref} and {second.ref} can both answer on {_hexes(shared)}, "
                    "and a scan cannot tell which of them did",
                )
    if all(part.optional for part in parts):
        raise BusScanRefused(
            "manifest", "every part on this bus is optional, so nothing must answer"
        )
    return parts


# ---------------------------------------------------------------------------
# The check
# ---------------------------------------------------------------------------


def _look_for(part: PartResult, found: Tuple[int, ...]) -> PartResult:
    """The part with the address it answered on, its default first."""
    wanted = ([] if part.default is None else [part.default]) + list(part.addresses)
    answered = next((address for address in wanted if address in found), None)
    return PartResult(
        ref=part.ref,
        part_id=part.part_id,
        optional=part.optional,
        addresses=part.addresses,
        default=part.default,
        answered=answered,
    )


def _outcome_of(scan: Scan) -> Tuple[Any, ...]:
    return (scan.board, scan.sda, scan.scl, scan.start_failed, scan.found, scan.errors)


def check_bus_scan(
    capture: str, manifest: Mapping[str, Any], preview: Mapping[str, Any]
) -> BusScanResult:
    """Compare the last whole scan in a capture with what the project expects.

    ``manifest`` is an OpenBuildCore project manifest (schema version 1): it says
    which board pins the bus is on and which parts are optional. ``preview`` is
    what OpenBuildCore's ``plan_build.py --json`` prints for the same project:
    its ``i2c`` block holds each part's addresses, from OpenPartsCore's records.

    Three things pass with a note, by Benji's choice of 2026-12-21: an extra
    address, a part on another of its own addresses, and an optional part that
    did not answer.

    A preview made with ``--swap`` says so in its ``swap`` block. The part under
    that ref is then the alternate, with the alternate's addresses, and the
    result names the swap. A swapped board is refused (Benji's choice of
    2026-12-26).

    Raises :class:`BusScanRefused` when the inputs do not allow a judgement.
    """
    manifest = _mapping("manifest", manifest, "the manifest")
    preview = _mapping("preview", preview, "the preview")
    project_id = _shaped("manifest", manifest.get("id"), _PROJECT_ID, "project id")
    if preview.get("project") != project_id:
        raise BusScanRefused("preview", f"is not a preview of {project_id}")
    swap = _swap_of(manifest, preview)
    result = _judged(capture, manifest, preview, project_id, swap)
    if swap is None:
        return result
    note = f"Judged with {swap.fitted} as {swap.ref}, in place of the listed {swap.listed}."
    return replace(result, swap=swap, notes=(note, *result.notes))


def _judged(
    capture: str,
    manifest: Mapping[str, Any],
    preview: Mapping[str, Any],
    project_id: str,
    swap: Optional[Swap],
) -> BusScanResult:
    """The result of :func:`check_bus_scan`, before it names the swap."""
    scans, damaged = read_scans(capture)
    findings = Findings()
    if damaged:
        findings.note(f"{damaged} damaged scan(s) in the capture were not used.")
    if not scans:
        findings.problem(
            "no-scan",
            "There is no whole scan in the capture. Either the test sketch is not running, or "
            "the capture was too short, or the serial monitor added something to each line, "
            "such as the time.",
        )
        return BusScanResult(project_id, (), (), *findings.outcome())

    scan = scans[-1]
    expected = _expected_parts(manifest, preview, scan, swap)
    if any(_outcome_of(other) != _outcome_of(scan) for other in scans[:-1]):
        findings.note(
            "Earlier scans in the capture gave a different answer; the last one was used. "
            "If nothing was plugged in or out meanwhile, a contact may be loose."
        )
    if scan.start_failed:
        findings.problem(
            "bus-not-started", "The board could not start its I2C bus, so nothing was scanned."
        )
        return BusScanResult(project_id, tuple(expected), (), *findings.outcome())
    if scan.errors:
        findings.problem(
            "bus-errors",
            f"The bus gave an error at {len(scan.errors)} address(es), the first "
            f"{_hex(scan.errors[0][0])} with code {scan.errors[0][1]}. A healthy bus gives none: "
            "check that the lead is fully in at both ends.",
        )

    parts = tuple(_look_for(part, scan.found) for part in expected)
    for part in parts:
        name = f"{part.ref} ({part.part_id})"
        if part.answered is None and part.optional:
            findings.note(
                f"{name} did not answer on {_hexes(part.addresses)}. It is optional: that is "
                "right if it is not fitted, and a fault if it is.",
                "optional-part-silent",
            )
        elif part.answered is None:
            findings.problem("part-silent", f"{name} did not answer on {_hexes(part.addresses)}.")
        elif part.default is not None and part.answered != part.default:
            findings.note(
                f"{name} answered on {_hex(part.answered)}, not {_hex(part.default)}, its address "
                f"as shipped. The project's firmware must use {_hex(part.answered)}."
            )
    # Every address a part can answer on is that part's, so a second one of
    # them is extra too: one module answers on one address.
    answered = {part.answered for part in parts}
    extra = tuple(address for address in scan.found if address not in answered)
    if extra:
        findings.note(f"Something the project does not name also answered, on {_hexes(extra)}.")
    return BusScanResult(project_id, parts, extra, *findings.outcome())
