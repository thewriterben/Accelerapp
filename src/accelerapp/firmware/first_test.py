"""
What to try, in order, when a board's first test fails.

An upload can stop, the board can print nothing, a bus scan can miss a part, and a
readings check can fail. Each kind of problem has a short list of steps here, and each
step names the pages it rests on. Steps that need no tool come first. A step that needs a
multimeter is the last of its list.

**No step was tried on a real board yet.** They are put together from what the makers of
the boards, the sensor's library, the core and the upload tool write, and from this
repository's own documents. docs/FIRST_TEST.md has the same steps, for a person to read.

This module is text and data. It opens no file and no connection, and starts no program.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

_ADAFRUIT = "https://learn.adafruit.com"
_QTPY = f"{_ADAFRUIT}/adafruit-qt-py-esp32-s3"
_BME280 = f"{_ADAFRUIT}/adafruit-bme280-humidity-barometric-pressure-temperature-sensor-breakout"
_GITHUB = "https://github.com"
_BME280_LIBRARY = f"{_GITHUB}/adafruit/Adafruit_BME280_Library/blob/2.3.0"
_CORE = f"{_GITHUB}/espressif/arduino-esp32/blob/4.0.0"
_ESPTOOL = f"{_GITHUB}/espressif/esptool/blob/v5.3.1/docs/en"
_IDF = f"{_GITHUB}/espressif/esp-idf/blob/v6.1.1"
_OUR_DOCS = f"{_GITHUB}/thewriterben/Accelerapp/blob/main/docs"

QTPY_PINS = f"{_QTPY}/pinouts"
QTPY_LOADER = f"{_QTPY}/factory-reset"
QTPY_UPLOAD = f"{_QTPY}/arduino-ide-setup-4mb-2mb-psram"
QTPY_SCAN = f"{_QTPY}/i2c-scan-test"
QTPY_PORT = f"{_QTPY}/advanced-serial-console-on-windows"
XIAO_ROBOT = "https://wiki.seeedstudio.com/xiao_robot_kit_getting_started/"
CORE_HELP = f"{_CORE}/docs/en/troubleshooting.rst"
CORE_USB = f"{_CORE}/docs/en/tutorials/cdc_dfu_flash.rst"
CORE_I2C = f"{_CORE}/cores/esp32/esp32-hal-i2c-ng.c"
ESPTOOL_HELP = f"{_ESPTOOL}/troubleshooting.rst"
BOOT_MODE = f"{_ESPTOOL}/advanced-topics/boot-mode-selection.rst"
IDF_I2C = f"{_IDF}/components/esp_driver_i2c/include/driver/i2c_master.h"
SCAN_HELP = f"{_ADAFRUIT}/scanning-i2c-addresses/troubleshooting"
HOT_SWAP = f"{_ADAFRUIT}/working-with-i2c-devices/hot-swapping"
I2C_LIST = f"{_ADAFRUIT}/i2c-addresses/the-list"
BME280_PINS = f"{_BME280}/pinouts"
BME280_ID = f"{_BME280_LIBRARY}/examples/bme280test/bme280test.ino"
BUS_SCAN_DOC = f"{_OUR_DOCS}/BUS_SCAN.md"
READINGS_DOC = f"{_OUR_DOCS}/READINGS_CHECK.md"

#: Every page that a step rests on, in the order in which docs/FIRST_TEST.md numbers them.
SOURCES: Tuple[str, ...] = (
    QTPY_PINS,
    QTPY_LOADER,
    QTPY_UPLOAD,
    QTPY_SCAN,
    QTPY_PORT,
    XIAO_ROBOT,
    CORE_HELP,
    CORE_USB,
    CORE_I2C,
    ESPTOOL_HELP,
    BOOT_MODE,
    IDF_I2C,
    SCAN_HELP,
    HOT_SWAP,
    I2C_LIST,
    BME280_PINS,
    BME280_ID,
    BUS_SCAN_DOC,
    READINGS_DOC,
)


@dataclass(frozen=True)
class Step:
    """One thing to try, and the pages it rests on."""

    text: str
    sources: Tuple[str, ...]


_RESEAT = Step(
    "Unplug the board from USB, and from its battery if it has one. Check the lead between the "
    "board and the module, and press it fully in at both ends. Then plug the board in and test "
    "again.",
    (SCAN_HELP, HOT_SWAP),
)
_OTHER_LEAD = Step(
    "Unplug the board from USB, and from its battery if it has one. Put another lead between the "
    "board and the module, then plug the board in and test again.",
    (SCAN_HELP, HOT_SWAP),
)
_PORT_NAME = Step(
    "Look for the board's port again and read from that one. It may not have the name that it had "
    "during the upload.",
    (CORE_USB, QTPY_LOADER),
)
_BAUD_AND_DTR = Step(
    "Read the port at 115200 baud and with its DTR line high. In Oh-Ben-Claw that is "
    'lines = "both-high" in the port\'s entry.',
    (READINGS_DOC, XIAO_ROBOT),
)
_MEASURE_BOARD = Step(
    "If you have a multimeter, measure the voltage between the board's 3.3 V pin and GND while it "
    "is plugged in. Let no probe touch two pins at once. It should be close to 3.3 V. Well below "
    "that, the board does not get enough power: try another cable and another USB port.",
    (QTPY_PINS, ESPTOOL_HELP, CORE_HELP),
)
_MEASURE_MODULE = Step(
    "If you have a multimeter, measure the voltage between the module's power pin (VIN or 3V3, "
    "as printed on the module) and its GND pin while the board is plugged in. Let no probe touch "
    "two pins at once. On the QT Py's plug-in socket it should be close to 3.3 V. With none, the "
    "lead or the socket brings no power.",
    (QTPY_PINS, BME280_PINS),
)

_RIGHT_SOCKET = Step(
    "Look where the module is plugged in. On the QT Py it has to be the plug-in socket: the pins "
    "SDA and SCL are another bus. On the XIAO Robot Board it has to be one of the two Grove I2C "
    "ports. If it is not, unplug the board from USB, and from its battery if it has one, move the "
    "lead, plug the board in and test again.",
    (QTPY_PINS, XIAO_ROBOT, SCAN_HELP, HOT_SWAP, BUS_SCAN_DOC),
)

_PART_SILENT = (
    _RIGHT_SOCKET,
    _RESEAT,
    Step(
        "Look at the module's power light, if it has one. It should be lit while the board is "
        "plugged in. If it is dark, the module probably gets no power.",
        (QTPY_SCAN,),
    ),
    Step(
        "Read the name printed on the module. Is it the one that the project names? If the bus "
        "scan found something at an address that the project does not name, it may be this module.",
        (SCAN_HELP,),
    ),
    _OTHER_LEAD,
    _MEASURE_MODULE,
)

#: The steps for each kind of problem, the first to try first.
STEPS: Mapping[str, Tuple[Step, ...]] = {
    "no-port": (
        Step(
            "Try another USB cable, one that is known to carry data. Some cables only charge.",
            (CORE_HELP, XIAO_ROBOT),
        ),
        Step(
            "Plug the cable into another USB port, on the computer itself and not on a hub.",
            (CORE_HELP,),
        ),
        Step(
            "Find out which port is the board's: open Device Manager and unfold Ports (COM & LPT), "
            "unplug the board, plug it in again, and see which entry is new. It may be called only "
            "USB Serial Device.",
            (QTPY_PORT,),
        ),
        Step(
            "Put the board into its boot loader by hand, and look for the port again, perhaps "
            "under another name: hold BOOT, press and let go of RESET (RST on a XIAO), then let go "
            "of BOOT.",
            (QTPY_LOADER, XIAO_ROBOT, CORE_USB),
        ),
    ),
    "upload-stops": (
        Step(
            "Check that the upload command names the port that the board has now.",
            (ESPTOOL_HELP,),
        ),
        Step(
            "Close every other program that has the port open, such as a serial monitor, and "
            "upload again.",
            (ESPTOOL_HELP,),
        ),
        Step(
            "Put the board into its boot loader by hand and upload again: hold BOOT, press and let "
            "go of RESET (RST on a XIAO), then let go of BOOT. If the port has another name now, "
            "ask for the upload command again with that name.",
            (QTPY_LOADER, XIAO_ROBOT, CORE_USB),
        ),
        Step(
            "If it still stops, hold BOOT down before the upload starts, and keep it down until "
            "the upload has connected to the board.",
            (BOOT_MODE, CORE_HELP),
        ),
        Step(
            "Try another USB cable, a short one, and another USB port on the computer itself, not "
            "on a hub.",
            (ESPTOOL_HELP, CORE_HELP),
        ),
    ),
    "nothing-printed": (
        Step(
            "Press RESET (RST on a XIAO) once: after an upload the program may start only then.",
            (QTPY_UPLOAD, XIAO_ROBOT),
        ),
        _PORT_NAME,
        _BAUD_AND_DTR,
        _MEASURE_BOARD,
    ),
    "no-scan": (
        Step(
            "Press RESET (RST on a XIAO) once. Then capture at least twenty seconds of what the "
            "board prints, without timestamps, and check again.",
            (BUS_SCAN_DOC, QTPY_UPLOAD, XIAO_ROBOT),
        ),
        _PORT_NAME,
        _BAUD_AND_DTR,
        Step(
            "If the board prints other lines and no scan, another program may be on it: upload the "
            "test sketch again.",
            (BUS_SCAN_DOC,),
        ),
    ),
    "bus-not-started": (
        Step(
            "Press RESET (RST on a XIAO) once, then capture and check again.",
            (QTPY_PINS, XIAO_ROBOT),
        ),
        Step(
            "If it says so again, upload the same program once more: the test sketch for a bus "
            "scan, the project's own program for a reading. The fault is most likely in the board "
            "or in its program and not in a lead: the board starts its bus before it speaks to any "
            "module.",
            (CORE_I2C, BUS_SCAN_DOC, READINGS_DOC),
        ),
    ),
    "bus-errors": (
        _RESEAT,
        _OTHER_LEAD,
        Step(
            "Is the part a bare chip, or a module without pull-up resistors? Then unplug the board "
            "from USB, and from its battery if it has one, connect SDA and SCL to 3.3 V through a "
            "resistor each, of 2.2 to 10 kilohms, plug the board in and test again. A bus without "
            "them can give such errors.",
            (QTPY_SCAN, IDF_I2C),
        ),
    ),
    "part-silent": _PART_SILENT,
    "optional-part-silent": _PART_SILENT,
    "no-line": (
        Step(
            "Press RESET (RST on a XIAO) once. Then capture at least a minute of what the board "
            "prints, without timestamps, and check again: the sketch prints about every ten "
            "seconds.",
            (READINGS_DOC, QTPY_UPLOAD, XIAO_ROBOT),
        ),
        _PORT_NAME,
        _BAUD_AND_DTR,
        Step(
            "Upload the project's program again: the bus scan's test sketch may still be on the "
            "board.",
            (READINGS_DOC,),
        ),
    ),
    "another-build": (
        Step(
            "The board runs another build than the one this check looks at. Upload the project's "
            "last build again, then capture and check again.",
            (READINGS_DOC,),
        ),
    ),
    "look-alike": (
        Step(
            "Read the name printed on the module. The project needs a BME280. A BMP280 or a BME680 "
            "can answer at the same address and is another sensor.",
            (BME280_ID, I2C_LIST),
        ),
        _RESEAT,
        _OTHER_LEAD,
    ),
    "sensor-not-ready": (_RESEAT, _OTHER_LEAD),
    "at-an-end": (
        Step(
            "Test in ordinary room air. At a true humidity of 100 % this check fails too.",
            (READINGS_DOC,),
        ),
        _RESEAT,
        _OTHER_LEAD,
    ),
    "outside-range": (
        Step(
            "Check the range that was given: its unit, and where the numbers came from. A weather "
            "report usually gives the pressure for sea level, and the sensor measures it where it "
            "stands.",
            (READINGS_DOC,),
        ),
        Step(
            "Compare with a second instrument beside the sensor. If the two agree, the range was "
            "wrong. Do not widen it only to pass.",
            (READINGS_DOC,),
        ),
    ),
    "no-count": (
        Step(
            "Capture at least a minute of what the board prints again, without timestamps, and "
            "check again: after each reading the board prints its count in a line of its own.",
            (READINGS_DOC,),
        ),
        Step(
            "If no line begins with `OBC-SINCE-START`, the program on the board is older than the "
            "count. Build the project's program again and upload it. The hours then begin again.",
            (READINGS_DOC,),
        ),
    ),
    "too-short": (
        Step(
            "Leave the board running until the hours are over, and check again. Do not press "
            "RESET and do not unplug it: each start begins the count again.",
            (READINGS_DOC,),
        ),
        Step(
            "If it should have run longer, see whether opening the port starts the board again: "
            "take two captures a few minutes apart. If `boot=` differs between them, the hours "
            "cannot be read this way.",
            (READINGS_DOC,),
        ),
        Step(
            "Leave the board on one USB supply for all the hours. Moving its cable, for example "
            "from a charger to the computer, starts it again.",
            (READINGS_DOC,),
        ),
    ),
    "stood-still": (
        Step(
            "Press RESET and let the hours run again. If it happens again, keep both results: the "
            "sketch does not wait that long by itself, and nothing here explains it yet.",
            (READINGS_DOC,),
        ),
    ),
}

#: What a person sees when an upload goes wrong, and the kind of its steps.
UPLOAD_FAILURES: Tuple[Tuple[str, str], ...] = (
    ("no-port", "The board's port is not in the list: Device Manager, Ports (COM & LPT)"),
    ("upload-stops", "The port is in the list, and the upload stops with an error"),
    ("nothing-printed", "The upload ended without an error, and the board prints nothing"),
)

#: The kinds that are a problem in one case only, and that case.
ONLY_IF: Mapping[str, str] = {"optional-part-silent": "the part is fitted"}


class Findings:
    """The problems and notes of a check, as they come up. A problem always has a kind."""

    def __init__(self) -> None:
        self._problems: List[str] = []
        self._notes: List[str] = []
        self._to_try: List[Tuple[str, str]] = []

    def problem(self, kind: str, text: str) -> None:
        """Something that makes the check fail. `kind` is a key of `STEPS`."""
        self._add(kind, text)
        self._problems.append(text)

    def note(self, text: str, kind: Optional[str] = None) -> None:
        """Something to know that fails nothing. It has steps only when it has a kind."""
        if kind is not None:
            self._add(kind, text)
        self._notes.append(text)

    def _add(self, kind: str, text: str) -> None:
        if kind not in STEPS:
            raise KeyError(f"no steps for a problem of the kind {kind!r}")
        self._to_try.append((kind, text))

    def outcome(self) -> Tuple[Tuple[str, ...], Tuple[str, ...], Tuple[Tuple[str, str], ...]]:
        """The problems, the notes and what to try, in the order of a result's last fields."""
        return tuple(self._problems), tuple(self._notes), tuple(self._to_try)


def _listed(kind: str) -> List[Dict[str, Any]]:
    return [{"try": step.text, "sources": list(step.sources)} for step in STEPS[kind]]


def next_steps(to_try: Sequence[Tuple[str, str]]) -> List[Dict[str, Any]]:
    """What to try for the problems of a check. Problems of one kind share one list."""
    entries: Dict[str, Dict[str, Any]] = {}
    for kind, text in to_try:
        if kind not in entries:
            only_if = {"only_if": ONLY_IF[kind]} if kind in ONLY_IF else {}
            entries[kind] = {"for": [], **only_if, "steps": _listed(kind)}
        entries[kind]["for"].append(text)
    return list(entries.values())


def if_it_fails() -> List[Dict[str, Any]]:
    """What to try when an upload fails, or when the board prints nothing after it."""
    return [{"seen": seen, "steps": _listed(kind)} for kind, seen in UPLOAD_FAILURES]
