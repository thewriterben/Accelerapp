"""
Firmware build plan: what an ``arduino-cli`` build would be given, as data.

This module plans a build and never runs one. It opens no file, starts no
program and touches no network: every function here is text in, data out.
``docs/FIRMWARE_BUILD_PLAN.md`` records the choices made here and what a real
build still needs.

Three functions do the work:

* :func:`plan_build` takes the ``firmware`` block of a project manifest
  (OpenBuildCore's schema version 1), a board id, a work folder and the
  project's id, and returns a :class:`BuildPlan`: the text of an ``arduino-cli``
  configuration file, the compile call as a list of arguments, the environment
  to run it in, the folders the source goes in, and the core and libraries the
  build needs, each by version.
* :func:`plan_bus_scan` plans the bus scan test sketch this package carries for
  a board, which belongs to no project and so has no manifest.
* :func:`flash_command` returns the upload call as a list of arguments, to be
  shown to a person. Nothing here executes it.

All refuse, with :class:`BuildPlanRefused`, anything that is not a fixed
literal, a value that passed its own check, or a path under the work folder.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

import yaml

# ---------------------------------------------------------------------------
# The stated character sets and lengths.
#
# The first five restate ``$defs`` of OpenBuildCore's
# ``schema/project.v1.schema.json`` (read at its main on 2026-12-16), so that
# this module refuses on its own and does not rely on its caller having run
# that repository's validator. Every pattern is used with ``fullmatch``:
# ``re.match`` with a trailing ``$`` accepts a value that ends in a newline.
# ---------------------------------------------------------------------------

#: ``$defs/id``: the project's id. The manifest's ``name`` is display text and
#: is never used here.
_PROJECT_ID = re.compile(r"[a-z0-9][a-z0-9-]{0,63}")
#: ``$defs/core``: ``vendor:architecture``.
_CORE_NAME = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}:[a-z0-9][a-z0-9_-]{0,31}")
#: ``$defs/version``: two to four numbers. A value that does not match is not a pin.
_VERSION = re.compile(r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}")
#: ``$defs/library_name``.
_LIBRARY_NAME = re.compile(r"[A-Za-z0-9](?:[A-Za-z0-9 ._-]{0,62}[A-Za-z0-9])?")
#: ``$defs/path`` with the extra pattern ``firmware.sketch`` carries: up to
#: eight segments, the last one a folder name or a ``.ino`` file.
_SKETCH_SEGMENT = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_-])?"
_SKETCH = re.compile(rf"{_SKETCH_SEGMENT}(?:/{_SKETCH_SEGMENT}){{0,7}}")
_SKETCH_LAST = re.compile(r"[^./]+|.*\.ino")
_SKETCH_MAX = 255

#: This module's own rule for the third part of a board id. A fourth part
#: (board options, ``key=value``) is refused: it is free configuration, like a
#: build property.
_BOARD_NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,63}")
#: A Windows serial port. The studio plan writes ``^COM\d+$``; this is that
#: rule with ASCII digits only, no leading zero and at most three digits.
_PORT = re.compile(r"COM[1-9][0-9]{0,2}")
#: One folder name of the work folder: letters, digits, dot, underscore and
#: hyphen, starting with a letter or digit and not ending in a dot. No space: on
#: 2026-12-21 the ESP32 core's own link step failed under a folder with one.
_FOLDER_SEGMENT = r"[A-Za-z0-9](?:[A-Za-z0-9._-]{0,62}[A-Za-z0-9_-])?"
_WORK_FOLDER = re.compile(rf"([A-Za-z]):((?:\\{_FOLDER_SEGMENT}){{1,12}})")
_WORK_FOLDER_MAX = 120
#: Every argument of a returned command, whatever it is, holds only these.
_ARGUMENT = re.compile(r"[A-Za-z0-9:\\._-]+")

#: Names Windows gives to devices; a folder or file of that name is refused.
_DEVICE_NAMES = frozenset(
    ["CON", "PRN", "AUX", "NUL"]
    + [f"COM{n}" for n in range(1, 10)]
    + [f"LPT{n}" for n in range(1, 10)]
)

#: The keys ``$defs/firmware`` allows. This module reads the first four.
#: :mod:`.board_lookup` reads ``board``, and :mod:`.build_run` ``source`` and ``secrets``.
_FIRMWARE_KEYS = frozenset(
    [
        "framework",
        "sketch",
        "core",
        "libraries",
        "source",
        "board",
        "secrets",
        "flash_method",
        "tests",
    ]
)
_FRAMEWORKS = ("arduino",)

# ---------------------------------------------------------------------------
# The fixed literals. A returned command holds nothing else that begins with
# a hyphen. ``arduino-cli`` is a name, not a path: which file it is on a given
# machine is the runner's business, and no path to it is carried here.
# ---------------------------------------------------------------------------

PROGRAM = "arduino-cli"
_COMPILE_FLAGS = ("--config-file", "--fqbn", "--build-path", "--output-dir")
_UPLOAD_FLAGS = ("--config-file", "--fqbn", "--port", "--input-dir")
#: Named in refusals. They are refused because they are not in the lists above,
#: like every other option; the names are here so the message can say so.
NEVER_GENERATED = ("--additional-urls", "--build-property")

#: The package index each core is installed from, for a core that is not in
#: ``arduino-cli``'s own index. A fixed table: an address is never taken from a
#: manifest. Core 4.0.0 was installed from this one on 2026-12-21; the source of
#: the address is in docs/FIRMWARE_BUILD_PLAN.md, "Sources".
_INDEX_ADDRESSES = {
    "esp32:esp32": "https://espressif.github.io/arduino-esp32/package_esp32_index.json",
}

#: Variables beginning with this, in upper or lower case (Windows does not tell
#: them apart), are to be taken out of the environment of every call:
#: ``arduino-cli`` reads its settings from them.
ENVIRONMENT_REMOVE_PREFIX = "ARDUINO_"
#: The build time every plan states: 2020-01-01 00:00:00 UTC (Benji, 2026-12-21).
#: It is not a real build date and is not meant to look like one.
FIXED_BUILD_TIME = "1577836800"


class BuildPlanRefused(ValueError):
    """An input was refused. ``field`` names the input, ``reason`` says why."""

    def __init__(self, field: str, reason: str):
        super().__init__(f"{field}: {reason}")
        self.field = field
        self.reason = reason


@dataclass(frozen=True)
class Pin:
    """One thing the build needs at one version."""

    kind: str  # "core" or "library"
    name: str
    version: str


#: The bus scan test sketches (docs/BUS_SCAN.md). The core version is the one they
#: were compiled with.
BUS_SCAN_PROJECT_ID = "bus-scan"
BUS_SCAN_CORE = Pin("core", "esp32:esp32", "4.0.0")
#: The sketch for each board id. Each was compiled for the ids it is given here.
BUS_SCAN_SKETCHES = {
    "esp32:esp32:adafruit_qtpy_esp32s3_nopsram": "bus_scan_qtpy_esp32s3",
    "esp32:esp32:adafruit_qtpy_esp32s3_n4r2": "bus_scan_qtpy_esp32s3",
    # The XIAO Robot Board has no id of its own: this is its soldered-on module's.
    "esp32:esp32:XIAO_ESP32S3_Plus": "bus_scan_xiao_robot_board",
}
BUS_SCAN_BOARD_IDS = tuple(BUS_SCAN_SKETCHES)


@dataclass(frozen=True)
class BuildPlan:
    """A build, planned and not run."""

    project_id: str
    board_id: str
    work_folder: str
    #: Where the configuration file is to be written, and its whole content.
    config_path: str
    config_text: str
    #: The compile call, one argument per item, the program's name first.
    compile_arguments: Tuple[str, ...]
    #: The folder the compile call names for its binaries (``--output-dir``).
    output_folder: str
    #: Where the pinned source goes. No call names it. :mod:`.build_run` puts the
    #: package's sketch there when it is missing, and never changes one that is there.
    source_folder: str
    #: Where a fresh copy of ``source_folder`` goes before each compile. This is
    #: what is compiled, because a core may write into the sketch's own folder.
    copy_folder: str
    #: Variables to set for every ``arduino-cli`` call, by name. Every variable
    #: beginning with :data:`ENVIRONMENT_REMOVE_PREFIX` is to be removed first.
    environment: Tuple[Tuple[str, str], ...]
    #: The package index the core is installed from, or ``None`` when this module
    #: knows none and the core must be in ``arduino-cli``'s own index.
    index_address: Optional[str]
    #: The core first, then each library in the manifest's order.
    pins: Tuple[Pin, ...]

    def as_dict(self) -> Dict[str, Any]:
        """The plan as plain data, ready for JSON."""
        return {
            "project_id": self.project_id,
            "board_id": self.board_id,
            "work_folder": self.work_folder,
            "config_path": self.config_path,
            "config_text": self.config_text,
            "compile_arguments": list(self.compile_arguments),
            "output_folder": self.output_folder,
            "source_folder": self.source_folder,
            "copy_folder": self.copy_folder,
            "environment": {
                "remove_prefix": ENVIRONMENT_REMOVE_PREFIX,
                "set": dict(self.environment),
            },
            "index_address": self.index_address,
            "pins": [
                {"kind": pin.kind, "name": pin.name, "version": pin.version} for pin in self.pins
            ],
        }


@dataclass(frozen=True)
class _Layout:
    """Every path a plan names but :func:`_data_folder`. All are under the work folder."""

    config_file: str
    downloads: str
    user: str
    build_cache: str
    build: str
    output: str
    source: str
    copy: str
    home: str
    temp: str


def _shown(value: Any) -> str:
    """A refused value, for a message: quoted, escaped and cut short."""
    text = repr(value)
    return text if len(text) <= 60 else text[:57] + "..."


def _text(field: str, value: Any) -> str:
    if not isinstance(value, str):
        raise BuildPlanRefused(field, f"must be text, got {type(value).__name__}")
    return value


def _refuse_device_name(field: str, segment: str) -> None:
    name, dot, _ = segment.partition(".")
    if name.upper() in _DEVICE_NAMES:
        what = "begins with" if dot else "is"
        raise BuildPlanRefused(field, f"{_shown(segment)} {what} a Windows device name")


def _drive_refusal(letter: str) -> Optional[str]:
    """Why a work folder on this drive is refused, or ``None`` if it is accepted.

    ``letter`` is the drive letter in upper case, for example ``"A"``.

    Only drive A is accepted (Benji, 2026-12-16). Drive C is read-only for this
    project, and a drive nobody thought of is refused with it. See
    docs/FIRMWARE_BUILD_PLAN.md, "The drive rule".
    """
    if letter != "A":
        return f"drive {letter}: is not drive A, the only drive this project builds on"
    return None


def _check_work_folder(work_folder: Any) -> str:
    """The work folder, checked as text. Nothing on disk is looked at."""
    field = "work_folder"
    folder = _text(field, work_folder)
    if len(folder) > _WORK_FOLDER_MAX:
        raise BuildPlanRefused(field, f"is longer than {_WORK_FOLDER_MAX} characters")
    if " " in folder:
        raise BuildPlanRefused(
            field,
            f"{_shown(folder)} holds a space, and the ESP32 core 4.0.0 does not build "
            "under a folder whose name has one",
        )
    match = _WORK_FOLDER.fullmatch(folder)
    if match is None:
        raise BuildPlanRefused(
            field,
            f"{_shown(folder)} is not a drive letter, a colon and one to twelve folder names "
            "separated by single backslashes, each of letters, digits, dot, underscore and hyphen",
        )
    refusal = _drive_refusal(match.group(1).upper())
    if refusal is not None:
        raise BuildPlanRefused(field, refusal)
    for segment in match.group(2).split("\\")[1:]:
        _refuse_device_name(field, segment)
    return folder


def _check_project_id(project_id: Any) -> str:
    field = "project_id"
    value = _text(field, project_id)
    if _PROJECT_ID.fullmatch(value) is None:
        raise BuildPlanRefused(
            field,
            f"{_shown(value)} is not 1 to 64 lower-case letters, digits and hyphens, "
            "starting with a letter or digit",
        )
    _refuse_device_name(field, value)
    return value


def _check_board_id(board_id: Any, field: str = "board_id") -> str:
    value = _text(field, board_id)
    parts = value.split(":")
    if (
        len(parts) != 3
        or _CORE_NAME.fullmatch(":".join(parts[:2])) is None
        or _BOARD_NAME.fullmatch(parts[2]) is None
    ):
        raise BuildPlanRefused(
            field,
            f"{_shown(value)} is not vendor:architecture:board, three parts of letters, "
            "digits, underscore and hyphen (and dot in the third), with no board options",
        )
    return value


def _check_port(port: Any) -> str:
    field = "port"
    value = _text(field, port)
    if _PORT.fullmatch(value) is None:
        raise BuildPlanRefused(field, f"{_shown(value)} is not COM1 to COM999")
    return value


def _check_sketch(sketch: Any) -> str:
    field = "firmware.sketch"
    value = _text(field, sketch)
    if (
        len(value) > _SKETCH_MAX
        or _SKETCH.fullmatch(value) is None
        or _SKETCH_LAST.fullmatch(value.rsplit("/", 1)[-1]) is None
    ):
        raise BuildPlanRefused(
            field,
            f"{_shown(value)} is not a relative path of up to eight names separated by '/', "
            "each of letters, digits, dot, underscore and hyphen, ending in a folder name "
            "or a .ino file",
        )
    for segment in value.split("/"):
        _refuse_device_name(field, segment)
    return value


def _check_version(field: str, entry: Mapping[str, Any]) -> str:
    version = entry.get("version")
    if not isinstance(version, str) or _VERSION.fullmatch(version) is None:
        raise BuildPlanRefused(
            field,
            f"not pinned: {_shown(version)} is not a version of two to four numbers",
        )
    return version


def _check_core(core: Any) -> Pin:
    field = "firmware.core"
    if not isinstance(core, Mapping):
        raise BuildPlanRefused(field, "must be an object with a name and a version")
    name = _text(f"{field}.name", core.get("name"))
    if _CORE_NAME.fullmatch(name) is None:
        raise BuildPlanRefused(f"{field}.name", f"{_shown(name)} is not vendor:architecture")
    return Pin("core", name, _check_version(f"{field}.version", core))


def _check_libraries(libraries: Any) -> List[Pin]:
    field = "firmware.libraries"
    if libraries is None:
        return []
    if not isinstance(libraries, list) or not libraries:
        raise BuildPlanRefused(field, "must be null or a list with at least one library")
    pins: List[Pin] = []
    seen = set()
    for index, library in enumerate(libraries):
        at = f"{field}[{index}]"
        if not isinstance(library, Mapping):
            raise BuildPlanRefused(at, "must be an object with a name and a version")
        name = _text(f"{at}.name", library.get("name"))
        if _LIBRARY_NAME.fullmatch(name) is None:
            raise BuildPlanRefused(
                f"{at}.name",
                f"{_shown(name)} is not 1 to 64 letters, digits, space, dot, underscore and "
                "hyphen, starting and ending with a letter or digit",
            )
        if name.lower() in seen:
            raise BuildPlanRefused(f"{at}.name", f"{_shown(name)} is listed more than once")
        seen.add(name.lower())
        pins.append(Pin("library", name, _check_version(f"{at}.version", library)))
    return pins


def _layout(work_folder: str, project_id: str) -> _Layout:
    project = f"{work_folder}\\projects\\{project_id}"
    return _Layout(
        config_file=f"{project}\\arduino-cli.yaml",
        # Shared by every project in the work folder: the archives kept here are
        # what lets a later build run with the network off.
        downloads=f"{work_folder}\\downloads",
        user=f"{project}\\user",
        build_cache=f"{project}\\cache",
        build=f"{project}\\build",
        output=f"{project}\\out",
        source=f"{project}\\source",
        copy=f"{project}\\copy",
        home=f"{project}\\home",
        temp=f"{project}\\tmp",
    )


def _data_folder(work_folder: str, core: Pin) -> str:
    """Where this version of this core is installed (``directories.data``).

    One folder for every project that pins it: an installed core takes gigabytes,
    and a build only reads it. Another version has another folder, so that each
    holds one core.
    """
    return f"{work_folder}\\core\\{core.name.replace(':', '-')}-{core.version}"


def _environment(layout: _Layout) -> Tuple[Tuple[str, str], ...]:
    """What to set for every call, so that nothing lands in the user's own folders.

    TEMP and TMP are not enough: on 2026-12-21 ``arduino-cli`` and the PowerShell
    the ESP32 core starts both wrote under LOCALAPPDATA.
    """
    return (
        ("TEMP", layout.temp),
        ("TMP", layout.temp),
        ("TMPDIR", layout.temp),
        ("HOME", layout.home),
        ("USERPROFILE", layout.home),
        ("LOCALAPPDATA", f"{layout.home}\\AppData\\Local"),
        ("APPDATA", f"{layout.home}\\AppData\\Roaming"),
        # Read by the compiler in place of the clock for __DATE__ and __TIME__.
        ("SOURCE_DATE_EPOCH", FIXED_BUILD_TIME),
    )


def _config_text(layout: _Layout, data: str, index_address: Optional[str]) -> str:
    """The configuration file. Each key is one the arduino-cli 1.4 manual lists."""
    config = {
        "board_manager": {
            "additional_urls": [] if index_address is None else [index_address],
            "enable_unsafe_install": False,
        },
        # Two more places arduino-cli writes by default outside ``directories``:
        # this one, and the build path, which the compile call sets.
        "build_cache": {"path": layout.build_cache},
        "directories": {
            "data": data,
            "downloads": layout.downloads,
            "user": layout.user,
        },
        "library": {"enable_unsafe_install": False},
        "metrics": {"enabled": False},
        "updater": {"enable_notification": False},
    }
    return yaml.safe_dump(config, default_flow_style=False, sort_keys=True)


def _checked_arguments(arguments: Sequence[str], flags: Sequence[str]) -> Tuple[str, ...]:
    """The last check on a command before it is returned.

    Whatever the checks before it let through, no argument leaves with a
    character outside the stated set, and none that begins with a hyphen leaves
    unless it is one of this command's fixed flags.
    """
    field = "arguments"
    for argument in arguments:
        if not isinstance(argument, str) or _ARGUMENT.fullmatch(argument) is None:
            raise BuildPlanRefused(
                field,
                f"{_shown(argument)} holds a character outside letters, digits, colon, "
                "backslash, dot, underscore and hyphen",
            )
        if argument.startswith("-") and argument not in flags:
            raise BuildPlanRefused(
                field,
                f"{_shown(argument)} is not an option this tool generates; it never generates "
                + " or ".join(NEVER_GENERATED),
            )
    return tuple(arguments)


def plan_build(firmware: Any, board_id: Any, work_folder: Any, project_id: Any) -> BuildPlan:
    """Plan a build. Nothing is run, written, read or downloaded.

    Args:
        firmware: the manifest's ``firmware`` block, as it is in the file.
        board_id: the Arduino board id, ``vendor:architecture:board``. Its first
            two parts must be the manifest's core.
        work_folder: an absolute Windows folder. Every path in the plan is under it.
        project_id: the manifest's ``id``.

    Raises:
        BuildPlanRefused: for any input that fails its check.
    """
    if project_id == BUS_SCAN_PROJECT_ID:
        raise BuildPlanRefused(
            "project_id",
            f"{_shown(project_id)} is kept for the bus scan test sketches, "
            "whose folders this project would share",
        )
    return _plan(firmware, board_id, work_folder, project_id)


def plan_bus_scan(board_id: Any, work_folder: Any) -> BuildPlan:
    """Plan a build of a board's bus scan test sketch. Nothing is run or written.

    The sketch is the folder in ``test_sketches`` beside this module that
    :data:`BUS_SCAN_SKETCHES` names for the board. It goes under the plan's
    ``source_folder`` with its name unchanged.

    Raises:
        BuildPlanRefused: for a board id that is not one of
            :data:`BUS_SCAN_BOARD_IDS`, or a work folder that fails its check.
    """
    board = _check_board_id(board_id)
    if board not in BUS_SCAN_BOARD_IDS:
        raise BuildPlanRefused(
            "board_id",
            f"{_shown(board)} is not a board a bus scan sketch was compiled for: "
            + " or ".join(BUS_SCAN_BOARD_IDS),
        )
    firmware = {
        "framework": "arduino",
        "sketch": BUS_SCAN_SKETCHES[board],
        "core": {"name": BUS_SCAN_CORE.name, "version": BUS_SCAN_CORE.version},
        "libraries": None,
    }
    return _plan(firmware, board, work_folder, BUS_SCAN_PROJECT_ID)


def _firmware_block(firmware: Any) -> Mapping[str, Any]:
    if not isinstance(firmware, Mapping):
        raise BuildPlanRefused("firmware", "the manifest has no firmware block")
    return firmware


def _plan(firmware: Any, board_id: Any, work_folder: Any, project_id: Any) -> BuildPlan:
    firmware = _firmware_block(firmware)
    unknown = sorted(str(key) for key in firmware if key not in _FIRMWARE_KEYS)
    if unknown:
        raise BuildPlanRefused("firmware", f"has a key this tool does not know: {_shown(unknown)}")
    if firmware.get("framework") not in _FRAMEWORKS:
        raise BuildPlanRefused(
            "firmware.framework", f"{_shown(firmware.get('framework'))} is not 'arduino'"
        )
    sketch = _check_sketch(firmware.get("sketch"))
    core = _check_core(firmware.get("core"))
    libraries = _check_libraries(firmware.get("libraries"))

    board = _check_board_id(board_id)
    if not board.startswith(core.name + ":"):
        raise BuildPlanRefused(
            "board_id", f"{_shown(board)} is not a board of the manifest's core, {core.name}"
        )
    folder = _check_work_folder(work_folder)
    project = _check_project_id(project_id)

    layout = _layout(folder, project)
    index_address = _INDEX_ADDRESSES.get(core.name)
    sketch_path = layout.copy + "\\" + sketch.replace("/", "\\")
    compile_arguments = _checked_arguments(
        [
            PROGRAM,
            "compile",
            "--config-file",
            layout.config_file,
            "--fqbn",
            board,
            "--build-path",
            layout.build,
            "--output-dir",
            layout.output,
            sketch_path,
        ],
        _COMPILE_FLAGS,
    )
    return BuildPlan(
        project_id=project,
        board_id=board,
        work_folder=folder,
        config_path=layout.config_file,
        config_text=_config_text(layout, _data_folder(folder, core), index_address),
        compile_arguments=compile_arguments,
        output_folder=layout.output,
        source_folder=layout.source,
        copy_folder=layout.copy,
        environment=_environment(layout),
        index_address=index_address,
        pins=tuple([core] + libraries),
    )


def flash_command(
    board_id: Any, port: Any, binary_path: Any, work_folder: Any, project_id: Any
) -> List[str]:
    """The upload call, as a list of arguments to show. It is never run here.

    This checks text and reads no file. :func:`.build_run.checked_flash_command` and
    :func:`.build_run.checked_project_flash_command` give the same call after
    comparing what is in the folder with the build's record.

    ``binary_path`` must be the output folder a plan for this work folder and
    project names (:attr:`BuildPlan.output_folder`), character for character.
    Any other path is refused: this tool did not name it.

    Raises:
        BuildPlanRefused: for any input that fails its check.
    """
    board = _check_board_id(board_id)
    serial_port = _check_port(port)
    layout = _layout(_check_work_folder(work_folder), _check_project_id(project_id))
    if binary_path != layout.output:
        raise BuildPlanRefused(
            "binary_path", f"{_shown(binary_path)} is not the output folder this tool named"
        )
    return list(
        _checked_arguments(
            [
                PROGRAM,
                "upload",
                "--config-file",
                layout.config_file,
                "--fqbn",
                board,
                "--port",
                serial_port,
                "--input-dir",
                layout.output,
            ],
            _UPLOAD_FLAGS,
        )
    )


def display_lines(arguments: Sequence[str]) -> List[str]:
    """A command for display: one argument per line, each in single quotes.

    An argument that could close the quote, or that is not one this module
    generates, is refused rather than escaped.
    """
    checked = _checked_arguments(arguments, _COMPILE_FLAGS + _UPLOAD_FLAGS)
    return [f"'{argument}'" for argument in checked]
