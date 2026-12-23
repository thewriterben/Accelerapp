"""
Tests for the firmware build runner (docs/FIRMWARE_BUILD_PLAN.md, "Running a build").

No test runs ``arduino-cli``: a stand-in takes the place of ``subprocess.run`` and
does what the program was seen to do. The planner writes Windows paths, so the plan
is moved to the test's own folder, which also lets these run on Linux.
"""

import dataclasses
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from click.testing import CliRunner

from accelerapp.cli import main
from accelerapp.firmware import build_run
from accelerapp.firmware.build_plan import (
    BUS_SCAN_BOARD_IDS,
    BUS_SCAN_CORE,
    BuildPlanRefused,
    Pin,
    display_lines,
    flash_command,
    plan_build,
    plan_bus_scan,
)
from accelerapp.firmware.build_run import (
    BuildFailed,
    build_bus_scan,
    build_project,
    checked_flash_command,
    checked_project_flash_command,
)
from accelerapp.firmware.bus_scan_result import FORMAT

from .test_firmware_bus_scan import DISPLAY, FIXTURES, SENSOR, scan
from .test_firmware_bus_scan_result import RECORD_ID, RECORD_SHA256
from .test_firmware_bus_scan_result import run as check_scan

BOARD = BUS_SCAN_BOARD_IDS[0]
SKETCH = "bus_scan_qtpy_esp32s3"
PACKAGE_SKETCH = Path(build_run.__file__).parent / "test_sketches" / SKETCH
#: The module on the XIAO Robot Board, which has a sketch of its own.
XIAO = "esp32:esp32:XIAO_ESP32S3_Plus"
SKETCHES = {**dict.fromkeys(BUS_SCAN_BOARD_IDS, SKETCH), XIAO: "bus_scan_xiao_robot_board"}
#: The bus scan's own folder, the folder its core is installed in, and the files of
#: the core that an upload sends: all by their path under the work folder.
PROJECT = "projects/bus-scan"
DATA = "core/esp32-esp32-4.0.0"
CORES = f"{DATA}/packages/esp32/hardware/esp32"
CORE = f"{CORES}/4.0.0"
BOOT_APP = f"{CORE}/tools/partitions/boot_app0.bin"
TINYUF2 = {
    board: f"{CORE}/variants/{board.split(':')[2]}/tinyuf2.bin"
    for board in BUS_SCAN_BOARD_IDS
    if board != XIAO
}
SENT = {**{board: [BOOT_APP, path] for board, path in TINYUF2.items()}, XIAO: [BOOT_APP]}
#: Things put where ``arduino-cli`` can take files from instead of the core's own.
OVERRIDES = [
    f"{PROJECT}/user/hardware",
    f"{PROJECT}/user/notes.txt",
    f"{CORES}/4.0.1",
    f"{CORES}/3.9.9",
    f"{CORES}/boards.txt",
    f"{DATA}/packages/platform.txt",
]
#: What the plan calls the output folder. The planner takes a Windows path only.
OUT = "A:\\w\\projects\\bus-scan\\out"
#: The copies a finished upload leaves in the output folder, and the file each is
#: of. The names are those ``tools/flasher.py`` of the ESP32 core 4.0.0 makes.
FLASHED = {
    f"{SKETCH}.ino_flashed.bin": f"{PROJECT}/out/{SKETCH}.ino.bin",
    f"{SKETCH}.ino.bootloader_flashed.bin": f"{PROJECT}/out/{SKETCH}.ino.bootloader.bin",
    f"{SKETCH}.ino.partitions_flashed.bin": f"{PROJECT}/out/{SKETCH}.ino.partitions.bin",
    "boot_app0_flashed.bin": BOOT_APP,
    "tinyuf2_flashed.bin": TINYUF2[BOARD],
}


class FakeCli:
    """Stands in for ``subprocess.run``, and keeps what it was called with."""

    def __init__(self):
        self.calls = []
        self.version = {"VersionString": "1.4.1"}
        self.platforms = [{"id": "esp32:esp32", "installed_version": "4.0.0"}]
        self.question_code = 0
        self.compile_code = 0
        self.printed = b"Sketch uses some bytes\n"
        self.outputs = {f"{SKETCH}.ino.bin": b"program", f"{SKETCH}.ino.elf": b"symbols"}
        self.core_files = {path: board.encode() for board, path in TINYUF2.items()}
        self.core_files[BOOT_APP] = b"boot"
        self.during_compile = lambda: None

    def words(self):
        return [call.arguments[1] for call in self.calls]

    def __call__(self, arguments, env, cwd, stdin, stdout, stderr=None):
        assert isinstance(arguments, list)
        assert stdin == subprocess.DEVNULL
        self.calls.append(SimpleNamespace(arguments=arguments, env=env, cwd=cwd))
        if arguments[1] == "compile":
            self.during_compile()
            stdout.write(self.printed)
            if self.compile_code == 0:
                folder = Path(arguments[arguments.index("--output-dir") + 1])
                for name, content in self.outputs.items():
                    (folder / name).write_bytes(content)
            return SimpleNamespace(returncode=self.compile_code)
        if arguments[1] == "core":
            # The core's own files, which would be here if the core were installed.
            work = Path(cwd).parents[1]
            for path, content in self.core_files.items():
                (work / path).parent.mkdir(parents=True, exist_ok=True)
                (work / path).write_bytes(content)
        answer = self.version if arguments[1] == "version" else {"platforms": self.platforms}
        text = answer if isinstance(answer, bytes) else json.dumps(answer).encode()
        return SimpleNamespace(returncode=self.question_code, stdout=text, stderr=b"went wrong")


def moved(value, base):
    """A plan's value with ``A:\\w`` replaced by a folder that exists here."""
    if isinstance(value, str):
        if not value.startswith("A:\\w"):
            return value
        return base + value[len("A:\\w") :].replace("\\", os.sep)
    if isinstance(value, dict):
        return {key: moved(entry, base) for key, entry in value.items()}
    if isinstance(value, (list, tuple)):
        return type(value)(moved(entry, base) for entry in value)
    return value


def plan_in(base, board=BOARD):
    return plan_moved(plan_bus_scan(board, "A:\\w"), base)


def plan_moved(plan, base):
    changes = {
        field.name: moved(getattr(plan, field.name), base)
        for field in dataclasses.fields(plan)
        if field.name not in ("config_text", "pins")
    }
    changes["config_text"] = yaml.safe_dump(moved(yaml.safe_load(plan.config_text), base))
    return dataclasses.replace(plan, **changes)


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A work folder, a stand-in program, and calls that use them."""
    base = tmp_path.resolve() / "w"
    (base / DATA).mkdir(parents=True)
    program = tmp_path.resolve() / "arduino-cli.exe"
    program.write_bytes(b"the program")
    cli = FakeCli()
    monkeypatch.setattr(build_run.subprocess, "run", cli)

    def place(folder):
        return str(base) if folder == "A:\\w" else folder

    def plan(board, folder):
        return plan_in(place(folder), board)

    def flash(board=BOARD, port="COM3", binary_path=OUT, project_id="bus-scan"):
        return checked_flash_command(board, port, binary_path, "A:\\w", project_id)

    def project_plan(block, board, folder, project_id):
        return plan_moved(plan_build(block, board, "A:\\w", project_id), place(folder))

    monkeypatch.setattr(build_run, "plan_bus_scan", plan)
    monkeypatch.setattr(build_run, "plan_build", project_plan)
    project = base / "projects" / "bus-scan"
    return SimpleNamespace(
        base=base,
        project=project,
        program=program,
        cli=cli,
        build=lambda board=BOARD: build_bus_scan(board, str(base), str(program)),
        flash=flash,
        record=project / "build-record.json",
        output=project / "out",
        source=project / "source" / SKETCH,
    )


def everything(folder):
    """What is in a folder: the bytes of each file, and nothing for each folder."""
    return {path: path.read_bytes() if path.is_file() else None for path in folder.rglob("*")}


def untouched(bench):
    """Whether the work folder has what the bench put there, the core's folder, and no more."""
    return set(everything(bench.base)) == {bench.base / "core", bench.base / DATA}


def put(path):
    """Make an empty file when the name ends in .txt, and an empty folder otherwise."""
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.suffix == ".txt":
        path.write_bytes(b"")
    else:
        path.mkdir()
    return path


def package_copy(bench, sketch):
    """A copy of a sketch folder of the package, for a test to change."""
    return Path(shutil.copytree(sketch, bench.base.parent / "package" / sketch.name))


#: What another version of the package can have done to a file of a sketch.
CHANGES = {
    "changed": lambda path: path.write_bytes(path.read_bytes() + b"\n"),
    "added": lambda path: path.with_name("more.h").write_bytes(b""),
    "missing": lambda path: path.unlink(),
}


def link_folder(link, target):
    """A junction on Windows, which needs no special right, and a symlink elsewhere."""
    if sys.platform == "win32":
        import _winapi

        _winapi.CreateJunction(str(target), str(link))
    else:
        link.symlink_to(target, target_is_directory=True)


class TestBuild:
    def test_the_compile_call_is_the_plans_with_the_programs_full_path(self, bench):
        bench.build()
        planned = plan_in(str(bench.base)).compile_arguments
        assert bench.cli.calls[-1].arguments == [str(bench.program), *planned[1:]]
        assert bench.cli.words() == ["version", "core", "compile"]

    def test_every_call_names_the_configuration_file_and_runs_in_the_project(self, bench):
        bench.build()
        for call in bench.cli.calls:
            at = call.arguments.index("--config-file")
            assert call.arguments[at + 1] == str(bench.project / "arduino-cli.yaml")
            assert call.cwd == str(bench.project)

    def test_the_configuration_is_the_plans_with_downloads_blocked(self, bench):
        bench.build()
        written = yaml.safe_load((bench.project / "arduino-cli.yaml").read_text())
        assert written.pop("network") == {"proxy": "http://127.0.0.1:9"}
        assert written == yaml.safe_load(plan_in(str(bench.base)).config_text)

    @pytest.mark.parametrize("board", BUS_SCAN_BOARD_IDS)
    def test_every_path_in_a_plan_is_in_a_folder_searched_for_links(self, board):
        plan = plan_bus_scan(board, "A:\\w")
        config = yaml.safe_load(plan.config_text)
        call = [word for word in plan.compile_arguments if word.startswith("A:")]
        paths = [plan.config_path, plan.output_folder, plan.source_folder, plan.copy_folder]
        paths += [value for _, value in plan.environment if value.startswith("A:")]
        paths += [config["build_cache"]["path"], *config["directories"].values(), *call]
        for path in paths:
            assert path.startswith(
                (
                    "A:\\w\\projects\\bus-scan\\",
                    "A:\\w\\downloads",
                    "A:\\w\\core\\esp32-esp32-4.0.0",
                )
            )

    def test_only_named_variables_reach_the_program(self, bench, monkeypatch):
        for name in ("ARDUINO_DIRECTORIES_DATA", "arduino_config_file", "CPATH", "A_TOKEN"):
            monkeypatch.setenv(name, "C:\\elsewhere")
        bench.build()
        planned = dict(plan_in(str(bench.base)).environment)
        for call in bench.cli.calls:
            assert set(call.env) == set(planned) | {"SystemRoot", "ComSpec", "PATH"}
            assert {name: call.env[name] for name in planned} == planned
            assert "C:\\elsewhere" not in call.env.values()

    def test_the_folders_the_environment_names_exist_before_the_first_call(self, bench):
        seen = []
        real = bench.cli.__call__

        def look(arguments, env, **rest):
            seen.append([env[n] for n in ("TEMP", "APPDATA") if not os.path.isdir(env[n])])
            return real(arguments, env, **rest)

        build_run.subprocess.run = look
        bench.build()
        assert seen == [[], [], []]

    def test_what_is_compiled_is_a_copy_of_the_packages_sketch(self, bench):
        bench.build()
        name = f"{SKETCH}.ino"
        content = (PACKAGE_SKETCH / name).read_bytes()
        assert (bench.source / name).read_bytes() == content
        assert (bench.project / "copy" / SKETCH / name).read_bytes() == content

    def test_the_record(self, bench):
        record = bench.build().as_dict()
        assert record == json.loads(bench.record.read_text())
        assert record["format"] == "accelerapp-build-record/2"
        assert record["board_id"] == BOARD
        assert record["arduino_cli"] == {
            "path": str(bench.program),
            "version": "1.4.1",
            "sha256": hashlib.sha256(b"the program").hexdigest(),
        }
        assert record["core"] == {"name": "esp32:esp32", "version": "4.0.0"}
        assert record["run_in"] == str(bench.project)
        assert record["output_files"] == [
            {
                "path": f"{SKETCH}.ino.{kind}",
                "size": len(content),
                "sha256": hashlib.sha256(content).hexdigest(),
            }
            for kind, content in (("bin", b"program"), ("elf", b"symbols"))
        ]
        config = (bench.project / "arduino-cli.yaml").read_bytes()
        assert record["upload_files"] == [
            {"path": path, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}
            for path, content in (
                (f"{PROJECT}/arduino-cli.yaml", config),
                (BOOT_APP, b"boot"),
                (TINYUF2[BOARD], BOARD.encode()),
            )
        ]
        assert [entry["path"] for entry in record["source_files"]] == [f"{SKETCH}.ino"]
        assert Path(record["log_path"]).read_bytes() == b"Sketch uses some bytes\n"

    def test_the_record_says_what_was_not_checked(self, bench):
        notes = " ".join(bench.build().notes)
        assert "The programs the core starts were not." in notes
        assert "files were not checked" in notes
        assert "drive C" in notes
        assert "has been tried" not in notes

    def test_another_arduino_cli_version_is_used_and_noted(self, bench):
        bench.cli.version = {"VersionString": "1.5.0"}
        record = bench.build()
        assert record.program_version == "1.5.0"
        assert record.notes[-1] == "arduino-cli 1.5.0 was used. Only 1.4.1 has been tried."


class TestSecondBuild:
    def test_nothing_of_the_first_is_left(self, bench):
        bench.build()
        for folder in ("copy", "build", "out"):
            (bench.project / folder / "left.txt").write_text("from the first build")
        bench.cli.outputs = {f"{SKETCH}.ino.bin": b"other"}
        record = bench.build(BUS_SCAN_BOARD_IDS[1])
        assert [entry.path for entry in record.output_files] == [f"{SKETCH}.ino.bin"]
        assert not list(bench.project.rglob("left.txt"))
        assert json.loads(bench.record.read_text())["board_id"] == BUS_SCAN_BOARD_IDS[1]

    def test_a_board_with_another_sketch_and_fewer_files_to_send(self, bench):
        bench.build()
        program = f"{SKETCHES[XIAO]}.ino.bin"
        bench.cli.outputs = {program: b"other"}
        record = bench.build(XIAO)
        assert json.loads(bench.record.read_text())["board_id"] == XIAO
        assert [entry.path for entry in record.source_files] == [f"{SKETCHES[XIAO]}.ino"]
        assert [entry.path for entry in record.output_files] == [program]
        assert [entry.path for entry in record.upload_files] == [
            f"{PROJECT}/arduino-cli.yaml",
            BOOT_APP,
        ]
        assert [path.name for path in (bench.project / "copy").iterdir()] == [SKETCHES[XIAO]]
        assert [path.name for path in bench.output.iterdir()] == [program]

    def test_a_link_left_in_the_last_output_is_refused_and_not_followed(self, bench, tmp_path):
        bench.build()
        kept = tmp_path / "kept"
        kept.mkdir()
        (kept / "file.txt").write_text("not ours")
        link_folder(bench.output / "link", kept)
        assert "leads to" in refused(bench, "work_folder")
        assert (kept / "file.txt").read_text() == "not ours"

    def test_a_record_that_could_not_be_written_is_not_left_half_written(self, bench, monkeypatch):
        def full(*_):
            raise OSError("no space left")

        monkeypatch.setattr(build_run.os, "replace", full)
        with pytest.raises(OSError, match="no space left"):
            bench.build()
        assert not bench.record.exists()
        assert not (bench.project / "building").exists()

    @pytest.mark.parametrize(
        "printed, says",
        [
            (b"one\r\ntwo\n", ":\none\ntwo"),
            (b" \n", ", which is empty"),
            (b"\x1b[92mUsed \x1b[0m\x1b[1;90mWire\x1b[0m\n", ":\nUsed Wire"),
            (b"\xc3\xa7, caf\xe9", ":\n\xe7, caf\ufffd"),
            (b"\x1b[0m" + b"x" * 4000, ":\n" + "x" * 4000),
            (
                b"a" * 2000 + b"-" + b"z" * 2000,
                ":\n" + "a" * 2000 + "\n[characters left out: 1]\n" + "z" * 2000,
            ),
        ],
        ids=["all of it", "nothing", "colours", "not UTF-8", "just short enough", "one long line"],
    )
    def test_a_failed_compile_says_what_it_printed(self, bench, printed, says):
        bench.cli.compile_code, bench.cli.printed = 1, printed
        with pytest.raises(BuildFailed) as failed:
            bench.build()
        log = bench.project / "compile.log"
        assert str(failed.value) == f"the compile ended with 1. Its output is in {log}{says}"
        assert log.read_bytes() == printed

    def test_a_long_output_keeps_the_whole_lines_of_both_ends(self, bench):
        lines = [f"error {number:04}" for number in range(1000)]
        bench.cli.compile_code, bench.cli.printed = 1, "\n".join(lines).encode()
        with pytest.raises(BuildFailed) as failed:
            bench.build()
        kept = [*lines[:181], "[characters left out: 7019]", *lines[-181:]]
        assert str(failed.value).splitlines()[1:] == kept

    def test_an_output_that_cannot_be_read_does_not_hide_the_failure(self, bench, monkeypatch):
        def denied(*_, **__):
            raise PermissionError("another program has it")

        bench.cli.compile_code = 1
        monkeypatch.setattr(build_run.Path, "read_text", denied)
        with pytest.raises(BuildFailed) as failed:
            bench.build()
        assert str(failed.value) == (
            f"the compile ended with 1. Its output is in {bench.project / 'compile.log'}, "
            "which could not be read: another program has it"
        )

    @pytest.mark.parametrize("code", [0, 1])
    def test_a_lock_that_stays_does_not_hide_how_the_build_ended(self, bench, monkeypatch, code):
        remove = os.rmdir

        def held(path, *more, **named):
            if os.path.basename(path) == "building":
                raise PermissionError("another program has it")
            remove(path, *more, **named)

        bench.cli.compile_code = code
        monkeypatch.setattr(build_run.os, "rmdir", held)
        if code:
            with pytest.raises(BuildFailed, match="^the compile ended with 1"):
                bench.build()
        else:
            assert bench.build().as_dict() == json.loads(bench.record.read_text("utf-8"))
        with pytest.raises(BuildPlanRefused, match="building exists.*delete that folder"):
            bench.build()

    def test_a_failed_compile_leaves_no_record(self, bench):
        bench.build()
        bench.cli.compile_code = 1
        with pytest.raises(BuildFailed, match="ended with 1.*compile.log"):
            bench.build()
        assert not bench.record.exists()
        assert not list(bench.output.iterdir())

    @pytest.mark.parametrize("outputs", [{}, {f"{SKETCH}.ino.elf": b"symbols"}])
    def test_a_compile_that_leaves_no_program_is_a_failure(self, bench, outputs):
        bench.cli.outputs = outputs
        with pytest.raises(BuildFailed, match=f"left no {SKETCH}.ino.bin in"):
            bench.build()
        assert not bench.record.exists()

    @pytest.mark.parametrize("path", [BOOT_APP, TINYUF2[BOARD]])
    def test_a_core_without_a_file_an_upload_sends(self, bench, path):
        bench.build()
        before = everything(bench.output), bench.record.read_bytes()
        (bench.base / path).unlink()
        del bench.cli.core_files[path]
        with pytest.raises(FileNotFoundError):
            bench.build()
        assert (everything(bench.output), bench.record.read_bytes()) == before
        assert bench.cli.words().count("compile") == 1


def refused(bench, field, build=None):
    """Assert a refusal that started no compile and left the last build alone."""
    before = bench.record.read_bytes() if bench.record.exists() else None
    compiles = bench.cli.words().count("compile")
    with pytest.raises(BuildPlanRefused) as caught:
        (build or bench.build)()
    assert caught.value.field == field
    assert bench.cli.words().count("compile") == compiles
    if before is not None:
        assert bench.record.read_bytes() == before
        assert list(bench.output.iterdir())
    return caught.value.reason


class TestRefusesInstalled:
    @pytest.mark.parametrize(
        "platforms, said",
        [
            ([], "no core"),
            (None, "no core"),
            ([{"id": "esp32:esp32", "installed_version": "3.3.5"}], "esp32:esp32 3.3.5"),
            ([{"id": "arduino:avr", "installed_version": "4.0.0"}], "arduino:avr 4.0.0"),
            (
                [
                    {"id": "esp32:esp32", "installed_version": "4.0.0"},
                    {"id": "arduino:avr", "installed_version": "1.8.6"},
                ],
                "arduino:avr 1.8.6",
            ),
        ],
    )
    def test_a_core_that_is_not_the_plans(self, bench, platforms, said):
        bench.build()
        bench.cli.platforms = platforms
        reason = refused(bench, "installed")
        assert said in reason
        assert "installs nothing" in reason

    @pytest.mark.parametrize("name", OVERRIDES)
    def test_what_may_be_used_in_place_of_the_core(self, bench, name):
        bench.build()
        path = put(bench.base / name)
        assert f"{path} is not in the plan" in refused(bench, "installed")

    def test_a_missing_core_folder_is_not_made(self, bench):
        shutil.rmtree(bench.base / DATA)
        before = sorted(bench.base.rglob("*"))
        assert f"{bench.base / DATA} has no core" in refused(bench, "installed")
        assert not bench.cli.calls
        assert sorted(bench.base.rglob("*")) == before

    def test_a_newer_core_beside_it_is_named_by_its_version(self, bench):
        bench.build()
        put(bench.base / CORES / "4.0.1")
        bench.cli.platforms = [{"id": "esp32:esp32", "installed_version": "4.0.1"}]
        assert f"{bench.base / DATA} has esp32:esp32 4.0.1" in refused(bench, "installed")

    def test_an_empty_user_folder_is_accepted(self, bench):
        (bench.project / "user").mkdir(parents=True)
        bench.build()

    def test_a_plan_with_a_library(self, bench, monkeypatch):
        plan = plan_in(str(bench.base))
        plan = dataclasses.replace(plan, pins=plan.pins + (Pin("library", "Some Library", "1.0"),))
        monkeypatch.setattr(build_run, "plan_bus_scan", lambda board, folder: plan)
        refused(bench, "firmware.libraries")
        assert not bench.cli.calls and untouched(bench)

    def test_a_question_that_fails(self, bench):
        bench.cli.question_code = 7
        with pytest.raises(BuildFailed, match="arduino-cli version ended with 7: went wrong"):
            bench.build()

    @pytest.mark.parametrize("platforms", [{"a": 1}, [None], "esp32:esp32 4.0.0"])
    def test_platforms_that_are_not_a_list_of_objects(self, bench, platforms):
        bench.cli.platforms = platforms
        with pytest.raises(BuildFailed, match="list of platforms"):
            bench.build()

    @pytest.mark.parametrize("answer", [b"not json", b"[]", b"\xff"])
    def test_an_answer_that_is_not_an_object(self, bench, answer):
        bench.cli.version = answer
        with pytest.raises(BuildFailed, match="JSON object"):
            bench.build()


class TestRefusesFolders:
    @pytest.mark.parametrize(
        "name",
        ["source", "copy", "build", "out", "user", "cache", "home", "tmp"],
    )
    def test_a_project_folder_that_is_a_link(self, bench, tmp_path, name):
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "file.txt").write_text("not ours")
        bench.project.mkdir(parents=True)
        link_folder(bench.project / name, elsewhere)
        assert "leads to" in refused(bench, "work_folder")
        assert [entry.name for entry in elsewhere.iterdir()] == ["file.txt"]
        assert not bench.cli.calls

    @pytest.mark.parametrize(
        "place",
        [
            "w/downloads",
            "w/downloads/packages",
            "w/projects/bus-scan/building",
            "w/core",
            "w/core/esp32-esp32-4.0.0",
            "w/core/esp32-esp32-4.0.0/packages",
            "w/projects/bus-scan/home/AppData/Local/Temp",
            "w/projects/bus-scan/build/core",
            "w/projects/bus-scan/other",
        ],
    )
    def test_a_link_at_any_depth(self, bench, tmp_path, place):
        elsewhere = tmp_path / "elsewhere"
        elsewhere.mkdir()
        (elsewhere / "file.txt").write_text("not ours")
        link = tmp_path / place
        shutil.rmtree(link, ignore_errors=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        link_folder(link, elsewhere)
        assert "leads to" in refused(bench, "work_folder")
        assert [entry.name for entry in elsewhere.iterdir()] == ["file.txt"]
        assert not bench.cli.calls

    @pytest.mark.parametrize("name", ["arduino-cli.yaml", "build-record.json", "compile.log"])
    def test_a_file_that_is_a_link(self, bench, tmp_path, name):
        target = tmp_path / "target.txt"
        target.write_text("not ours")
        bench.project.mkdir(parents=True)
        try:
            (bench.project / name).symlink_to(target)
        except OSError:
            pytest.skip("this Windows account may not make symbolic links")
        with pytest.raises(BuildPlanRefused, match="leads to") as caught:
            bench.build()
        assert caught.value.field == "work_folder" and not bench.cli.calls
        assert target.read_text() == "not ours"

    def test_a_work_folder_under_a_link(self, bench, tmp_path):
        link_folder(tmp_path / "link", bench.base)
        folder = str(tmp_path.resolve() / "link")
        reason = refused(
            bench, "work_folder", lambda: build_bus_scan(BOARD, folder, str(bench.program))
        )
        assert "leads to" in reason
        assert untouched(bench)

    def test_a_work_folder_that_is_not_there(self, bench):
        folder = str(bench.base / "missing")
        refused(bench, "work_folder", lambda: build_bus_scan(BOARD, folder, str(bench.program)))
        assert not os.path.exists(folder)

    def test_a_second_build_while_one_runs(self, bench):
        reasons = []
        bench.cli.during_compile = lambda: reasons.append(refused_inside())

        def refused_inside():
            with pytest.raises(BuildPlanRefused) as caught:
                bench.build(BUS_SCAN_BOARD_IDS[1])
            return caught.value.reason

        bench.build()
        assert len(reasons) == 1 and "another build is running" in reasons[0]
        assert not (bench.project / "building").exists()

    def test_the_lock_is_gone_after_a_refusal_and_a_failure(self, bench):
        bench.cli.platforms = []
        refused(bench, "installed")
        bench.cli.question_code = 1
        with pytest.raises(BuildFailed):
            bench.build()
        assert not (bench.project / "building").exists()

    def test_a_source_that_was_changed(self, bench):
        bench.build()
        changed = bench.source / f"{SKETCH}.ino"
        changed.write_text("// my own edit")
        reason = refused(bench, "source")
        assert "Move it away" in reason
        # An update of this package can be the cause, so the refusal names that too.
        assert "changed there, or an update of this package" in reason
        assert changed.read_text() == "// my own edit"
        # The last build is still there, and what it compiled is still what its record says.
        record = json.loads(bench.record.read_text())
        assert build_run._files(str(bench.project / "copy" / SKETCH)) == build_run._files(
            str(PACKAGE_SKETCH)
        )
        assert record["output_files"] and bench.output.is_dir()

    def test_a_file_added_to_the_source(self, bench):
        bench.build()
        (bench.source / "extra.h").write_text("")
        refused(bench, "source")


class TestRefusesProgram:
    @pytest.mark.parametrize("name", ["arduino-cli", "arduino-cli.cmd", "arduino-cli.bat", "x.exe"])
    def test_another_file_name(self, bench, name):
        path = bench.program.with_name(name)
        path.write_bytes(b"")
        refused(bench, "arduino_cli", lambda: build_bus_scan(BOARD, str(bench.base), str(path)))
        assert not bench.cli.calls

    @pytest.mark.parametrize("path", ["arduino-cli.exe", "", None])
    def test_a_path_that_is_not_a_full_one(self, bench, path, monkeypatch):
        monkeypatch.chdir(bench.program.parent)
        refused(bench, "arduino_cli", lambda: build_bus_scan(BOARD, str(bench.base), path))

    def test_a_file_that_is_not_there(self, bench):
        bench.program.unlink()
        assert "is not a file" in refused(bench, "arduino_cli")


def test_the_real_plan_is_checked_before_anything_is_run(tmp_path):
    """Without the stand-ins: a board or a drive the planner refuses is refused here."""
    for board, folder, field in ((BOARD, "C:\\w", "work_folder"), ("a:b:c", "A:\\w", "board_id")):
        with pytest.raises(BuildPlanRefused) as caught:
            build_bus_scan(board, folder, str(tmp_path / "arduino-cli.exe"))
        assert caught.value.field == field


def test_the_list_of_sent_files_is_for_this_core_and_these_boards():
    """``_CORE_FILES_SENT`` is right for these. Read the upload recipe for any other."""
    assert (BUS_SCAN_CORE.name, BUS_SCAN_CORE.version) == ("esp32:esp32", "4.0.0")
    assert BUS_SCAN_BOARD_IDS == (
        "esp32:esp32:adafruit_qtpy_esp32s3_nopsram",
        "esp32:esp32:adafruit_qtpy_esp32s3_n4r2",
        "esp32:esp32:XIAO_ESP32S3_Plus",
    )
    assert tuple(build_run._CORE_FILES_SENT) == BUS_SCAN_BOARD_IDS


class TestUploadCall:
    def refused(self, bench, field="build_record", **call):
        """Assert a refusal that wrote nothing and started nothing."""
        before, calls = everything(bench.base), len(bench.cli.calls)
        with pytest.raises(BuildPlanRefused) as caught:
            bench.flash(**call)
        assert caught.value.field == field
        assert everything(bench.base) == before and len(bench.cli.calls) == calls
        return caught.value.reason

    def edit_record(self, bench, **changes):
        record = json.loads(bench.record.read_text())
        record.update(changes)
        bench.record.write_text(json.dumps(record))

    @pytest.mark.parametrize("board", BUS_SCAN_BOARD_IDS)
    def test_the_planners_call_and_a_reference_to_the_program(self, bench, board):
        program = f"{SKETCHES[board]}.ino.bin"
        bench.cli.outputs = {program: b"program"}
        bench.build(board)
        before, calls = everything(bench.base), len(bench.cli.calls)
        arguments, reference = bench.flash(board)
        assert arguments == flash_command(board, "COM3", OUT, "A:\\w", "bus-scan")
        assert reference == {
            "kind": "firmware",
            "id": program,
            "sha256": hashlib.sha256(b"program").hexdigest(),
        }
        assert RECORD_ID.fullmatch(reference["id"])
        assert RECORD_SHA256.fullmatch(reference["sha256"])
        assert everything(bench.base) == before and len(bench.cli.calls) == calls

    def test_without_a_build(self, bench):
        assert f"{bench.record} is missing" in self.refused(bench)
        assert untouched(bench)

    def test_after_a_compile_that_failed(self, bench):
        bench.build()
        bench.cli.compile_code = 1
        with pytest.raises(BuildFailed):
            bench.build()
        assert f"{bench.record} is missing" in self.refused(bench)

    @pytest.mark.parametrize(
        "content",
        [
            b"",
            b"not json",
            b"\xff",
            b"null",
            b"[]",
            b"{}",
            b'{"format": "accelerapp-build-record/1"}',
            b'{"format": "accelerapp-build-record/3"}',
            pytest.param(b"[" * 100_000, id="too deep"),
        ],
    )
    def test_a_file_that_is_not_a_record(self, bench, content):
        bench.build()
        bench.record.write_bytes(content)
        assert "is not a build record" in self.refused(bench)

    @pytest.mark.parametrize(
        "key, value",
        [
            ("project_id", "other"),
            ("board_id", BUS_SCAN_BOARD_IDS[1]),
            ("core", {"name": "esp32:esp32", "version": "3.3.5"}),
            ("core", None),
            ("output_folder", "A:\\other\\out"),
            ("output_folder", None),
        ],
    )
    def test_a_record_about_another_build(self, bench, key, value):
        bench.build()
        self.edit_record(bench, **{key: value})
        assert f"about another build: its {key} is {value!r}" in self.refused(bench)

    def test_a_folder_typed_in_another_case(self, bench):
        bench.build()
        self.edit_record(bench, output_folder=str(bench.output).swapcase())
        assert bench.flash()

    @pytest.mark.parametrize("other", BUS_SCAN_BOARD_IDS[1:])
    def test_a_build_for_another_board(self, bench, other):
        bench.cli.outputs = {f"{SKETCHES[other]}.ino.bin": b"program"}
        bench.build(other)
        assert other in self.refused(bench)
        assert bench.flash(other)

    @pytest.mark.parametrize("key", ["source_files", "output_files", "upload_files"])
    @pytest.mark.parametrize(
        "files",
        [
            None,
            7,
            [7],
            ["path"],
            [{}],
            [{"path": f"{SKETCH}.ino.bin"}],
            [{"path": 7, "size": 7, "sha256": "7"}],
            [{"path": [7], "size": 7, "sha256": "7"}],
            {"path": 7},
            [],
        ],
    )
    def test_a_list_of_files_that_is_empty_or_cannot_be_read(self, bench, key, files):
        """The reason is about the record. No file has changed."""
        bench.build()
        self.edit_record(bench, **{key: files})
        assert self.refused(bench) == (
            f"{bench.record} is not a build record this version can read. Build again"
        )

    @pytest.mark.parametrize("kind", ["bin", "elf"])
    def test_an_output_file_that_changed_or_is_missing(self, bench, kind):
        bench.build()
        path = bench.output / f"{SKETCH}.ino.{kind}"
        path.write_bytes(path.read_bytes()[::-1])  # the same size
        assert f"{path} has changed since the build. Build again" in self.refused(bench)
        path.unlink()
        assert f"{path} is missing. Build again" in self.refused(bench)

    def test_a_record_without_the_program(self, bench):
        bench.build()
        (bench.output / f"{SKETCH}.ino.bin").unlink()
        files = json.loads(bench.record.read_text())["output_files"]
        self.edit_record(bench, output_files=[one for one in files if "elf" in one["path"]])
        assert f"{SKETCH}.ino.bin is missing" in self.refused(bench)

    @pytest.mark.parametrize("name", ["other.ino.bin", "out.ino.bin", "notes.txt", "sub/x.ino.bin"])
    def test_a_file_that_was_added(self, bench, name):
        bench.build()
        path = bench.output / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"program")
        assert f"{path} is not from the build" in self.refused(bench)

    @pytest.mark.parametrize("name", ["out.ino.x", "a/b"])
    def test_an_empty_folder_that_was_added(self, bench, name):
        bench.build()
        (bench.output / name).mkdir(parents=True)
        assert f"{bench.output / name} is not from the build" in self.refused(bench)

    @pytest.mark.parametrize(
        "board, name, field, remedy",
        [
            (BOARD, f"{PROJECT}/arduino-cli.yaml", "build_record", "Build again"),
            (BOARD, BOOT_APP, "installed", "Install the core again"),
            (XIAO, BOOT_APP, "installed", "Install the core again"),
            *((*file, "installed", "Install the core again") for file in TINYUF2.items()),
        ],
    )
    def test_a_file_outside_the_output_folder(self, bench, board, name, field, remedy):
        bench.cli.outputs = {f"{SKETCHES[board]}.ino.bin": b"program"}
        bench.build(board)
        path = bench.base / name
        path.write_bytes(path.read_bytes()[::-1])
        reason = self.refused(bench, field, board=board)
        assert f"{path} has changed since the build. {remedy}" in reason
        path.unlink()
        assert f"{path} is missing. {remedy}" in self.refused(bench, field, board=board)

    def upload(self, bench):
        """Build, and leave what a finished upload leaves."""
        for kind in ("bootloader", "partitions"):
            bench.cli.outputs[f"{SKETCH}.ino.{kind}.bin"] = kind.encode()
        bench.build()
        for copy, sent in FLASHED.items():
            shutil.copyfile(bench.base / sent, bench.output / copy)

    def test_the_copies_an_upload_leaves_are_accepted(self, bench):
        self.upload(bench)
        _, reference = bench.flash()
        assert reference["id"] == f"{SKETCH}.ino.bin"

    def test_a_built_file_with_the_name_of_a_copy(self, bench):
        bench.cli.outputs[f"{SKETCH}.ino_flashed.bin"] = b"not a copy"
        bench.build()
        assert bench.flash()

    @pytest.mark.parametrize("copy", FLASHED)
    def test_a_copy_that_differs_from_the_file_it_is_of(self, bench, copy):
        self.upload(bench)
        content = (bench.output / copy).read_bytes()
        (bench.output / copy).write_bytes(content[::-1])
        assert f"{copy} is not from the build" in self.refused(bench)

    def test_a_copy_that_only_another_boards_upload_leaves(self, bench):
        bench.cli.outputs = {f"{SKETCHES[XIAO]}.ino.bin": b"program"}
        bench.build(XIAO)
        shutil.copyfile(bench.base / BOOT_APP, bench.output / "boot_app0_flashed.bin")
        assert bench.flash(XIAO)
        shutil.copyfile(bench.base / TINYUF2[BOARD], bench.output / "tinyuf2_flashed.bin")
        assert "tinyuf2_flashed.bin is not from the build" in self.refused(bench, board=XIAO)

    @pytest.mark.parametrize(
        "name, of",
        [
            (f"{SKETCH}.ino_flashed_flashed.bin", f"{PROJECT}/out/{SKETCH}.ino.bin"),
            (f"sub/{SKETCH}.ino_flashed.bin", f"{PROJECT}/out/{SKETCH}.ino.bin"),
            ("boot_app0.bin", BOOT_APP),
            ("arduino-cli_flashed.yaml", f"{PROJECT}/arduino-cli.yaml"),
        ],
    )
    def test_a_copy_that_no_upload_leaves(self, bench, name, of):
        self.upload(bench)
        (bench.output / name).parent.mkdir(exist_ok=True)
        shutil.copyfile(bench.base / of, bench.output / name)
        assert "is not from the build" in self.refused(bench)

    def test_a_build_that_is_running(self, bench):
        bench.build()
        (bench.project / "building").mkdir()
        assert "another build is running" in self.refused(bench, "work_folder")

    @pytest.mark.parametrize("name", OVERRIDES)
    def test_what_may_be_used_in_place_of_the_core(self, bench, name):
        bench.build()
        path = put(bench.base / name)
        assert f"{path} is not in the plan" in self.refused(bench, "installed")

    def test_a_core_that_was_replaced_by_another_version(self, bench):
        bench.build()
        (bench.base / CORE).rename(bench.base / CORES / "4.0.1")
        assert "is missing. Install the core again" in self.refused(bench, "installed")

    @pytest.mark.parametrize(
        "place",
        [
            "projects/bus-scan/out",
            "core/esp32-esp32-4.0.0",
            "projects/bus-scan/out/link",
            "core/esp32-esp32-4.0.0/packages/link",
            "downloads",
        ],
    )
    def test_a_link(self, bench, tmp_path, place):
        bench.build()
        link = bench.base / place
        target = tmp_path / "elsewhere"
        if link.exists():
            link.rename(target)
        else:
            target.mkdir()
        link_folder(link, target)
        assert "leads to" in self.refused(bench, "work_folder")

    def test_another_project(self, bench):
        bench.build()
        reason = self.refused(
            bench,
            "project_id",
            project_id="env-monitor",
            binary_path="A:\\w\\projects\\env-monitor\\out",
        )
        assert reason.startswith(
            "'env-monitor' is not 'bus-scan'. The call for a project's sketch "
        )

    @pytest.mark.parametrize("change", CHANGES)
    def test_a_sketch_that_is_no_longer_what_was_built(self, bench, monkeypatch, change):
        bench.build()
        sketch = package_copy(bench, PACKAGE_SKETCH)
        monkeypatch.setattr(build_run, "_TEST_SKETCHES", sketch.parent)
        assert bench.flash()
        CHANGES[change](sketch / f"{SKETCH}.ino")
        assert self.refused(bench) == (
            f"this package's {SKETCH} has changed since the build. Build again once "
            f"{bench.source} is moved away"
        )

    @pytest.mark.parametrize(
        "field, value",
        [
            ("board", "esp32:esp32:other"),
            ("port", "COM3; calc"),
            ("binary_path", "A:\\w\\projects\\bus-scan"),
            ("project_id", "bus-scan; calc"),
        ],
    )
    def test_the_text_is_checked_first(self, bench, monkeypatch, field, value):
        """With no build here, a refusal about the build would be the other answer."""
        monkeypatch.setattr(build_run, "_check_build", None)
        self.refused(bench, {"board": "board_id"}.get(field, field), **{field: value})


class TestFlashCommand:
    def run(self):
        call = {"--board-id": BOARD, "--port": "COM3", "--binary-path": OUT}
        call.update({"--work-folder": "A:\\w", "--project-id": "bus-scan"})
        words = [word for option in call.items() for word in option]
        return CliRunner().invoke(main, ["flash-command", *words])

    def test_it_prints_the_call_and_then_the_reference(self, bench):
        bench.build()
        arguments, reference = bench.flash()
        result = self.run()
        assert result.exit_code == 0, result.output
        *lines, last = result.output.splitlines()
        assert lines == display_lines(arguments)
        assert last == f"build record reference: {json.dumps(reference)}"

    def test_a_refusal(self, bench):
        result = self.run()
        assert result.exit_code == 1
        assert "refused: build_record:" in result.output
        assert "upload" not in result.output and "reference:" not in result.output

    def test_a_file_that_cannot_be_read(self, bench, monkeypatch):
        bench.build()

        def fail(path):
            raise PermissionError(13, "in use", path)

        monkeypatch.setattr(build_run, "_sha256", fail)
        result = self.run()
        assert result.exit_code == 1
        assert "a file could not be read" in result.output
        assert "upload" not in result.output and "reference:" not in result.output


class TestCommand:
    def run(self, bench):
        arguments = ["--board-id", BOARD, "--work-folder", str(bench.base)]
        arguments += ["--arduino-cli", str(bench.program)]
        return CliRunner().invoke(main, ["bus-scan-build", *arguments])

    def test_it_prints_the_record(self, bench):
        result = self.run(bench)
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == json.loads(bench.record.read_text())

    def test_a_refusal(self, bench):
        bench.cli.platforms = []
        result = self.run(bench)
        assert result.exit_code == 1
        assert "refused: installed: the plan needs esp32:esp32 4.0.0" in result.output

    def test_a_failed_compile(self, bench):
        bench.cli.compile_code = 3
        result = self.run(bench)
        assert result.exit_code == 1
        assert "the compile ended with 3" in result.output

    def test_a_file_error(self, bench, monkeypatch):
        def fail(folder):
            raise PermissionError(13, "in use", folder)

        monkeypatch.setattr(build_run, "_empty", fail)
        result = self.run(bench)
        assert result.exit_code == 1
        assert "could not be read, written or deleted" in result.output


PROJECT_ID = "env-monitor-modules"
PROJECT_FOLDER = f"projects/{PROJECT_ID}"
PROJECT_SKETCH = "env_monitor_modules"
PACKAGE_PROJECT = Path(build_run.__file__).parent / "project_sketches" / PROJECT_SKETCH
#: The boards it is for.
PROJECT_BOARDS = (
    "esp32:esp32:adafruit_qtpy_esp32s3_nopsram",
    "esp32:esp32:adafruit_qtpy_esp32s3_n4r2",
)


def firmware(**changes):
    """A manifest's firmware block for the project sketch this package carries."""
    block = {
        "source": None,
        "framework": "arduino",
        "board": "U1",
        "sketch": PROJECT_SKETCH,
        "core": {"name": "esp32:esp32", "version": "4.0.0"},
        "libraries": None,
        "secrets": None,
        "tests": None,
        "flash_method": "usb-serial",
    }
    block.update(changes)
    return block


def listed(path, content):
    """A file as a build record lists it."""
    return {"path": path, "size": len(content), "sha256": hashlib.sha256(content).hexdigest()}


class TestProject:
    def build(self, bench, block=None, board=BOARD, project_id=PROJECT_ID):
        bench.cli.outputs = {f"{PROJECT_SKETCH}.ino.bin": b"project"}
        block = block or firmware()
        return build_project(block, board, str(bench.base), project_id, str(bench.program))

    def refused(self, bench, field, block, board=BOARD, project_id=PROJECT_ID):
        """The reason, when nothing was run and nothing written."""
        with pytest.raises(BuildPlanRefused) as caught:
            build_project(block, board, str(bench.base), project_id, str(bench.program))
        assert caught.value.field == field, str(caught.value)
        assert not bench.cli.calls and untouched(bench)
        return caught.value.reason

    @pytest.mark.parametrize("board", PROJECT_BOARDS)
    def test_the_record(self, bench, board):
        record = self.build(bench, board=board).as_dict()
        folder = bench.base / PROJECT_FOLDER
        assert record == json.loads((folder / "build-record.json").read_text())
        assert (record["project_id"], record["board_id"]) == (PROJECT_ID, board)
        assert record["run_in"] == str(folder)
        assert record["source_files"] == [
            listed(path, (PACKAGE_PROJECT / path).read_bytes())
            for path in (
                "env_monitor_modules.ino",
                "src/bme280/LICENSE",
                "src/bme280/bme280.c",
                "src/bme280/bme280.h",
                "src/bme280/bme280_defs.h",
            )
        ]
        assert record["output_files"] == [listed(f"{PROJECT_SKETCH}.ino.bin", b"project")]
        assert record["upload_files"] == [
            listed(path, (bench.base / path).read_bytes())
            for path in (f"{PROJECT_FOLDER}/arduino-cli.yaml", *SENT[board])
        ]

    def test_the_compile_call_is_the_plans_with_the_programs_full_path(self, bench):
        self.build(bench)
        plan = plan_moved(plan_build(firmware(), BOARD, "A:\\w", PROJECT_ID), str(bench.base))
        compile_call = bench.cli.calls[-1]
        assert compile_call.arguments == [str(bench.program), *plan.compile_arguments[1:]]
        assert compile_call.cwd == str(bench.base / PROJECT_FOLDER)

    def test_the_bus_scan_and_every_project_use_one_installed_core(self, bench):
        bench.build()
        for project_id in (PROJECT_ID, "another-project"):
            before = everything(bench.base)
            self.build(bench, project_id=project_id)
            after = everything(bench.base)
            assert before.items() <= after.items()
            own = bench.base / "projects" / project_id
            assert own in after.keys() - before.keys()
            assert all(own in (path, *path.parents) for path in after.keys() - before.keys())
        configs = [yaml.safe_load(path.read_text()) for path in bench.base.rglob("*.yaml")]
        assert [config["directories"]["data"] for config in configs] == 3 * [str(bench.base / DATA)]
        bench.flash()

    @pytest.mark.parametrize("key", ["source", "secrets"])
    @pytest.mark.parametrize("value", [["A_NAME"], {"url": "https://example.com"}, "", [], False])
    def test_a_source_or_a_secret(self, bench, key, value):
        reason = self.refused(bench, f"firmware.{key}", firmware(**{key: value}))
        assert reason.startswith("must be null: nothing here ")

    @pytest.mark.parametrize("key", ["source", "secrets"])
    def test_a_key_that_is_left_out_is_not_taken_for_null(self, bench, key):
        block = firmware()
        del block[key]
        self.refused(bench, f"firmware.{key}", block)

    @pytest.mark.parametrize(
        "sketch",
        [
            "other",
            "Env_Monitor_Modules",
            "env_monitor_modules/env_monitor_modules.ino",
            "project_sketches/env_monitor_modules",
            "env_monitor_modules/src",
            "bus_scan_qtpy_esp32s3",
            "bus_scan_xiao_robot_board",
        ],
    )
    def test_a_sketch_this_package_does_not_carry(self, bench, sketch):
        reason = self.refused(bench, "firmware.sketch", firmware(sketch=sketch))
        assert reason.endswith("is not a sketch this package carries: env_monitor_modules")

    def test_every_sketch_the_package_carries_can_be_named(self):
        folders = sorted(PACKAGE_PROJECT.parent.iterdir())
        assert [path.name for path in folders] == sorted(build_run._PROJECT_SKETCHES)
        assert all((path / f"{path.name}.ino").is_file() for path in folders)

    def test_its_boards_are_the_ones_the_sketch_lets_compile(self):
        sketch = (PACKAGE_PROJECT / f"{PROJECT_SKETCH}.ino").read_text(encoding="ascii")
        names = re.findall(r"!defined\(ARDUINO_(\w+)\)", sketch)
        assert tuple(f"esp32:esp32:{name.lower()}" for name in names) == PROJECT_BOARDS
        assert build_run._PROJECT_SKETCHES[PROJECT_SKETCH] == PROJECT_BOARDS

    def test_a_board_the_sketch_is_not_for_leaves_the_last_build(self, bench):
        self.build(bench)
        before, calls = everything(bench.base), len(bench.cli.calls)
        with pytest.raises(BuildPlanRefused) as caught:
            self.build(bench, board=XIAO)
        assert caught.value.field == "board_id"
        assert caught.value.reason == (
            f"{PROJECT_SKETCH} is for {' and '.join(PROJECT_BOARDS)}, not for {XIAO}"
        )
        assert everything(bench.base) == before and len(bench.cli.calls) == calls

    @pytest.mark.parametrize(
        ("field", "changes", "board", "project_id"),
        [
            ("firmware.core", {"core": {"name": "esp32:esp32", "version": "3.3.5"}}, BOARD, "a"),
            ("firmware.libraries", {"libraries": [{"name": "A", "version": "1.0"}]}, BOARD, "a"),
            ("board_id", {}, "esp32:esp32:esp32s3", "a"),
            ("firmware.sketch", {"sketch": "../env_monitor_modules"}, BOARD, "a"),
            ("firmware.core", {"core": None}, BOARD, "a"),
            ("project_id", {}, BOARD, "bus-scan"),
            ("project_id", {}, BOARD, "../bus-scan"),
            ("project_id", {}, BOARD, None),
        ],
    )
    def test_what_cannot_be_built(self, bench, field, changes, board, project_id):
        self.refused(bench, field, firmware(**changes), board, project_id)

    def test_a_manifest_without_a_firmware_block(self, bench):
        self.refused(bench, "firmware", None)

    def test_the_real_plan_is_checked_before_anything_is_run(self, tmp_path, monkeypatch):
        cli = FakeCli()
        monkeypatch.setattr(build_run.subprocess, "run", cli)
        program = tmp_path / "arduino-cli.exe"
        program.write_bytes(b"")
        with pytest.raises(BuildPlanRefused) as caught:
            build_project(firmware(), BOARD, "C:\\w", PROJECT_ID, str(program))
        assert caught.value.field == "work_folder"
        assert not cli.calls

    def test_a_source_folder_that_was_changed(self, bench):
        self.build(bench)
        changed = bench.base / PROJECT_FOLDER / "source" / PROJECT_SKETCH / "src/bme280/bme280.h"
        changed.write_bytes(b"mine")
        with pytest.raises(BuildPlanRefused) as caught:
            self.build(bench)
        assert caught.value.field == "source"
        assert "Move it away" in caught.value.reason
        assert changed.read_bytes() == b"mine"


class TestProjectCommand:
    PART = "boards/example-board"

    def run(self, bench, *options, **changes):
        bench.cli.outputs = {f"{PROJECT_SKETCH}.ino.bin": b"project"}
        manifest = bench.base.parent / "manifest.json"
        document = {
            "id": PROJECT_ID,
            "bom": [{"ref": "U1", "part_id": self.PART}],
            "firmware": firmware(),
        }
        manifest.write_text(json.dumps({**document, **changes}))
        arguments = [str(manifest), "--work-folder", str(bench.base)]
        arguments += ["--arduino-cli", str(bench.program), *options]
        return CliRunner().invoke(main, ["firmware-build", *arguments])

    def parts(self, bench, *board_ids):
        """OpenPartsCore's folder, with these ids in its record of the board."""
        boards = [{"id": one, "name": one, "told_apart_by": one} for one in board_ids]
        arduino = {"source": {}, "core_version": "4.0.0", "boards": boards}
        record = bench.base.parent / "parts" / "data" / f"{self.PART}.json"
        record.parent.mkdir(parents=True)
        record.write_text(json.dumps({"id": self.PART, "arduino": arduino}))
        return ["--parts", str(bench.base.parent / "parts")]

    def saved(self, bench):
        return json.loads((bench.base / PROJECT_FOLDER / "build-record.json").read_text())

    def test_it_prints_the_record(self, bench):
        result = self.run(bench, "--board-id", BOARD)
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == self.saved(bench)
        assert self.saved(bench)["project_id"] == PROJECT_ID

    def test_where_the_board_id_came_from_is_printed_and_not_saved(self, bench):
        board = BUS_SCAN_BOARD_IDS[1]
        result = self.run(bench, *self.parts(bench, *BUS_SCAN_BOARD_IDS), "--board-id", board)
        assert result.exit_code == 0, result.output
        output = json.loads(result.output)
        assert output.pop("board_lookup")["told_apart_by"] == board
        assert output == self.saved(bench)
        assert output["board_id"] == board

    def test_several_ids_are_listed_and_nothing_is_built(self, bench):
        result = self.run(bench, *self.parts(bench, *BUS_SCAN_BOARD_IDS))
        assert result.exit_code == 1
        assert "refused: board_id" in result.output
        assert all(board in result.output for board in BUS_SCAN_BOARD_IDS)
        assert not bench.cli.calls

    def test_neither_option(self, bench):
        result = self.run(bench)
        assert result.exit_code == 2
        assert "--board-id" in result.output and "--parts" in result.output
        assert not bench.cli.calls

    def test_a_manifest_without_a_firmware_block(self, bench):
        result = self.run(bench, "--board-id", BOARD, firmware=None)
        assert result.exit_code == 1
        assert "refused: firmware: the manifest has no firmware block" in result.output

    def test_a_refusal(self, bench):
        bench.cli.platforms = []
        result = self.run(bench, "--board-id", BOARD)
        assert result.exit_code == 1
        assert f"{bench.base / DATA} has no core" in result.output

    def test_a_failed_compile(self, bench):
        bench.cli.compile_code = 3
        result = self.run(bench, "--board-id", BOARD)
        assert result.exit_code == 1
        assert "the compile ended with 3" in result.output

    def test_a_file_error(self, bench, monkeypatch):
        def fail(folder):
            raise PermissionError(13, "in use", folder)

        monkeypatch.setattr(build_run, "_empty", fail)
        result = self.run(bench, "--board-id", BOARD)
        assert result.exit_code == 1
        assert "could not be read, written or deleted" in result.output


PROJECT_OUT = f"A:\\w\\projects\\{PROJECT_ID}\\out"


def manifest_of(**changes):
    """A project's manifest, as the bytes of its file."""
    return json.dumps({"id": PROJECT_ID, "firmware": firmware(), **changes}).encode()


def kept_scan(manifest, **changes):
    """What ``bus-scan-check --save`` writes, as far as the upload call reads it."""
    judged = {"manifest": {"sha256": hashlib.sha256(manifest).hexdigest()}}
    result = {"project_id": PROJECT_ID, "passed": True, **changes}
    return json.dumps({"format": FORMAT, "judged": judged, "result": result}).encode()


def build_for_upload(bench, board=BOARD):
    bench.cli.outputs = {f"{PROJECT_SKETCH}.ino.bin": b"project"}
    build_project(firmware(), board, str(bench.base), PROJECT_ID, str(bench.program))


class TestProjectUploadCall:
    def flash(self, manifest=manifest_of(), kept=None, board=BOARD, port="COM3", out=PROJECT_OUT):
        kept = kept_scan(manifest) if kept is None else kept
        return checked_project_flash_command(manifest, kept, board, port, out, "A:\\w")

    def refused(self, bench, field, **call):
        """The reason, when nothing was written and nothing started."""
        before, calls = everything(bench.base), len(bench.cli.calls)
        with pytest.raises(BuildPlanRefused) as caught:
            self.flash(**call)
        assert caught.value.field == field, str(caught.value)
        assert everything(bench.base) == before and len(bench.cli.calls) == calls
        return caught.value.reason

    @pytest.mark.parametrize("board", PROJECT_BOARDS)
    def test_the_planners_call_and_a_reference_to_the_program(self, bench, board):
        build_for_upload(bench, board)
        before, calls = everything(bench.base), len(bench.cli.calls)
        arguments, reference = self.flash(board=board)
        assert arguments == flash_command(board, "COM3", PROJECT_OUT, "A:\\w", PROJECT_ID)
        assert reference == {
            "kind": "firmware",
            "id": f"{PROJECT_SKETCH}.ino.bin",
            "sha256": hashlib.sha256(b"project").hexdigest(),
        }
        assert RECORD_ID.fullmatch(reference["id"])
        assert everything(bench.base) == before and len(bench.cli.calls) == calls

    def test_the_bus_scans_build_is_not_the_projects(self, bench):
        bench.build()
        assert "Build again" in self.refused(bench, "build_record")
        self.refused(bench, "binary_path", out=OUT)

    def test_a_build_for_the_other_board(self, bench):
        build_for_upload(bench)
        assert "another build" in self.refused(bench, "build_record", board=BUS_SCAN_BOARD_IDS[1])

    @pytest.mark.parametrize(
        "manifest", [b"", b"{", b"[]", b"7", b"\xff", pytest.param(b"[" * 100_000, id="deep")]
    )
    def test_a_file_that_is_not_a_manifest(self, bench, manifest):
        build_for_upload(bench)
        assert self.refused(bench, "manifest", manifest=manifest) == "is not a JSON object"

    @pytest.mark.parametrize(
        "field, changes",
        [
            ("project_id", {"id": None}),
            ("project_id", {"id": "../env-monitor-modules"}),
            ("firmware", {"firmware": None}),
            ("firmware.source", {"firmware": firmware(source="https://example.org/x")}),
            ("firmware.secrets", {"firmware": firmware(secrets=["WIFI_PASSWORD"])}),
            ("firmware.sketch", {"firmware": firmware(sketch="another_sketch")}),
            (
                "firmware.libraries",
                {"firmware": firmware(libraries=[{"name": "Example", "version": "1.0.0"}])},
            ),
            (
                "firmware.core",
                {"firmware": firmware(core={"name": "esp32:esp32", "version": "3.0.7"})},
            ),
        ],
    )
    def test_a_manifest_that_would_not_be_built(self, bench, field, changes):
        build_for_upload(bench)
        self.refused(bench, field, manifest=manifest_of(**changes))

    def test_a_project_with_the_bus_scans_id(self, bench):
        """Its folders are the bus scan's, so its call would be for that sketch."""
        bench.build()
        manifest = manifest_of(id="bus-scan")
        kept = kept_scan(manifest, project_id="bus-scan")
        self.refused(bench, "project_id", manifest=manifest, kept=kept, out=OUT)

    @pytest.mark.parametrize(
        "field, call",
        [
            ("port", {"port": "COM3; calc"}),
            ("binary_path", {"out": f"A:\\w\\projects\\{PROJECT_ID}"}),
        ],
    )
    def test_the_other_inputs(self, bench, field, call):
        build_for_upload(bench)
        self.refused(bench, field, **call)

    def test_a_board_whose_upload_is_not_known(self, bench):
        build_for_upload(bench)
        reason = self.refused(bench, "board_id", board="esp32:esp32:esp32s3")
        assert all(board in reason for board in BUS_SCAN_BOARD_IDS)

    def test_a_board_the_sketch_is_not_for(self, bench):
        build_for_upload(bench)
        reason = self.refused(bench, "board_id", board=XIAO)
        assert reason.startswith(f"{PROJECT_SKETCH} is for ")

    def test_a_scan_that_did_not_pass(self, bench):
        build_for_upload(bench)
        kept = kept_scan(manifest_of(), passed=False)
        assert self.refused(bench, "bus_scan", kept=kept) == "says that the scan did not pass"

    def test_a_manifest_that_changed_after_the_scan(self, bench):
        build_for_upload(bench)
        kept = kept_scan(manifest_of())
        reason = self.refused(bench, "bus_scan", manifest=manifest_of() + b"\n", kept=kept)
        assert "another version of the manifest" in reason

    def test_what_is_checked_first(self, bench):
        """One fault less each time."""
        libraries = [{"name": "Example", "version": "1.0.0"}]
        manifest = manifest_of(firmware=firmware(libraries=libraries))
        kept = kept_scan(manifest_of(), passed=False)
        self.refused(bench, "port", manifest=manifest, kept=kept, port="COM3; calc")
        self.refused(bench, "firmware.libraries", manifest=manifest, kept=kept)
        self.refused(bench, "bus_scan", kept=kept)
        self.refused(bench, "build_record")
        build_for_upload(bench)
        assert self.flash()

    def test_a_program_that_changed(self, bench):
        build_for_upload(bench)
        program = bench.base / PROJECT_FOLDER / "out" / f"{PROJECT_SKETCH}.ino.bin"
        program.write_bytes(b"another")
        self.refused(bench, "build_record")

    @pytest.mark.parametrize("change", CHANGES)
    def test_a_sketch_that_is_no_longer_what_was_built(self, bench, monkeypatch, change):
        """And what the reason says to do is what gives the call again."""
        build_for_upload(bench)
        sketch = package_copy(bench, PACKAGE_PROJECT)
        monkeypatch.setattr(build_run, "_project_sketch", lambda block, board_id: sketch)
        assert self.flash()
        CHANGES[change](sketch / "src" / "bme280" / "bme280.h")
        source = bench.base / PROJECT_FOLDER / "source" / PROJECT_SKETCH
        assert self.refused(bench, "build_record") == (
            f"this package's {PROJECT_SKETCH} has changed since the build. Build again once "
            f"{source} is moved away"
        )
        with pytest.raises(BuildPlanRefused) as caught:
            build_for_upload(bench)
        assert caught.value.field == "source"
        source.rename(bench.base / "before")
        build_for_upload(bench)
        assert self.flash()


class TestProjectFlashCommand:
    """The command, with a file ``bus-scan-check --save`` made from a made-up capture."""

    def files(self, bench, *found):
        folder = bench.base.parent / "scan"
        folder.mkdir()
        manifest, kept = folder / "manifest.json", folder / "scan.json"
        document = json.loads((FIXTURES / "manifest.json").read_bytes())
        manifest.write_text(json.dumps({**document, "firmware": firmware()}))
        check_scan(folder, scan(*found).encode(), kept, manifest=manifest)
        return {"--project-id": "bus-scan", "--manifest": str(manifest), "--bus-scan": str(kept)}

    def run(self, options, *names, out=PROJECT_OUT):
        call = {"--board-id": BOARD, "--port": "COM3", "--binary-path": out}
        call.update({"--work-folder": "A:\\w", **{name: options[name] for name in names}})
        words = [word for option in call.items() for word in option]
        return CliRunner().invoke(main, ["flash-command", *words])

    def test_it_prints_the_call_and_then_the_reference(self, bench):
        build_for_upload(bench)
        result = self.run(self.files(bench, SENSOR, DISPLAY), "--manifest", "--bus-scan")
        assert result.exit_code == 0, result.output
        *lines, last = result.output.splitlines()
        assert lines == display_lines(
            flash_command(BOARD, "COM3", PROJECT_OUT, "A:\\w", PROJECT_ID)
        )
        reference = json.loads(last.partition("build record reference: ")[2])
        assert reference["id"] == f"{PROJECT_SKETCH}.ino.bin"

    def test_a_scan_that_did_not_find_the_sensor(self, bench):
        build_for_upload(bench)
        result = self.run(self.files(bench, DISPLAY), "--manifest", "--bus-scan")
        assert result.exit_code == 1
        assert result.output == "Error: refused: bus_scan: says that the scan did not pass\n"

    @pytest.mark.parametrize("name", ["--manifest", "--bus-scan"])
    def test_a_file_that_is_not_there(self, bench, name):
        build_for_upload(bench)
        options = self.files(bench, SENSOR, DISPLAY)
        options[name] += ".gone"
        result = self.run(options, "--manifest", "--bus-scan")
        assert result.exit_code == 2
        assert f"Invalid value for '{name}'" in result.output

    @pytest.mark.parametrize("out", [OUT, PROJECT_OUT])
    @pytest.mark.parametrize(
        "names",
        [
            [],
            ["--manifest"],
            ["--bus-scan"],
            ["--project-id", "--manifest"],
            ["--project-id", "--bus-scan"],
            ["--project-id", "--manifest", "--bus-scan"],
        ],
    )
    def test_options_that_do_not_go_together(self, bench, names, out):
        """With both sketches built, and a scan that passed."""
        bench.build()
        build_for_upload(bench)
        result = self.run(self.files(bench, SENSOR, DISPLAY), *names, out=out)
        assert result.exit_code == 2
        assert "Give --project-id bus-scan, or both --manifest and --bus-scan." in result.output
        assert "'arduino-cli'" not in result.output and "reference:" not in result.output
