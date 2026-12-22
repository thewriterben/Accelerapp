"""
Firmware build: run one planned ``arduino-cli`` compile and record what it made.

:mod:`.build_plan` says what a build would be given and runs nothing. This module
follows such a plan: it checks, compiles and hashes. It never installs a core,
never flashes a board, and blocks ``arduino-cli``'s own downloads.

:func:`build_bus_scan` is the one build there is today, the bus scan test sketch
this package carries. ``docs/FIRMWARE_BUILD_PLAN.md``, "Running a build", says
what is checked, what is deleted and what is not checked.
"""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import stat
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterator, List, Mapping, Sequence, Tuple

import yaml

from .build_plan import (
    BUS_SCAN_SKETCH,
    PROGRAM,
    BuildPlan,
    BuildPlanRefused,
    Pin,
    plan_bus_scan,
)

#: The only file name accepted for the program. A ``.cmd`` or ``.bat`` file would
#: be started through the command interpreter, which reads its arguments again.
PROGRAM_FILE = PROGRAM + ".exe"
#: The version the trial of 2026-12-21 ran. Another one is used, and noted.
TRIED_VERSION = "1.4.1"
#: Where ``arduino-cli`` is told to find its proxy: a port nothing listens on, so
#: a download fails. It ignores HTTP_PROXY and HTTPS_PROXY.
BLOCKED_PROXY = "http://127.0.0.1:9"

RECORD_NAME = "build-record.json"
LOG_NAME = "compile.log"
_LOCK_NAME = "building"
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
    log_path: str
    notes: Tuple[str, ...]

    def as_dict(self) -> Dict[str, Any]:
        """The record as plain data, ready for JSON."""
        return {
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
            "log_path": self.log_path,
            "notes": list(self.notes),
        }


def build_bus_scan(board_id: Any, work_folder: Any, program: Any) -> BuildRecord:
    """Compile the bus scan test sketch for one board.

    The core must already be installed in the plan's data folder. The project's
    ``copy``, ``build`` and ``out`` folders are emptied first, so a build for one
    board replaces the build for the other.

    Args:
        board_id: one of :data:`.build_plan.BUS_SCAN_BOARD_IDS`.
        work_folder: the folder every path is under, on drive A.
        program: the full path of ``arduino-cli.exe``.

    Raises:
        BuildPlanRefused: for an input, a folder or an installed core that fails
            its check. An earlier build's record and output files are still there.
        BuildFailed: when ``arduino-cli`` fails or leaves no file.
        OSError: when a file cannot be read, written or deleted.
    """
    sketch = Path(__file__).parent / "test_sketches" / BUS_SCAN_SKETCH
    return _run(plan_bus_scan(board_id, work_folder), sketch, program)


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


def _refuse_links(plan: BuildPlan, folders: Sequence[str]) -> None:
    """Refuse a folder that leads anywhere but where it says, or has a link in it.

    The planner checked the drive as text. A junction, a symbolic link or a
    ``subst`` drive passes that check and can still lead to drive C. A path that
    is its own real path is on the drive it names, so the drive rule holds for it.
    What is below it can still lead away, so each folder is searched as well.
    """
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


def _check_installed(plan: BuildPlan, user_folder: str, answer: Mapping[str, Any]) -> Pin:
    """The installed core, when it is exactly what the plan pins."""
    field = "installed"
    if len(plan.pins) != 1 or plan.pins[0].kind != "core":
        raise BuildPlanRefused("pins", "this tool builds with one core and no library")
    # A core or library put here by hand is used in place of the installed one,
    # and "core list" goes on giving the installed one's version.
    if os.path.isdir(user_folder) and os.listdir(user_folder):
        raise BuildPlanRefused(
            field, f"{user_folder} is not empty, and what is in it is not in the plan"
        )
    core = plan.pins[0]
    platforms = answer.get("platforms") or []
    if not isinstance(platforms, list) or not all(isinstance(one, dict) for one in platforms):
        raise BuildFailed("arduino-cli core list did not answer with a list of platforms")
    found = [f"{one.get('id')} {one.get('installed_version')}" for one in platforms]
    if found != [f"{core.name} {core.version}"]:
        raise BuildPlanRefused(
            field,
            f"the plan needs {core.name} {core.version} and nothing else, and the data folder "
            f"has {', '.join(found) or 'no core'}. This tool installs nothing",
        )
    return core


def _sha256(path: str) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as stream:
        for block in iter(lambda: stream.read(1 << 20), b""):
            digest.update(block)
    return digest.hexdigest()


def _files(folder: str) -> Tuple[FileHash, ...]:
    """Every file under a folder, in the order of its path."""
    found: List[FileHash] = []
    for parent, _, names in os.walk(folder):
        for name in names:
            path = os.path.join(parent, name)
            relative = os.path.relpath(path, folder).replace(os.sep, "/")
            found.append(FileHash(relative, os.path.getsize(path), _sha256(path)))
    return tuple(sorted(found, key=lambda entry: entry.path))


def _empty(folder: str) -> None:
    if os.path.isdir(folder):
        shutil.rmtree(folder)
    os.makedirs(folder)


def _run(plan: BuildPlan, sketch: Path, program: Any) -> BuildRecord:
    program = _check_program(program)
    project = os.path.dirname(plan.config_path)
    record_path = os.path.join(project, RECORD_NAME)
    log_path = os.path.join(project, LOG_NAME)
    lock = os.path.join(project, _LOCK_NAME)
    config = yaml.safe_load(plan.config_text)
    directories = config["directories"]
    # SOURCE_DATE_EPOCH is the one variable that is not a folder.
    homes = [value for name, value in plan.environment if name != "SOURCE_DATE_EPOCH"]
    source = os.path.join(plan.source_folder, sketch.name)
    copy = os.path.join(plan.copy_folder, sketch.name)
    build = plan.compile_arguments[plan.compile_arguments.index("--build-path") + 1]
    # Every path used is in one of these two.
    _refuse_links(plan, [project, directories["downloads"]])

    os.makedirs(project, exist_ok=True)
    try:
        os.mkdir(lock)
    except FileExistsError:
        raise BuildPlanRefused(
            "work_folder",
            f"{lock} exists: another build is running here, or one was cut off. "
            "If none is running, delete that folder",
        )
    try:
        for folder in homes:
            os.makedirs(folder, exist_ok=True)
        config["network"] = {"proxy": BLOCKED_PROXY}
        with open(plan.config_path, "w", encoding="utf-8", newline="\n") as stream:
            stream.write(yaml.safe_dump(config, default_flow_style=False, sort_keys=True))
        environment = _environment(plan)
        version = str(_answer(program, ["version"], plan, environment).get("VersionString"))
        core = _check_installed(
            plan,
            directories["user"],
            _answer(program, ["core", "list"], plan, environment),
        )

        if not os.path.isdir(source):
            shutil.copytree(str(sketch), source)
        if _files(source) != _files(str(sketch)):
            raise BuildPlanRefused(
                "source",
                f"{source} is not the sketch this package carries. Move it away, and the next "
                "build puts the package's own there",
            )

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
            raise BuildFailed(f"the compile ended with {code}. Its output is in {log_path}")
        output_files = _files(plan.output_folder)
        if not output_files:
            raise BuildFailed(f"the compile ended with 0 and left nothing in {plan.output_folder}")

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
        os.rmdir(lock)
