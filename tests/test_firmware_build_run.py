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
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from click.testing import CliRunner

from accelerapp.cli import main
from accelerapp.firmware import build_run
from accelerapp.firmware.build_plan import BUS_SCAN_BOARD_IDS, BuildPlanRefused, Pin, plan_bus_scan
from accelerapp.firmware.build_run import BuildFailed, build_bus_scan

BOARD = BUS_SCAN_BOARD_IDS[0]
SKETCH = "bus_scan_qtpy_esp32s3"
PACKAGE_SKETCH = Path(build_run.__file__).parent / "test_sketches" / SKETCH


class FakeCli:
    """Stands in for ``subprocess.run``, and keeps what it was called with."""

    def __init__(self):
        self.calls = []
        self.version = {"VersionString": "1.4.1"}
        self.platforms = [{"id": "esp32:esp32", "installed_version": "4.0.0"}]
        self.question_code = 0
        self.compile_code = 0
        self.outputs = {f"{SKETCH}.ino.bin": b"program", f"{SKETCH}.ino.elf": b"symbols"}
        self.during_compile = lambda: None

    def words(self):
        return [call.arguments[1] for call in self.calls]

    def __call__(self, arguments, env, cwd, stdin, stdout, stderr=None):
        assert isinstance(arguments, list)
        assert stdin == subprocess.DEVNULL
        self.calls.append(SimpleNamespace(arguments=arguments, env=env, cwd=cwd))
        if arguments[1] == "compile":
            self.during_compile()
            stdout.write(b"Sketch uses some bytes\n")
            if self.compile_code == 0:
                folder = Path(arguments[arguments.index("--output-dir") + 1])
                for name, content in self.outputs.items():
                    (folder / name).write_bytes(content)
            return SimpleNamespace(returncode=self.compile_code)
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
    plan = plan_bus_scan(board, "A:\\w")
    changes = {
        field.name: moved(getattr(plan, field.name), base)
        for field in dataclasses.fields(plan)
        if field.name not in ("config_text", "pins")
    }
    changes["config_text"] = yaml.safe_dump(moved(yaml.safe_load(plan.config_text), base))
    return dataclasses.replace(plan, **changes)


@pytest.fixture
def bench(tmp_path, monkeypatch):
    """A work folder, a stand-in program, and a call that builds with them."""
    base = tmp_path.resolve() / "w"
    base.mkdir()
    program = tmp_path.resolve() / "arduino-cli.exe"
    program.write_bytes(b"the program")
    cli = FakeCli()
    monkeypatch.setattr(build_run.subprocess, "run", cli)
    monkeypatch.setattr(build_run, "plan_bus_scan", lambda board, folder: plan_in(folder, board))
    project = base / "projects" / "bus-scan"
    return SimpleNamespace(
        base=base,
        project=project,
        program=program,
        cli=cli,
        build=lambda board=BOARD: build_bus_scan(board, str(base), str(program)),
        record=project / "build-record.json",
        output=project / "out",
        source=project / "source" / SKETCH,
    )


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
            assert path.startswith(("A:\\w\\projects\\bus-scan\\", "A:\\w\\downloads"))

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
        bench.cli.outputs = {"other.bin": b"other"}
        record = bench.build(BUS_SCAN_BOARD_IDS[1])
        assert [entry.path for entry in record.output_files] == ["other.bin"]
        assert not list(bench.project.rglob("left.txt"))
        assert json.loads(bench.record.read_text())["board_id"] == BUS_SCAN_BOARD_IDS[1]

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

    def test_a_failed_compile_leaves_no_record(self, bench):
        bench.build()
        bench.cli.compile_code = 1
        with pytest.raises(BuildFailed, match="ended with 1.*compile.log"):
            bench.build()
        assert not bench.record.exists()
        assert not list(bench.output.iterdir())

    def test_a_compile_that_leaves_no_file_is_a_failure(self, bench):
        bench.cli.outputs = {}
        with pytest.raises(BuildFailed, match="left nothing"):
            bench.build()
        assert not bench.record.exists()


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

    def test_anything_in_the_user_folder(self, bench):
        bench.build()
        (bench.project / "user" / "hardware").mkdir(parents=True)
        assert "is not empty" in refused(bench, "installed")

    def test_an_empty_user_folder_is_accepted(self, bench):
        (bench.project / "user").mkdir(parents=True)
        bench.build()

    def test_a_plan_with_a_library(self, bench, monkeypatch):
        plan = plan_in(str(bench.base))
        plan = dataclasses.replace(plan, pins=plan.pins + (Pin("library", "Some Library", "1.0"),))
        monkeypatch.setattr(build_run, "plan_bus_scan", lambda board, folder: plan)
        refused(bench, "pins")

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
        ["source", "copy", "build", "out", "data", "user", "cache", "home", "tmp"],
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
            "w/projects/bus-scan/data/packages",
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
        assert not list(bench.base.iterdir())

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
        assert "Move it away" in refused(bench, "source")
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
