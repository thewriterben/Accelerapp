"""
Checks the readings that the env-monitor-modules sketch prints.

About every ten seconds the sketch in ``project_sketches/env_monitor_modules`` tries
to read its sensor. For each try it prints two lines: the reading, or why there is
none, and the board's count since its start. ``check_readings()`` takes the text a
serial monitor captured, and judges the last run in it: the lines of the last start
that printed any. It fails when a try gave no reading, when a reading is at an end of
what the sensor can report or outside a range the caller expects, when the caller
names a build and another one printed the run, and when the run has no whole line of a
try.

**Many hours are judged by the board's count.** The board counts its tries whether or
not anything listens, so nobody has to capture a whole day. When the caller asks for a
number of hours, the last whole count in the run has to cover them, and one try
without a reading since the start is enough to fail. That count says nothing about
the tries after it, so each of those needs a line of its own.

**What the device prints is untrusted.** It is read by a strict grammar, and no
text from it is ever repeated: a result holds numbers and the build's SHA-256, which
is 64 hexadecimal digits. A line that is neither blank nor in the grammar is counted,
never shown. A count is used only when its check value is right and its numbers can all
be true, because that one line stands for every try since the start.

**A reading at an end of the sensor's range is not a measurement.** Bosch's driver
cuts every result that lies beyond the range to the end of the range, so a sensor
that reads nonsense can show as exactly 85 C, 100 % or 300 hPa.

This module is text in, data out. It opens no file, no serial port and no network
connection, and starts no program.
"""

from __future__ import annotations

import re
import zlib
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Mapping, Optional, Set, Tuple, Union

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

#: A longer capture is refused, not cut short. The two lines of a try are about 550
#: characters, so a day at one try every ten seconds is about five million.
MAX_CAPTURE = 10_000_000

#: The most hours that can be asked for, about six weeks.
MAX_HOURS = 1000

#: The longest time between two tries that passes when hours are asked for, in seconds.
#: The sketch waits ten, so this is about six tries. It is a choice, not a measurement.
MAX_PAUSE = 60

# Every pattern is used with ``fullmatch``: ``re.match`` with a trailing ``$``
# accepts a value that ends in a newline. Digits are spelled out because ``\d``
# accepts digits that are not ASCII.
_SHA256 = re.compile(r"[0-9a-f]{64}")
_VALUE = r"(-?[0-9]{1,9}\.[0-9]{2})"
_FROM_TO = rf"{_VALUE}\.\.{_VALUE}"
_NUMBER = r"([1-9][0-9]{0,9})"
_SECONDS = r"(0|[1-9][0-9]{0,14})"
_WHY = r"(?:bus=off|at_0x77=(-?[0-9]{1,3}) at_0x76=(-?[0-9]{1,3}))"
# Both lines name the build, the start, the try and the time since the start.
_HEAD = (
    rf"v1 project={PROJECT_ID} board={BOARD_ID} "
    rf"elf=([0-9a-f]{{64}}) boot=([0-9a-f]{{8}}) n={_NUMBER} up_s={_SECONDS}"
)
_TRY_LINE = re.compile(
    rf"OBC-READING {_HEAD} (?:sensor=0x7[67] temperature_c={_VALUE} humidity_pct={_VALUE} "
    rf"pressure_hpa={_VALUE}|failed {_WHY})"
)
# Without its check value, which is the CRC-32 of all that stands before " crc=".
_COUNT_LINE = re.compile(
    rf"OBC-SINCE-START {_HEAD} "
    rf"failed=(?:0|{_NUMBER} last_n={_NUMBER} last_up_s={_SECONDS} {_WHY}) "
    rf"longest_pause_s={_SECONDS} "
    rf"(?:no_reading|temperature_c={_FROM_TO} humidity_pct={_FROM_TO} pressure_hpa={_FROM_TO})"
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
class SinceStart:
    """What the board had counted since its start, at its last whole count in the run.

    Most of these tries have no line in the capture. ``seconds`` is how long the board
    had run. ``longest_pause`` is the longest time between two tries, or between the start
    and the first try, in seconds.
    """

    tries: int
    failed: int
    seconds: int
    longest_pause: int
    quantities: Tuple[Quantity, ...]


@dataclass(frozen=True)
class ReadingsResult:
    """The outcome of a check. ``problems`` is empty exactly when it passed.

    Everything but ``notes`` is about the last run in the capture. A run is the lines
    of one start of the board, so a start that printed nothing there does not show.
    ``elf_sha256`` names the build that printed the run, and is ``None`` when the
    capture holds no whole line of the sketch.

    ``readings``, ``failed`` and ``quantities`` are about the tries that have a line in
    the capture. ``missing`` counts the tries between the first and the last of them that
    have none, and ``seconds`` is from that first one to that last one.

    ``hours`` is what the caller asked for, and ``since_start`` what the board had
    counted. ``since_start`` is ``None`` when no hours were asked for, and when the run
    has no count.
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
    hours: Optional[int] = None
    since_start: Optional[SinceStart] = None

    @property
    def passed(self) -> bool:
        return not self.problems

    def as_dict(self) -> Dict[str, Any]:
        """The result as plain data, with ``passed`` included.

        ``hours`` and ``since_start`` are in it only when hours were asked for.
        """
        plain = asdict(self)
        del plain["to_try"]
        if self.hours is None:
            del plain["hours"], plain["since_start"]
        return {"passed": self.passed, **plain}


@dataclass(frozen=True)
class _Try:
    """One try. ``values`` is ``None`` when it gave no reading."""

    run: Tuple[str, str]
    number: int
    up_seconds: int
    values: Optional[Tuple[float, float, float]]
    codes: Tuple[Optional[str], Optional[str]]


@dataclass(frozen=True)
class _Count:
    """The board's count after the try ``number``.

    ``spans`` has the lowest and the highest reading of each quantity. It is empty when no
    try gave a reading.
    """

    run: Tuple[str, str]
    number: int
    up_seconds: int
    failed: int
    last_failed: Optional[_Try]
    longest_pause: int
    spans: Tuple[Tuple[float, float], ...]


@dataclass
class _Run:
    """The lines of one start of the board. ``count`` is the last of its counts."""

    elf_sha256: str
    tries: List[_Try]
    count: Optional[_Count] = None


def check_readings(
    capture: str,
    expected: Optional[Mapping[str, Tuple[float, float]]] = None,
    elf_sha256: Optional[str] = None,
    hours: Optional[int] = None,
) -> ReadingsResult:
    """Check the readings in a capture of what the sketch printed.

    Args:
        capture: The text a serial monitor captured. Several captures may be joined,
            the oldest first.
        expected: The lowest and the highest value the caller expects, both
            included, by the names in ``SENSOR_RANGE``. Any of them may be left out.
        elf_sha256: The SHA-256 of the ELF file of the build that should have
            printed the capture, as 64 lower-case hexadecimal digits.
        hours: How long the board has to have run since its start, by its own count, with
            every try giving a reading: from 1 to ``MAX_HOURS``. Without it, only the
            tries that have a line in the capture are judged.

    Raises:
        ReadingsRefused: When an input is not usable, or when the lines of one run
            are not in order.
    """
    ranges = _expected_ranges({} if expected is None else expected)
    if elf_sha256 is not None and not (
        isinstance(elf_sha256, str) and _SHA256.fullmatch(elf_sha256)
    ):
        raise ReadingsRefused("elf_sha256", "must be 64 lower-case hexadecimal digits")
    if hours is not None and not (type(hours) is int and 1 <= hours <= MAX_HOURS):
        raise ReadingsRefused("hours", f"must be a whole number from 1 to {MAX_HOURS}")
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
        return ReadingsResult(
            PROJECT_ID, BOARD_ID, None, 0, 0, 0, 0, (), *findings.outcome(), hours=hours
        )

    run = runs[-1]
    if len(runs) > 1:
        findings.note(
            f"The capture holds {len(runs) - 1} earlier run(s). Only the last run was checked."
        )
    if not run.tries:
        findings.problem(
            "no-line",
            "The last run in the capture has the board's count, but no whole line of a try. The "
            "capture was too short, or those lines were damaged.",
        )
        return ReadingsResult(
            PROJECT_ID, BOARD_ID, run.elf_sha256, 0, 0, 0, 0, (), *findings.outcome(), hours=hours
        )
    first, last = run.tries[0], run.tries[-1]
    missing = last.number - first.number + 1 - len(run.tries)
    if missing:
        findings.note(
            f"The capture has no line of {missing} of the tries between the run's first and last, "
            "so what each of them gave is not known."
        )
    if elf_sha256 is None:
        findings.note(
            "No build was given, so the check does not say whether this is the right one."
        )
    elif run.elf_sha256 != elf_sha256:
        findings.problem(
            "another-build", "Another build printed these lines: its ELF file has another SHA-256."
        )

    failed = [one for one in run.tries if one.values is None]
    if failed:
        findings.problem(
            _kind(failed[-1]),
            f"{len(failed)} of {len(run.tries)} tries gave no reading. The last one: "
            f"{_why(failed[-1])}.",
        )
    readings = [one.values for one in run.tries if one.values is not None]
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
    since_start: Optional[SinceStart] = None
    if hours is None:
        if run.count is not None and run.count.failed > len(failed):
            findings.note(
                f"By the board's count, {run.count.failed} of {run.count.number} tries since its "
                "start gave no reading. Only the tries in the capture were checked."
            )
    elif run.count is None:
        findings.problem(
            "no-count",
            "The last run in the capture has no whole line of the board's count since its start, "
            "so nothing is known about the tries before the capture.",
        )
    else:
        since_start = _judge_count(run.count, hours, ranges, findings)
        _judge_tries_after(run.count, run.tries, findings)
    unchecked = [name for name in SENSOR_RANGE if name not in ranges]
    if unchecked:
        findings.note(
            f"No range was given for {', '.join(unchecked)}: only what the sensor can report "
            "was checked."
        )
    return ReadingsResult(
        PROJECT_ID,
        BOARD_ID,
        run.elf_sha256,
        len(readings),
        len(failed),
        missing,
        last.up_seconds - first.up_seconds,
        tuple(quantities),
        *findings.outcome(),
        hours=hours,
        since_start=since_start,
    )


def _judge_count(
    count: _Count, hours: int, ranges: Mapping[str, Tuple[float, float]], findings: Findings
) -> SinceStart:
    """Judge what the board counted since its start, for the hours that were asked for."""
    if count.up_seconds < hours * 3600:
        findings.problem(
            "too-short",
            f"At its last count the board had run for {_time(count.up_seconds)} since its start, "
            f"and {hours} hour(s) were asked for. Each start begins the count again.",
        )
    if count.last_failed is not None:
        ago = _time(count.up_seconds - count.last_failed.up_seconds)
        findings.problem(
            _kind(count.last_failed),
            f"{count.failed} of {count.number} tries since the start gave no reading. The last one "
            f"was {ago} before the last count: {_why(count.last_failed)}. One is enough to fail, "
            "and only a new start begins the count again.",
        )
    if count.longest_pause > MAX_PAUSE:
        findings.problem(
            "stood-still",
            f"Since the start, up to {_time(count.longest_pause)} went by between two tries. The "
            f"sketch waits ten seconds, and more than {MAX_PAUSE} fails.",
        )
    quantities = []
    for index, (name, (unit, least, most)) in enumerate(SENSOR_RANGE.items()):
        given = ranges.get(name)
        if not count.spans:
            quantities.append(Quantity(name, unit, None, None, given))
            continue
        lowest, highest = count.spans[index]
        quantities.append(Quantity(name, unit, lowest, highest, given))
        went = f"Since the start, the {name} readings went from {_span(lowest, highest, unit)}"
        if not least < lowest <= highest < most:
            findings.problem(
                "at-an-end",
                f"{went}, which is not all inside what the sensor can report, "
                f"{_span(least, most, unit)}. The driver cuts a result beyond an end to that end, "
                "so a reading there is not a measurement.",
            )
        if given is not None and not given[0] <= lowest <= highest <= given[1]:
            findings.problem(
                "outside-range",
                f"{went}, which is not all inside the range given, {_span(*given, unit)}.",
            )
    if count.number - count.failed > 1 and all(low == high for low, high in count.spans):
        findings.note(
            "Every try since the start gave the same three readings. Air is not that steady, so "
            "see whether the sensor still follows it."
        )
    return SinceStart(
        count.number, count.failed, count.up_seconds, count.longest_pause, tuple(quantities)
    )


def _judge_tries_after(count: _Count, tries: List[_Try], findings: Findings) -> None:
    """Judge what the last whole count cannot know: whether the board went on after it.

    What the tries after it gave is judged with the rest of the capture.
    """
    after = [one for one in tries if one.number > count.number]
    if not after:
        return
    unseen = after[-1].number - count.number - len(after)
    times = [count.up_seconds, *(one.up_seconds for one in after)]
    pause = max(later - earlier for earlier, later in zip(times, times[1:]))
    if unseen:
        findings.problem(
            "no-count",
            f"The capture has no line of {unseen} of the tries after the last whole count, so "
            "what each of them gave is not known.",
        )
    elif pause > MAX_PAUSE:
        findings.problem(
            "stood-still",
            f"After the last count, up to {_time(pause)} went by between two tries. The sketch "
            f"waits ten seconds, and more than {MAX_PAUSE} fails.",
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


def _read_runs(capture: Any) -> Tuple[List[_Run], int]:
    """The sketch's lines, by the start of the board they are from, and how many others."""
    if not isinstance(capture, str):
        raise ReadingsRefused("capture", f"must be text, got {type(capture).__name__}")
    if len(capture) > MAX_CAPTURE:
        raise ReadingsRefused("capture", f"is longer than {MAX_CAPTURE} characters")
    runs: List[_Run] = []
    seen: Set[Tuple[str, str]] = set()
    unread = 0
    before: Union[_Try, _Count, None] = None
    # Not splitlines(), which also splits on a form feed and on other characters.
    for line in re.split("[\r\n]+", capture):
        one = _read_line(line)
        if one is None:
            unread += bool(line.strip())
            continue
        if before is None or before.run != one.run:
            in_order = one.run not in seen
            seen.add(one.run)
            runs.append(_Run(one.run[0], []))
        else:
            in_order = _place(before) < _place(one) and before.up_seconds <= one.up_seconds
        if not in_order:
            raise ReadingsRefused(
                "capture",
                "the lines of one run are not in order. Join captures with the oldest first, and "
                "each only once",
            )
        if isinstance(one, _Count):
            runs[-1].count = one
        else:
            runs[-1].tries.append(one)
        before = one
    return runs, unread


def _place(line: Union[_Try, _Count]) -> Tuple[int, bool]:
    """Where a line stands in its run: the count after a try comes behind that try."""
    return line.number, isinstance(line, _Count)


def _read_line(line: str) -> Union[_Try, _Count, None]:
    """What a whole line of the sketch says, or ``None`` for any other line."""
    match = _TRY_LINE.fullmatch(line)
    if match is not None:
        elf, boot, number, up_seconds, *values, at77, at76 = match.groups()
        read = None if values[0] is None else (float(values[0]), float(values[1]), float(values[2]))
        return _Try((elf, boot), int(number), int(up_seconds), read, (at77, at76))
    text, _, check_value = line.rpartition(" crc=")
    match = _COUNT_LINE.fullmatch(text)
    if match is None or check_value != f"{zlib.crc32(text.encode()):08x}":
        return None
    elf, boot, number, up_seconds, failed, *last, at77, at76, pause = match.groups()[:10]
    last_failed = None
    if failed is not None:
        last_failed = _Try((elf, boot), int(last[0]), int(last[1]), None, (at77, at76))
    ends = [float(end) for end in match.groups()[10:] if end is not None]
    spans = tuple(zip(ends[::2], ends[1::2]))
    so_far = (int(number), int(up_seconds), int(failed or 0))
    count = _Count((elf, boot), *so_far, last_failed, int(pause), spans)
    return count if _adds_up(count) else None


def _adds_up(count: _Count) -> bool:
    """Whether the numbers of a count can all be true together, as the sketch's are."""
    last = count.last_failed
    return (
        # There are readings to give a span of, unless every try failed.
        bool(count.spans) == (count.failed < count.number)
        # The first pause begins at the start, so all of them together are the whole time.
        and count.longest_pause <= count.up_seconds <= count.number * count.longest_pause
        # The last failed try is one of the tries, and no other failed one came after it.
        and (last is None or count.failed <= last.number <= count.number)
        and (last is None or last.up_seconds <= count.up_seconds)
    )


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


def _time(seconds: int) -> str:
    hours, rest = divmod(seconds, 3600)
    return f"{hours} h {rest // 60} min" if hours else f"{rest // 60} min {rest % 60} s"


def _span(low: float, high: float, unit: str) -> str:
    return f"{low:.10g} to {high:.10g} {unit}"
