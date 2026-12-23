"""
Firmware build: run one planned ``arduino-cli`` compile and record what it made.

:mod:`.build_plan` says what a build would be given and runs nothing. This module
follows such a plan: it checks, compiles and hashes. It never installs a core,
never flashes a board, and blocks ``arduino-cli``'s own downloads.

:func:`build_bus_scan` builds a board's bus scan test sketch, and :func:`build_project`
a project's own. All of them are in this package. :func:`checked_flash_command` and
:func:`checked_project_flash_command` give the upload call for each, once its files
match its record. A project's bus scan must have passed as well.
``docs/FIRMWARE_BUILD_PLAN.md``, "Running a build" and "The upload call", says what
is checked, what is deleted and what is not checked.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
from dataclasses import dataclass, replace
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Sequence, Tuple

import yaml

from .build_plan import (
    BUS_SCAN_CORE,
    BUS_SCAN_PROJECT_ID,
    BUS_SCAN_SKETCHES,
    PROGRAM,
    BuildPlan,
    BuildPlanRefused,
    Pin,
    _shown,
    flash_command,
    plan_build,
    plan_bus_scan,
)
from .bus_scan_result import check_passed

#: The only file name accepted for the program. A ``.cmd`` or ``.bat`` file would
#: be started through the command interpreter, which reads its arguments again.
PROGRAM_FILE = PROGRAM + ".exe"
#: The version the trial of 2026-12-21 ran. Another one is used, and noted.
TRIED_VERSION = "1.4.1"
#: Where ``arduino-cli`` is told to find its proxy: a port nothing listens on, so
#: a download fails. It ignores HTTP_PROXY and HTTPS_PROXY.
BLOCKED_PROXY = "http://127.0.0.1:9"

RECORD_NAME = "build-record.json"
#: Marks a record :func:`_check_build` can read. A record that means something else
#: gets another number.
RECORD_FORMAT = "accelerapp-build-record/2"
LOG_NAME = "compile.log"
_LOCK_NAME = "building"
#: How many characters a failed compile's message has from each end of a long output.
_LOG_PART = 2000
#: ``arduino-cli`` colours its output, also in a file.
_COLOUR = re.compile(r"\x1b\[[0-9;]*m")
#: ``arduino-cli`` calls the program by the sketch's name and this.
_BINARY_SUFFIX = ".ino.bin"
_TEST_SKETCHES = Path(__file__).parent / "test_sketches"
#: The files of the ESP32 core 4.0.0 that an upload sends for each board id, by their
#: path in the core's folder. ``arduino-cli board details --show-properties=expanded``
#: prints what is sent, as ``tools.esptool_py.upload.pattern_args``: each address in it
#: has a file after it. The other three are the build's own. ``tinyuf2.bin`` comes from
#: the partition option a board has when none is given, so a board can be without it.
_CORE_FILES_SENT = {
    "esp32:esp32:adafruit_qtpy_esp32s3_nopsram": (
        "tools/partitions/boot_app0.bin",
        "variants/adafruit_qtpy_esp32s3_nopsram/tinyuf2.bin",
    ),
    "esp32:esp32:adafruit_qtpy_esp32s3_n4r2": (
        "tools/partitions/boot_app0.bin",
        "variants/adafruit_qtpy_esp32s3_n4r2/tinyuf2.bin",
    ),
    "esp32:esp32:XIAO_ESP32S3_Plus": ("tools/partitions/boot_app0.bin",),
}
#: The sketches a project's manifest can name, each with the board ids it is for. Those
#: are the ones its own ``#if`` accepts. On any other board it stops the compile, which
#: is after the last build was deleted.
_PROJECT_SKETCHES = {
    "env_monitor_modules": (
        "esp32:esp32:adafruit_qtpy_esp32s3_nopsram",
        "esp32:esp32:adafruit_qtpy_esp32s3_n4r2",
    ),
}
#: ``IO_REPARSE_TAG_MOUNT_POINT``. Python has the name on Windows only.
_JUNCTION_TAG = getattr(stat, "IO_REPARSE_TAG_MOUNT_POINT", 0xA0000003)

_NOTES = (
    "arduino-cli's own downloads were blocked. The programs the core starts were not.",
    "The core's version is what arduino-cli reports. The core's files were not checked.",
    "Nothing here looked for files changed on drive C.",
)


class BuildFailed(RuntimeError):
    """A program was started and did not do what the build needs."""


@dataclass(frozen=True)
class FileHash:
    """One file, by its path under the folder it was found in."""

    path: str
    size: int
    sha256: str


@dataclass(frozen=True)
class BuildRecord:
    """A build that finished."""

    plan: BuildPlan
    #: The compile call as it was run: the plan's, with the program's full path.
    arguments: Tuple[str, ...]
    #: The folder it was run in. The compiler writes it into the program, so the
    #: same source built from another folder gives another file.
    run_in: str
    program_version: str
    program_sha256: str
    core: Pin
    #: Every variable the program was given. It was given no other.
    environment: Mapping[str, str]
    source_files: Tuple[FileHash, ...]
    output_files: Tuple[FileHash, ...]
    #: What an upload uses from outside the output folder, by its path under the
    #: work folder. See :func:`_upload_paths`.
    upload_files: Tuple[FileHash, ...]
    log_path: str
    notes: Tuple[str, ...]

    def as_dict(self) -> Dict[str, Any]:
        """The record as plain data, ready for JSON."""
        return {
            "format": RECORD_FORMAT,
            "project_id": self.plan.project_id,
            "board_id": self.plan.board_id,
            "arduino_cli": {
                "path": self.arguments[0],
                "version": self.program_version,
                "sha256": self.program_sha256,
            },
            "core": {"name": self.core.name, "version": self.core.version},
            "compile_arguments": list(self.arguments),
            "run_in": self.run_in,
            "environment": dict(self.environment),
            "source_files": [vars(entry) for entry in self.source_files],
            "output_folder": self.plan.output_folder,
            "output_files": [vars(entry) for entry in self.output_files],
            "upload_files": [vars(entry) for entry in self.upload_files],
            "log_path": self.log_path,
            "notes": list(self.notes),
        }


def build_bus_scan(board_id: Any, work_folder: Any, program: Any) -> BuildRecord:
    """Compile a board's bus scan test sketch.

    The core must already be installed in the plan's data folder. The project's
    ``copy``, ``build`` and ``out`` folders are emptied first, so a build replaces
    the last one, whichever board that was for.

    Args:
        board_id: one of :data:`.build_plan.BUS_SCAN_BOARD_IDS`.
        work_folder: the folder every path is under, on drive A.
        program: the full path of ``arduino-cli.exe``.

    Raises:
        BuildPlanRefused: for an input, a folder or an installed core that fails
            its check. An earlier build's record and output files are still there.
        BuildFailed: when ``arduino-cli`` fails or leaves no program.
        OSError: when a file cannot be read, written or deleted.
    """
    plan = plan_bus_scan(board_id, work_folder)
    return _run(plan, _bus_scan_sketch(plan), program)


def build_project(
    firmware: Any, board_id: Any, work_folder: Any, project_id: Any, program: Any
) -> BuildRecord:
    """Compile a project's sketch for its board, as :func:`build_bus_scan` does its own.

    The manifest gives the sketch by name: one of the folders of
    ``project_sketches`` beside this module. It does not say which bytes that is;
    the record does, in ``source_files``.

    Args:
        firmware: the manifest's ``firmware`` block, as it is in the file.
        board_id: one of those the sketch is for.
        work_folder: the folder every path is under, on drive A.
        project_id: the manifest's ``id``.
        program: the full path of ``arduino-cli.exe``.

    Raises:
        What :func:`build_bus_scan` raises, for the same reasons.
    """
    plan = plan_build(firmware, board_id, work_folder, project_id)
    return _run(plan, _project_sketch(firmware, plan.board_id), program)


def _bus_scan_sketch(plan: BuildPlan) -> Path:
    """The folder of the test sketch for a board :func:`.build_plan.plan_bus_scan` accepted."""
    return _TEST_SKETCHES / BUS_SCAN_SKETCHES[plan.board_id]


def _project_sketch(firmware: Mapping[str, Any], board_id: str) -> Path:
    """The folder of the sketch a manifest names, which this package must carry.

    The sketch must be for the board. Both are ones :func:`.build_plan.plan_build` has
    accepted.
    """
    for key, why in (
        ("source", "nothing here fetches one. The sketch is one this package carries"),
        ("secrets", "nothing here gives a build one"),
    ):
        if firmware.get(key, "left out") is not None:
            raise BuildPlanRefused(f"firmware.{key}", f"must be null: {why}")
    sketch = firmware["sketch"]
    if sketch not in _PROJECT_SKETCHES:
        raise BuildPlanRefused(
            "firmware.sketch",
            f"{_shown(sketch)} is not a sketch this package carries: "
            f"{', '.join(_PROJECT_SKETCHES)}",
        )
    boards = _PROJECT_SKETCHES[sketch]
    if board_id not in boards:
        raise BuildPlanRefused(
            "board_id", f"{sketch} is for {' and '.join(boards)}, not for {board_id}"
        )
    return Path(__file__).parent / "project_sketches" / sketch


def checked_flash_command(
    board_id: Any, port: Any, binary_path: Any, work_folder: Any, project_id: Any
) -> Tuple[List[str], Dict[str, str]]:
    """The bus scan's upload call, and a build record's reference to its program.

    Takes what :func:`.build_plan.flash_command` takes, and also compares the
    files with the record :func:`build_bus_scan` left. That says what they are
    now. Nothing keeps them so until the upload. Nothing is run or written.

    Raises:
        BuildPlanRefused: for an input that fails its check, when there is no
            finished build for this board, when this package's sketch is not what
            was built, when a file of the build, or another file an upload uses,
            is not what it was at the build, and when something is where files
            can be taken from instead of the installed core's own.
        OSError: when a file cannot be read.
    """
    arguments = flash_command(board_id, port, binary_path, work_folder, project_id)
    if project_id != BUS_SCAN_PROJECT_ID:
        raise BuildPlanRefused(
            "project_id",
            f"{project_id!r} is not {BUS_SCAN_PROJECT_ID!r}. The call for a project's sketch "
            "needs the project's manifest and the kept result of its bus scan",
        )
    plan = plan_bus_scan(board_id, work_folder)
    return arguments, _check_build(plan, _bus_scan_sketch(plan))


def checked_project_flash_command(
    manifest: bytes, bus_scan: bytes, board_id: Any, port: Any, binary_path: Any, work_folder: Any
) -> Tuple[List[str], Dict[str, str]]:
    """What :func:`checked_flash_command` gives, for a project whose bus scan passed.

    The first two are the bytes of files. So the manifest that is planned from is
    the one the scan's result is compared with.

    Args:
        manifest: the project's manifest.
        bus_scan: what ``bus-scan-check --save`` wrote for this project.

    Raises:
        BuildPlanRefused: for what :func:`checked_flash_command` refuses in the other
            inputs and in the build, for a manifest :func:`build_project` would
            refuse, and for a scan's result :func:`.bus_scan_result.check_passed`
            refuses.
        OSError: when a file cannot be read.
    """
    try:
        document = json.loads(manifest)
    except (ValueError, RecursionError):
        document = None
    if not isinstance(document, dict):
        raise BuildPlanRefused("manifest", "is not a JSON object")
    firmware, project_id = document.get("firmware"), document.get("id")
    arguments = flash_command(board_id, port, binary_path, work_folder, project_id)
    plan = plan_build(firmware, board_id, work_folder, project_id)
    _check_supported(plan)
    sketch = _project_sketch(firmware, plan.board_id)
    check_passed(bus_scan, plan.project_id, manifest)
    return arguments, _check_build(plan, sketch)


def _check_program(program: Any) -> str:
    field = "arduino_cli"
    path = str(program)
    if not os.path.isabs(path) or os.path.basename(path).lower() != PROGRAM_FILE:
        raise BuildPlanRefused(field, f"{path!r} is not the full path of an {PROGRAM_FILE}")
    if not os.path.isfile(path):
        raise BuildPlanRefused(field, f"{path!r} is not a file")
    return path


def _links_in(folder: str) -> Iterator[str]:
    """Every junction and symbolic link below a folder, without following any.

    A junction is not a symbolic link to Python, and ``os.walk`` goes into one
    before Python 3.12, so this reads the tag Windows keeps on both.
    """
    folders = [folder] if os.path.isdir(folder) else []
    while folders:
        with os.scandir(folders.pop()) as entries:
            for entry in entries:
                tag = getattr(entry.stat(follow_symlinks=False), "st_reparse_tag", 0)
                if entry.is_symlink() or tag == _JUNCTION_TAG:
                    yield entry.path
                elif entry.is_dir(follow_symlinks=False):
                    folders.append(entry.path)


def _directories(plan: BuildPlan) -> Dict[str, str]:
    """The folders the plan's configuration file names."""
    return yaml.safe_load(plan.config_text)["directories"]


def _refuse_links(plan: BuildPlan) -> None:
    """Refuse a folder that leads anywhere but where it says, or has a link in it.

    The planner checked the drive as text. A junction, a symbolic link or a
    ``subst`` drive passes that check and can still lead to drive C. A path that
    is its own real path is on the drive it names, so the drive rule holds for it.
    What is below it can still lead away, so each folder is searched as well.
    """
    directories = _directories(plan)
    # Every path a build or an upload uses is in one of these three.
    folders = [
        os.path.dirname(plan.config_path),
        directories["downloads"],
        directories["data"],
    ]
    for path in folders:
        real = os.path.realpath(path)
        if os.path.normcase(real) != os.path.normcase(path):
            raise BuildPlanRefused("work_folder", f"{path} leads to {real}")
    if not os.path.isdir(plan.work_folder):
        raise BuildPlanRefused("work_folder", f"{plan.work_folder} is not a folder")
    for folder in folders:
        for link in _links_in(folder):
            raise BuildPlanRefused("work_folder", f"{link} leads to {os.path.realpath(link)}")


def _environment(plan: BuildPlan) -> Dict[str, str]:
    """Every variable the program gets: the plan's, and what Windows itself needs.

    Nothing else is passed on. That drops ``ARDUINO_*``, as the plan asks, and
    also the variables compilers read, such as ``CPATH``.
    """
    root = os.environ.get("SystemRoot", "C:\\Windows")
    system = f"{root}\\System32"
    environment = {
        "SystemRoot": root,
        "ComSpec": f"{system}\\cmd.exe",
        "PATH": f"{system};{root};{system}\\WindowsPowerShell\\v1.0",
    }
    environment.update(plan.environment)
    return environment


def _answer(program: str, words: Sequence[str], plan: BuildPlan, env: Mapping[str, str]) -> Any:
    """What ``arduino-cli`` answers to a question, read as JSON."""
    call = [program, *words, "--config-file", plan.config_path, "--json"]
    done = subprocess.run(
        call,
        env=dict(env),
        cwd=os.path.dirname(plan.config_path),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    )
    asked = f"arduino-cli {' '.join(words)}"
    if done.returncode != 0:
        said = done.stderr.decode("utf-8", errors="replace").strip()
        raise BuildFailed(f"{asked} ended with {done.returncode}: {said[-500:]}")
    try:
        answer = json.loads(done.stdout)
    except ValueError:
        answer = None
    if not isinstance(answer, dict):
        raise BuildFailed(f"{asked} did not answer with a JSON object")
    return answer


def _core_folder(plan: BuildPlan) -> str:
    """The folder of the core the plan pins, when it is installed."""
    core = plan.pins[0]
    vendor, architecture = core.name.split(":")
    return os.path.join(
        _directories(plan)["data"], "packages", vendor, "hardware", architecture, core.version
    )


def _refuse_overrides(plan: BuildPlan) -> None:
    """Refuse anything where files can be taken from instead of the installed core's.

    ``arduino-cli`` 1.4.1 also looks in the user folder, beside the core, and for a
    ``platform.txt`` in the packages folder, whose settings override those of every
    core. "core list" can go on giving the installed core's version with any of them
    there. Not all of it would be used (an older core is not), but nothing belongs
    there, so all of it is refused.
    """
    directories = _directories(plan)
    core = _core_folder(plan)
    paths = [os.path.join(directories["data"], "packages", "platform.txt")]
    for folder in (directories["user"], os.path.dirname(core)):
        if os.path.isdir(folder):
            paths += [os.path.join(folder, name) for name in sorted(os.listdir(folder))]
    for path in paths:
        if path != core and os.path.exists(path):
            raise BuildPlanRefused(
                "installed",
                f"{path} is not in the plan, and arduino-cli may use it in place of the "
                "installed core's own files. Move it away",
            )


def _check_supported(plan: BuildPlan) -> None:
    """Refuse a plan for anything :data:`_CORE_FILES_SENT` is not right for."""
    core, *libraries = plan.pins
    if libraries:
        raise BuildPlanRefused("firmware.libraries", "nothing here builds with a library")
    known = "this tool knows what an upload sends only for"
    if core != BUS_SCAN_CORE:
        raise BuildPlanRefused(
            "firmware.core",
            f"{known} {BUS_SCAN_CORE.name} {BUS_SCAN_CORE.version}, "
            f"not for {core.name} {core.version}",
        )
    if plan.board_id not in _CORE_FILES_SENT:
        raise BuildPlanRefused(
            "board_id",
            f"{known} {' and '.join(_CORE_FILES_SENT)}, not for {plan.board_id}",
        )


def _not_installed(plan: BuildPlan, found: str) -> BuildPlanRefused:
    core = plan.pins[0]
    return BuildPlanRefused(
        "installed",
        f"the plan needs {core.name} {core.version} and nothing else, and "
        f"{_directories(plan)['data']} has {found}. This tool installs nothing",
    )


def _check_installed(plan: BuildPlan, answer: Mapping[str, Any]) -> Pin:
    """The installed core, when it is exactly what the plan pins."""
    core = plan.pins[0]
    platforms = answer.get("platforms") or []
    if not isinstance(platforms, list) or not all(isinstance(one, dict) for one in platforms):
        raise BuildFailed("arduino-cli core list did not answer with a list of platforms")
    found = [f"{one.get('id')} {one.get('installed_version')}" for one in platforms]
    if found != [f"{core.name} {core.version}"]:
        raise _not_installed(plan, ", ".join(found) or "no core")
    _refuse_overrides(plan)
    return core


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _file(folder: str, path: str) -> FileHash:
    relative = os.path.relpath(path, folder).replace(os.sep, "/")
    return FileHash(relative, os.path.getsize(path), _sha256(path))


def _files(folder: str) -> Tuple[FileHash, ...]:
    """Every file under a folder, in the order of its path."""
    found = [
        _file(folder, os.path.join(parent, name))
        for parent, _, names in os.walk(folder)
        for name in names
    ]
    return tuple(sorted(found, key=lambda entry: entry.path))


def _upload_paths(plan: BuildPlan) -> Tuple[str, ...]:
    """The files an upload uses that are not in the output folder.

    First the configuration file. ``arduino-cli`` 1.4.1 takes one that is missing
    for an empty one, and then uses its own folders on drive C. The others are
    the core's (:data:`_CORE_FILES_SENT`), and are sent along with three files of
    the build.
    """
    core = _core_folder(plan)
    sent = _CORE_FILES_SENT[plan.board_id]
    return (plan.config_path, *(os.path.join(core, *path.split("/")) for path in sent))


def _recorded(record: Mapping[str, Any], key: str) -> Dict[str, FileHash]:
    """The files a record lists, by path. A list that cannot be read has none."""
    try:
        files = [FileHash(one["path"], one["size"], one["sha256"]) for one in record[key]]
    except (KeyError, TypeError):
        return {}
    if not all(isinstance(entry.path, str) for entry in files):
        return {}
    return {entry.path: entry for entry in files}


def _check_build(plan: BuildPlan, sketch: Path) -> Dict[str, str]:
    """A build record's reference to the program the last build made from ``sketch``.

    Every file must be what the record says it was. No path comes from the record.
    It only says what each file should be.
    """
    program = sketch.name + _BINARY_SUFFIX
    project = os.path.dirname(plan.config_path)
    lock = os.path.join(project, _LOCK_NAME)
    record_path = os.path.join(project, RECORD_NAME)
    _refuse_links(plan)
    if os.path.exists(lock):
        raise _locked(lock)

    def refusal(what: str) -> BuildPlanRefused:
        return BuildPlanRefused("build_record", f"{what}. Build again")

    try:
        with open(record_path, "rb") as stream:
            record = json.loads(stream.read())
    except FileNotFoundError:
        raise refusal(f"{record_path} is missing, so nothing says what was built")
    except (ValueError, RecursionError):
        record = None
    unreadable = refusal(f"{record_path} is not a build record this version can read")
    if not isinstance(record, dict) or record.get("format") != RECORD_FORMAT:
        raise unreadable
    built_from, noted, recorded = (
        _recorded(record, key) for key in ("source_files", "upload_files", "output_files")
    )
    # A finished build leaves none of these lists empty.
    if not (built_from and noted and recorded):
        raise unreadable
    core = plan.pins[0]
    # The record has the folder as it was typed, and Windows takes it in either case.
    built = {**record, "output_folder": str(record.get("output_folder")).lower()}
    for key, planned in (
        ("project_id", plan.project_id),
        ("board_id", plan.board_id),
        ("core", {"name": core.name, "version": core.version}),
        ("output_folder", plan.output_folder.lower()),
    ):
        if built.get(key) != planned:
            raise refusal(
                f"{record_path} is about another build: its {key} is {_shown(record.get(key))}"
            )
    if built_from != {file.path: file for file in _files(str(sketch))}:
        # The next build is refused as well while the older copy is there.
        source = os.path.join(plan.source_folder, sketch.name)
        raise BuildPlanRefused(
            "build_record",
            f"this package's {sketch.name} has changed since the build. Build again once "
            f"{source} is moved away",
        )

    def unchanged(path: str, field: str, remedy: str) -> FileHash:
        if not os.path.isfile(path):
            raise BuildPlanRefused(field, f"{path} is missing. {remedy}")
        entry = _file(plan.work_folder, path)
        if entry != noted.get(entry.path):
            raise BuildPlanRefused(field, f"{path} has changed since the build. {remedy}")
        return entry

    config_path, *core_paths = _upload_paths(plan)
    unchanged(config_path, "build_record", "Build again")
    # A new build would record the changed file as the right one.
    sent = [unchanged(path, "installed", "Install the core again") for path in core_paths]
    _refuse_overrides(plan)

    expected = dict(recorded)
    # A finished upload leaves a copy of each file it sent, for the next to compare with.
    for entry in (*recorded.values(), *sent):
        stem, suffix = os.path.splitext(os.path.basename(entry.path))
        copy = f"{stem}_flashed{suffix}"
        expected.setdefault(copy, replace(entry, path=copy))
    found = {entry.path: entry for entry in _files(plan.output_folder)}
    for name in sorted({program, *recorded, *found}):
        if name not in found:
            what = "is missing"
        elif found[name] == expected.get(name):
            continue
        else:
            what = "has changed since the build" if name in recorded else "is not from the build"
        path = os.path.normpath(os.path.join(plan.output_folder, name))
        raise refusal(f"{path} {what}")
    # To find the program, arduino-cli reads the names of folders there as well.
    for parent, folders, names in os.walk(plan.output_folder):
        if not folders and not names:
            raise refusal(f"{parent} is not from the build")
    return {"kind": "firmware", "id": program, "sha256": found[program].sha256}


def _locked(lock: str) -> BuildPlanRefused:
    return BuildPlanRefused(
        "work_folder",
        f"{lock} exists: another build is running here, or one was cut off. "
        "If none is running, delete that folder",
    )


def _empty(folder: str) -> None:
    if os.path.isdir(folder):
        shutil.rmtree(folder)
    os.makedirs(folder)


def _output(log_path: str) -> str:
    """Where a compile's output is and what it says, for one who cannot open the file.

    The first error is the one to read, and what stopped the build is at the end. So a
    long output loses its middle.
    """
    try:
        text = Path(log_path).read_text(encoding="utf-8", errors="replace")
    except OSError as error:
        return f"Its output is in {log_path}, which could not be read: {error}"
    said = _COLOUR.sub("", text).strip()
    if not said:
        return f"Its output is in {log_path}, which is empty"
    if len(said) > 2 * _LOG_PART:
        # Without the line that each cut goes through.
        start = said[:_LOG_PART].rsplit("\n", 1)[0]
        end = said[-_LOG_PART:].split("\n", 1)[-1]
        left_out = len(said) - len(start) - len(end)
        said = f"{start}\n[characters left out: {left_out}]\n{end}"
    return f"Its output is in {log_path}:\n{said}"


def _run(plan: BuildPlan, sketch: Path, program: Any) -> BuildRecord:
    _check_supported(plan)
    program = _check_program(program)
    project = os.path.dirname(plan.config_path)
    record_path = os.path.join(project, RECORD_NAME)
    log_path = os.path.join(project, LOG_NAME)
    lock = os.path.join(project, _LOCK_NAME)
    # SOURCE_DATE_EPOCH is the one variable that is not a folder.
    homes = [value for name, value in plan.environment if name != "SOURCE_DATE_EPOCH"]
    source = os.path.join(plan.source_folder, sketch.name)
    copy = os.path.join(plan.copy_folder, sketch.name)
    build = plan.compile_arguments[plan.compile_arguments.index("--build-path") + 1]
    _refuse_links(plan)
    # arduino-cli makes this folder when it is missing, and every project shares it.
    if not os.path.isdir(_directories(plan)["data"]):
        raise _not_installed(plan, "no core")

    os.makedirs(project, exist_ok=True)
    try:
        os.mkdir(lock)
    except FileExistsError:
        raise _locked(lock)
    try:
        for folder in homes:
            os.makedirs(folder, exist_ok=True)
        config = yaml.safe_load(plan.config_text)
        config["network"] = {"proxy": BLOCKED_PROXY}
        with open(plan.config_path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(yaml.safe_dump(config, default_flow_style=False, sort_keys=True))
        environment = _environment(plan)
        version = str(_answer(program, ["version"], plan, environment).get("VersionString"))
        core = _check_installed(plan, _answer(program, ["core", "list"], plan, environment))

        if not os.path.isdir(source):
            shutil.copytree(str(sketch), source)
        if _files(source) != _files(str(sketch)):
            raise BuildPlanRefused(
                "source",
                f"{source} is not the sketch this package carries: it was changed there, or an "
                "update of this package changed the sketch. Move it away, and the next build "
                "puts the package's own there",
            )

        upload_files = tuple(_file(plan.work_folder, path) for path in _upload_paths(plan))
        # The record goes first, so that none is left beside files it is not about.
        if os.path.exists(record_path):
            os.remove(record_path)
        for folder in (build, plan.output_folder, plan.copy_folder):
            _empty(folder)
        shutil.copytree(source, copy)
        source_files = _files(copy)
        arguments = (program,) + plan.compile_arguments[1:]
        with open(log_path, "wb") as log:
            code = subprocess.run(
                list(arguments),
                env=environment,
                cwd=project,
                stdin=subprocess.DEVNULL,
                stdout=log,
                stderr=subprocess.STDOUT,
            ).returncode
        if code != 0:
            raise BuildFailed(f"the compile ended with {code}. {_output(log_path)}")
        output_files = _files(plan.output_folder)
        binary = sketch.name + _BINARY_SUFFIX
        if binary not in [entry.path for entry in output_files]:
            raise BuildFailed(
                f"the compile ended with 0 and left no {binary} in {plan.output_folder}"
            )

        notes = _NOTES
        if version != TRIED_VERSION:
            notes += (f"arduino-cli {version} was used. Only {TRIED_VERSION} has been tried.",)
        record = BuildRecord(
            plan=plan,
            arguments=arguments,
            run_in=project,
            program_version=version,
            program_sha256=_sha256(program),
            core=core,
            environment=environment,
            source_files=source_files,
            output_files=output_files,
            upload_files=upload_files,
            log_path=log_path,
            notes=notes,
        )
        # Under its own name only when it is whole.
        unfinished = record_path + ".part"
        with open(unfinished, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(json.dumps(record.as_dict(), indent=2) + "\n")
        os.replace(unfinished, record_path)
        return record
    finally:
        # When it cannot be removed, how the build ended is still what the caller has to
        # know. The next build is refused then, and names the folder.
        with contextlib.suppress(OSError):
            os.rmdir(lock)
