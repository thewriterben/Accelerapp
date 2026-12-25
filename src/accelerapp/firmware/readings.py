"""
Checks the readings that the env-monitor-modules sketch prints.

The sketch in ``project_sketches/env_monitor_modules`` prints one line about every
ten seconds: a reading of its sensor, or why there is none. ``check_readings()``
takes the text a serial monitor captured, and judges the last run in it: the lines
of the last start that printed any. It fails when a try gave no reading, when a
reading is at an end of what the sensor can report or outside a range the caller
expects, when the caller names a build and another one printed the run, and when the
text has no whole line of the sketch.

**What the device prints is untrusted.** It is read by a strict grammar, and no
text from it is ever repeated: a result holds numbers and the build's SHA-256, which
is 64 hexadecimal digits. A line that is neither blank nor in the grammar is counted,
never shown.

**A reading at an end of the sensor's range is not a measurement.** Bosch's driver
cuts every result that lies beyond the range to the end of the range, so a sensor
that reads nonsense can show as exactly 85 C, 100 % or 300 hPa.

This module is text in, data out. It opens no file, no serial port and no network
connection, and starts no program.
"""

from __future__ import annotations

import re
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple

from .first_test import Findings

#: The project and the board named in every line of the sketch.
PROJECT_ID = "env-monitor-modules"
BOARD_ID = "adafruit-qtpy-esp32s3"

#: What the sensor can report: unit, lowest and highest. These are the limits in
#: Bosch's driver 3.5.1, whose pressures are in Pa.
SENSOR_RANGE: Mapping[str, Tuple[str, float, float]] = {
    "temperature": ("C", -40.0, 85.0),
    "humidity": ("%", 0.0, 100.0),
    "pressure": ("hPa", 300.0, 1100.0),
}

#: A longer capture is refused, not cut short. A line is about 240 characters, so a
#: day at one line every ten seconds is about two million.
MAX_CAPTURE = 4_000_000

# Every pattern is used with ``fullmatch``: ``re.match`` with a trailing ``$``
# accepts a value that ends in a newline. Digits are spelled out because ``\d``
# accepts digits that are not ASCII.
_SHA256 = re.compile(r"[0-9a-f]{64}")
_VALUE = r"(-?[0-9]{1,9}\.[0-9]{2})"
_LINE = re.compile(
    rf"OBC-READING v1 project={PROJECT_ID} board={BOARD_ID} "
    r"elf=([0-9a-f]{64}) boot=([0-9a-f]{8}) n=([1-9][0-9]{0,9}) up_s=(0|[1-9][0-9]{0,14}) "
    rf"(?:sensor=0x7[67] temperature_c={_VALUE} humidity_pct={_VALUE} pressure_hpa={_VALUE}"
    r"|failed (?:bus=off|at_0x77=(-?[0-9]{1,3}) at_0x76=(-?[0-9]{1,3})))"
)

# What a try's code means. -100 is the sketch's own, the others are the driver's.
_CODES = {
    "-2": "no answer, or the exchange broke off",
    "-4": "something answered that does not say it is a BME280",
    "-6": "the sensor did not finish its reset",
    "-100": "the sensor made no new measurement",
}


class ReadingsRefused(ValueError):
    """The readings cannot be judged. ``field`` names the input, ``reason`` says why.

    This is not a failed check: it says what the check is missing.
    """

    def __init__(self, field: str, reason: str):
        super().__init__(f"{field}: {reason}")
        self.field = field
        self.reason = reason


@dataclass(frozen=True)
class Quantity:
    """The readings of one quantity.

    ``lowest`` and ``highest`` are ``None`` when no try gave a reading, and
    ``expected`` is ``None`` when no range was given.
    """

    name: str
    unit: str
    lowest: Optional[float]
    highest: Optional[float]
    expected: Optional[Tuple[float, float]]


@dataclass(frozen=True)
class ReadingsResult:
    """The outcome of a check. ``problems`` is empty exactly when it passed.

    Everything but ``notes`` is about the last run in the capture. A run is the lines
    of one start of the board, so a start that printed nothing there does not show.
    ``elf_sha256`` names the build that printed the run, and is ``None`` when the
    capture holds no whole line of the sketch. ``missing`` counts tries between the
    run's first line in the capture and its last that have no line there. ``seconds``
    is from that first line to that last one.
    """

    project_id: str
    board_id: str
    elf_sha256: Optional[str]
    readings: int
    failed: int
    missing: int
    seconds: int
    quantities: Tuple[Quantity, ...]
    problems: Tuple[str, ...]
    notes: Tuple[str, ...]
    #: The kind and the text of each problem, and of a silent optional part. The module
    #: `first_test` has the steps for them. Not in `as_dict`, so not in a saved result.
    to_try: Tuple[Tuple[str, str], ...] = ()

    @property
    def passed(self) -> bool:
        return not self.problems

    def as_dict(self) -> Dict[str, Any]:
        """The result as plain data, with ``passed`` included."""
        plain = asdict(self)
        del plain["to_try"]
        return {"passed": self.passed, **plain}


@dataclass(frozen=True)
class _Try:
    """One line of the sketch. ``values`` is ``None`` when it gave no reading."""

    run: Tuple[str, str]
    number: int
    up_seconds: int
    values: Optional[Tuple[float, float, float]]
    codes: Tuple[Optional[str], Optional[str]]


def check_readings(
    capture: str,
    expected: Optional[Mapping[str, Tuple[float, float]]] = None,
    elf_sha256: Optional[str] = None,
) -> ReadingsResult:
    """Check the readings in a capture of what the sketch printed.

    Args:
        capture: The text a serial monitor captured. Several captures may be joined,
            the oldest first.
        expected: The lowest and the highest value the caller expects, both
            included, by the names in ``SENSOR_RANGE``. Any of them may be left out.
        elf_sha256: The SHA-256 of the ELF file of the build that should have
            printed the capture, as 64 lower-case hexadecimal digits.

    Raises:
        ReadingsRefused: When an input is not usable, or when the lines of one run
            are not in order.
    """
    ranges = _expected_ranges({} if expected is None else expected)
    if elf_sha256 is not None and not (
        isinstance(elf_sha256, str) and _SHA256.fullmatch(elf_sha256)
    ):
        raise ReadingsRefused("elf_sha256", "must be 64 lower-case hexadecimal digits")
    runs, unread = _read_runs(capture)

    findings = Findings()
    if unread:
        findings.note(
            f"{unread} line(s) in the capture are not whole lines of the sketch and were not used."
        )
    if not runs:
        findings.problem(
            "no-line",
            "There is no whole line of the sketch in the capture. Either the sketch is not "
            "running, or the capture was too short, or the serial monitor added something to "
            "each line, such as the time.",
        )
        return ReadingsResult(PROJECT_ID, BOARD_ID, None, 0, 0, 0, 0, (), *findings.outcome())

    run = runs[-1]
    first, last = run[0], run[-1]
    if len(runs) > 1:
        findings.note(
            f"The capture holds {len(runs) - 1} earlier run(s). Only the last run was checked."
        )
    missing = last.number - first.number + 1 - len(run)
    if missing:
        findings.note(
            f"The capture has no line of {missing} of the tries between the run's first and last, "
            "so nothing is known about them."
        )
    if elf_sha256 is None:
        findings.note(
            "No build was given, so the check does not say whether this is the right one."
        )
    elif last.run[0] != elf_sha256:
        findings.problem(
            "another-build", "Another build printed these lines: its ELF file has another SHA-256."
        )

    failed = [one for one in run if one.values is None]
    if failed:
        findings.problem(
            _kind(failed[-1]),
            f"{len(failed)} of {len(run)} tries gave no reading. The last one: "
            f"{_why(failed[-1])}.",
        )
    readings = [one.values for one in run if one.values is not None]
    quantities = []
    for index, (name, (unit, least, most)) in enumerate(SENSOR_RANGE.items()):
        values = [reading[index] for reading in readings]
        given = ranges.get(name)
        quantities.append(
            Quantity(name, unit, min(values, default=None), max(values, default=None), given)
        )
        ends = sum(not least < value < most for value in values)
        if ends:
            findings.problem(
                "at-an-end",
                f"{ends} of {len(values)} {name} readings are not inside what the sensor can "
                f"report, {_span(least, most, unit)}. The driver cuts a result beyond an end to "
                "that end, so a reading there is not a measurement.",
            )
        if given is not None:
            outside = sum(not given[0] <= value <= given[1] for value in values)
            if outside:
                findings.problem(
                    "outside-range",
                    f"{outside} of {len(values)} {name} readings are outside the range given, "
                    f"{_span(*given, unit)}.",
                )
    unchecked = [name for name in SENSOR_RANGE if name not in ranges]
    if unchecked:
        findings.note(
            f"No range was given for {', '.join(unchecked)}: only what the sensor can report "
            "was checked."
        )
    return ReadingsResult(
        PROJECT_ID,
        BOARD_ID,
        last.run[0],
        len(readings),
        len(failed),
        missing,
        last.up_seconds - first.up_seconds,
        tuple(quantities),
        *findings.outcome(),
    )


def _expected_ranges(expected: Any) -> Dict[str, Tuple[float, float]]:
    if not isinstance(expected, Mapping):
        raise ReadingsRefused("expected", "must map the name of a quantity to its range")
    ranges = {}
    for name, given in expected.items():
        if not isinstance(name, str) or name not in SENSOR_RANGE:
            raise ReadingsRefused("expected", f"has a name that is not {', '.join(SENSOR_RANGE)}")
        unit, least, most = SENSOR_RANGE[name]
        numbers = tuple(given) if isinstance(given, (list, tuple)) else ()
        if len(numbers) != 2 or any(type(value) not in (int, float) for value in numbers):
            raise ReadingsRefused(name, "the range must be two numbers")
        low, high = numbers
        # Also refuses a value that is not a number, because every comparison with it is false.
        if not least <= low < high <= most:
            raise ReadingsRefused(
                name,
                "the range must have the lower number first and stay within what the sensor "
                f"can report, {_span(least, most, unit)}",
            )
        ranges[name] = (float(low), float(high))
    return ranges


def _read_runs(capture: Any) -> Tuple[List[List[_Try]], int]:
    """The sketch's lines, one list for each start of the board, and how many others."""
    if not isinstance(capture, str):
        raise ReadingsRefused("capture", f"must be text, got {type(capture).__name__}")
    if len(capture) > MAX_CAPTURE:
        raise ReadingsRefused("capture", f"is longer than {MAX_CAPTURE} characters")
    runs: List[List[_Try]] = []
    seen: Set[Tuple[str, str]] = set()
    unread = 0
    # Not splitlines(), which also splits on a form feed and on other characters.
    for line in re.split("[\r\n]+", capture):
        match = _LINE.fullmatch(line)
        if match is None:
            unread += bool(line.strip())
            continue
        elf, boot, number, up_seconds, *values, at77, at76 = match.groups()
        read = None if values[0] is None else (float(values[0]), float(values[1]), float(values[2]))
        one = _Try((elf, boot), int(number), int(up_seconds), read, (at77, at76))
        if not runs or runs[-1][-1].run != one.run:
            in_order = one.run not in seen
            seen.add(one.run)
            runs.append([])
        else:
            before = runs[-1][-1]
            in_order = before.number < one.number and before.up_seconds <= one.up_seconds
        if not in_order:
            raise ReadingsRefused(
                "capture",
                "the lines of one run are not in order. Join captures with the oldest first, and "
                "each only once",
            )
        runs[-1].append(one)
    return runs, unread


def _why(failed: _Try) -> str:
    at77, at76 = failed.codes
    if at77 is None or at76 is None:
        return "the board could not start the I2C bus"
    reasons = (
        f"on {address}, {_CODES.get(code, f'code {int(code)}')}"
        for address, code in (("0x77", at77), ("0x76", at76))
    )
    return "; ".join(reasons)


def _kind(failed: _Try) -> str:
    """Which steps are for a failed try. The answer that says the most decides."""
    if None in failed.codes:
        return "bus-not-started"
    if "-4" in failed.codes:
        return "look-alike"
    if "-6" in failed.codes or "-100" in failed.codes:
        return "sensor-not-ready"
    return "part-silent"


def _span(low: float, high: float, unit: str) -> str:
    return f"{low:.10g} to {high:.10g} {unit}"
