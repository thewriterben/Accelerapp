"""
Tests for the firmware build plan (``accelerapp.firmware.build_plan``).

Every board id, core, library, version and sketch name in this file is made
up for the tests ("examplevendor", "Example Sensor Library", ...), except those
of the ESP32 core, which the package index and the bus scan sketches need. None of
the made-up ones is real, and none should be copied into a manifest.

The refusal tests assert on ``BuildPlanRefused.field``, not only on the
refusal: the module checks most values twice (once by its own rule, once by
the last check on the finished command), and the field is what shows that the
value was stopped by its own rule.
"""

import ast
import dataclasses
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import pytest
import yaml
from click.testing import CliRunner

from accelerapp.cli import main
from accelerapp.firmware import build_plan
from accelerapp.firmware.build_plan import (
    BuildPlanRefused,
    Pin,
    display_lines,
    flash_command,
    plan_build,
    plan_bus_scan,
)

# Made-up values; see the module docstring.
WORK = "A:\\studio-work\\firmware"
PROJECT = "example-project"
CORE = "examplevendor:examplearch"
BOARD = CORE + ":exampleboard"
PORT = "COM7"
SKETCH = "example-sketch/example-sketch.ino"
OUT = WORK + "\\projects\\" + PROJECT + "\\out"
CONFIG = WORK + "\\projects\\" + PROJECT + "\\arduino-cli.yaml"

#: The strings the task names, each tried alone and on the end of a good value.
INJECTED = ["; calc", "$(calc)", "`calc`", "'", '"', "\n"]
#: Values that begin with a hyphen, tried as the whole value.
LEADING_DASH = [
    "-x",
    "--additional-urls",
    "--build-property",
    "--additional-urls=https://example.invalid/index.json",
    "--build-property=example.flag=1",
]


def firmware(**changes):
    """A ``firmware`` block with the nine keys ``$defs/firmware`` requires.

    ``build_plan`` reads ``framework``, ``sketch``, ``core`` and ``libraries``;
    the other five hold placeholders.
    """
    block = {
        "source": None,
        "framework": "arduino",
        "board": "U1",
        "sketch": SKETCH,
        "core": {"name": CORE, "version": "1.2.3"},
        "libraries": [{"name": "Example Sensor Library", "version": "4.5.6"}],
        "secrets": None,
        "flash_method": "usb-serial",
        "tests": [{"kind": "boot-banner", "expect": "example"}],
    }
    block.update(changes)
    return block


def library(name="Example Sensor Library", version="4.5.6"):
    return {"name": name, "version": version}


def refused(field, call, *arguments):
    """Assert that the call is refused, and refused for this input."""
    with pytest.raises(BuildPlanRefused) as caught:
        call(*arguments)
    assert caught.value.field == field, str(caught.value)
    return caught.value


def with_injections(good):
    """Each named string alone, and on the end of a value that is accepted."""
    return INJECTED + [good + text for text in INJECTED] + LEADING_DASH


# ---------------------------------------------------------------------------
# What a plan holds
# ---------------------------------------------------------------------------


class TestPlan:
    def test_compile_call(self):
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        assert plan.compile_arguments == (
            "arduino-cli",
            "compile",
            "--config-file",
            CONFIG,
            "--fqbn",
            BOARD,
            "--build-path",
            WORK + "\\projects\\" + PROJECT + "\\build",
            "--output-dir",
            OUT,
            WORK + "\\projects\\" + PROJECT + "\\copy\\example-sketch\\example-sketch.ino",
        )
        assert plan.output_folder == OUT
        assert plan.config_path == CONFIG

    def test_pins_are_the_core_then_each_library_in_order(self):
        block = firmware(libraries=[library("Example B", "2.0"), library("Example A", "1.0.0.1")])
        plan = plan_build(block, BOARD, WORK, PROJECT)
        assert plan.pins == (
            Pin("core", CORE, "1.2.3"),
            Pin("library", "Example B", "2.0"),
            Pin("library", "Example A", "1.0.0.1"),
        )

    def test_no_libraries(self):
        plan = plan_build(firmware(libraries=None), BOARD, WORK, PROJECT)
        assert plan.pins == (Pin("core", CORE, "1.2.3"),)

    def test_configuration_file_keeps_every_folder_under_the_work_folder(self):
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        config = yaml.safe_load(plan.config_text)
        paths = [
            config["directories"]["data"],
            config["directories"]["downloads"],
            config["directories"]["user"],
            config["build_cache"]["path"],
        ]
        assert len(set(paths)) == 4
        for path in paths:
            assert path.startswith(WORK + "\\"), path
        assert sorted(config["directories"]) == ["data", "downloads", "user"]

    def test_configuration_file_names_no_package_index_and_no_unsafe_install(self):
        config = yaml.safe_load(plan_build(firmware(), BOARD, WORK, PROJECT).config_text)
        assert config["board_manager"] == {"additional_urls": [], "enable_unsafe_install": False}
        assert config["library"] == {"enable_unsafe_install": False}
        assert sorted(config) == [
            "board_manager",
            "build_cache",
            "directories",
            "library",
            "metrics",
            "updater",
        ]

    def test_plan_is_plain_data(self):
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        data = json.loads(json.dumps(plan.as_dict()))
        assert data["compile_arguments"] == list(plan.compile_arguments)
        assert data["pins"][0] == {"kind": "core", "name": CORE, "version": "1.2.3"}
        assert sorted(data) == [
            "board_id",
            "compile_arguments",
            "config_path",
            "config_text",
            "copy_folder",
            "environment",
            "index_address",
            "output_folder",
            "pins",
            "project_id",
            "source_folder",
            "work_folder",
        ]

    def test_plan_cannot_be_changed_after_it_is_made(self):
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        with pytest.raises(dataclasses.FrozenInstanceError):
            plan.output_folder = "C:\\elsewhere"

    def test_same_inputs_same_plan(self):
        assert plan_build(firmware(), BOARD, WORK, PROJECT) == plan_build(
            firmware(), BOARD, WORK, PROJECT
        )

    @pytest.mark.parametrize(
        "sketch", ["example-sketch", SKETCH, "a/b/c/d/e/f/g/h.ino", "Example_1/x.y.ino"]
    )
    def test_sketch_names_that_are_accepted(self, sketch):
        plan = plan_build(firmware(sketch=sketch), BOARD, WORK, PROJECT)
        assert plan.compile_arguments[-1] == (
            WORK + "\\projects\\" + PROJECT + "\\copy\\" + sketch.replace("/", "\\")
        )

    @pytest.mark.parametrize("version", ["1.2", "1.2.3", "1.2.3.4", "0.0.1", "123456.0"])
    def test_versions_that_are_pins(self, version):
        block = firmware(core={"name": CORE, "version": version}, libraries=[library("X", version)])
        plan = plan_build(block, BOARD, WORK, PROJECT)
        assert [pin.version for pin in plan.pins] == [version, version]


class TestSourceAndCopy:
    def test_the_pinned_source_is_named_by_no_call(self):
        # A core may write into the folder it compiles; the ESP32 core does.
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        assert plan.source_folder == WORK + "\\projects\\" + PROJECT + "\\source"
        assert plan.copy_folder == WORK + "\\projects\\" + PROJECT + "\\copy"
        assert not [text for text in plan.compile_arguments if plan.source_folder in text]
        assert plan.compile_arguments[-1].startswith(plan.copy_folder + "\\")
        assert plan.source_folder not in plan.config_text


class TestEnvironment:
    def test_every_variable(self):
        project = WORK + "\\projects\\" + PROJECT
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        assert plan.as_dict()["environment"] == {
            "remove_prefix": "ARDUINO_",
            "set": {
                "TEMP": project + "\\tmp",
                "TMP": project + "\\tmp",
                "TMPDIR": project + "\\tmp",
                "HOME": project + "\\home",
                "USERPROFILE": project + "\\home",
                "LOCALAPPDATA": project + "\\home\\AppData\\Local",
                "APPDATA": project + "\\home\\AppData\\Roaming",
                "SOURCE_DATE_EPOCH": "1577836800",
            },
        }

    def test_the_build_time_is_the_start_of_2020(self):
        when = datetime.fromtimestamp(int(build_plan.FIXED_BUILD_TIME), timezone.utc)
        assert when.isoformat() == "2020-01-01T00:00:00+00:00"

    def test_no_folder_is_used_for_two_things(self):
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        config = yaml.safe_load(plan.config_text)
        environment = dict(plan.environment)
        folders = [
            *config["directories"].values(),
            config["build_cache"]["path"],
            plan.compile_arguments[7],  # --build-path
            plan.output_folder,
            plan.source_folder,
            plan.copy_folder,
            environment["TEMP"],
            environment["USERPROFILE"],
        ]
        assert len(set(folders)) == len(folders) == 10
        for one in folders:
            assert not [other for other in folders if other.startswith(one + "\\")]


class TestPackageIndex:
    ADDRESS = "https://espressif.github.io/arduino-esp32/package_esp32_index.json"

    def plan(self, core):
        block = firmware(core={"name": core, "version": "4.0.0"})
        return plan_build(block, core + ":exampleboard", WORK, PROJECT)

    def test_the_esp32_core(self):
        plan = self.plan("esp32:esp32")
        assert plan.index_address == self.ADDRESS
        config = yaml.safe_load(plan.config_text)
        assert config["board_manager"]["additional_urls"] == [self.ADDRESS]
        # It is in the configuration file and in no command.
        assert not [text for text in plan.compile_arguments if "http" in text]

    @pytest.mark.parametrize("core", [CORE, "esp32:other", "other:esp32"])
    def test_any_other_core_has_none_and_the_plan_says_so(self, core):
        plan = self.plan(core)
        assert plan.as_dict()["index_address"] is None
        assert yaml.safe_load(plan.config_text)["board_manager"]["additional_urls"] == []


class TestBusScanPlan:
    #: The sketch for each board. The last id is that of the module on the XIAO
    #: Robot Board, which has none of its own.
    SKETCHES = {
        "esp32:esp32:adafruit_qtpy_esp32s3_nopsram": "bus_scan_qtpy_esp32s3",
        "esp32:esp32:adafruit_qtpy_esp32s3_n4r2": "bus_scan_qtpy_esp32s3",
        "esp32:esp32:XIAO_ESP32S3_Plus": "bus_scan_xiao_robot_board",
    }
    BOARDS = list(SKETCHES)

    @pytest.mark.parametrize(("board", "sketch"), SKETCHES.items())
    def test_each_board(self, board, sketch):
        plan = plan_bus_scan(board, WORK)
        assert plan.pins == (Pin("core", "esp32:esp32", "4.0.0"),)
        assert plan.board_id == board
        assert plan.project_id == "bus-scan"
        assert plan.compile_arguments[-1] == WORK + "\\projects\\bus-scan\\copy\\" + sketch
        assert plan.index_address == TestPackageIndex.ADDRESS
        assert_accounted_for(plan.compile_arguments, WORK, {board})

    @pytest.mark.parametrize("name", sorted(set(SKETCHES.values())))
    def test_each_sketch_is_in_the_package_under_that_name(self, name):
        folder = Path(build_plan.__file__).parent / "test_sketches" / name
        assert [path.name for path in folder.iterdir()] == [name + ".ino"]

    @pytest.mark.parametrize(
        "board",
        [
            "esp32:esp32:esp32s3",
            "esp32:esp32:XIAO_ESP32S3",  # the module without "Plus"
            "esp32:esp32:XIAO_ESP32S3_PLUS",  # the board's name in the core, not its id
            BOARD,
        ],
    )
    def test_any_other_board(self, board):
        reason = refused("board_id", plan_bus_scan, board, WORK).reason
        assert reason.endswith(" or ".join(self.BOARDS))

    @pytest.mark.parametrize("board", ["", None, BOARDS[0] + ":CDCOnBoot=default"])
    def test_what_is_not_a_board_id(self, board):
        refused("board_id", plan_bus_scan, board, WORK)

    def test_the_work_folder_is_checked(self):
        refused("work_folder", plan_bus_scan, self.BOARDS[0], "C:\\work")

    def test_a_project_cannot_take_its_folders(self):
        error = refused("project_id", plan_build, firmware(), BOARD, WORK, "bus-scan")
        assert "kept for the bus scan test sketches" in error.reason

    def test_its_flash_command(self):
        plan = plan_bus_scan(self.BOARDS[0], WORK)
        command = flash_command(plan.board_id, PORT, plan.output_folder, WORK, plan.project_id)
        assert command[-1] == plan.output_folder


class TestDataFolder:
    """The folder of the installed core: one for every plan that pins that version."""

    def of(self, plan):
        return yaml.safe_load(plan.config_text)["directories"]["data"]

    def test_every_project_and_the_bus_scan_share_one(self):
        board = TestBusScanPlan.BOARDS[0]
        block = firmware(core={"name": "esp32:esp32", "version": "4.0.0"})
        plans = [plan_build(block, board, WORK, name) for name in (PROJECT, "another-project")]
        folders = [self.of(plan) for plan in (*plans, plan_bus_scan(board, WORK))]
        assert folders == 3 * [WORK + "\\core\\esp32-esp32-4.0.0"]

    def test_another_core_or_version_has_another(self):
        cores = [
            ("examplevendor:examplearch", "1.2.3"),
            ("examplevendor:examplearch", "1.2.4"),
            ("examplevendor:otherarch", "1.2.3"),
            ("othervendor:examplearch", "1.2.3"),
        ]
        folders = []
        for name, version in cores:
            block = firmware(core={"name": name, "version": version})
            folders.append(self.of(plan_build(block, name + ":exampleboard", WORK, PROJECT)))
        assert folders == [
            WORK + "\\core\\examplevendor-examplearch-1.2.3",
            WORK + "\\core\\examplevendor-examplearch-1.2.4",
            WORK + "\\core\\examplevendor-otherarch-1.2.3",
            WORK + "\\core\\othervendor-examplearch-1.2.3",
        ]


class TestFlashCommand:
    def test_upload_call(self):
        assert flash_command(BOARD, PORT, OUT, WORK, PROJECT) == [
            "arduino-cli",
            "upload",
            "--config-file",
            CONFIG,
            "--fqbn",
            BOARD,
            "--port",
            PORT,
            "--input-dir",
            OUT,
        ]

    def test_takes_the_folder_the_plan_named(self):
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        command = flash_command(
            plan.board_id, PORT, plan.output_folder, plan.work_folder, plan.project_id
        )
        assert command[-1] == plan.output_folder
        assert command[3] == plan.config_path

    def test_display_is_one_quoted_argument_per_line(self):
        command = flash_command(BOARD, PORT, OUT, WORK, PROJECT)
        lines = display_lines(command)
        assert len(lines) == len(command)
        assert lines == ["'" + argument + "'" for argument in command]
        for line in lines:
            assert "\n" not in line
            assert line.count("'") == 2

    @pytest.mark.parametrize("port", ["COM1", "COM3", "COM12", "COM256", "COM999"])
    def test_ports_that_are_accepted(self, port):
        assert flash_command(BOARD, port, OUT, WORK, PROJECT)[7] == port


# ---------------------------------------------------------------------------
# Refusals
# ---------------------------------------------------------------------------


class TestRefusesWorkFolderOnC:
    @pytest.mark.parametrize(
        "folder",
        [
            "C:\\studio-work\\firmware",
            "c:\\studio-work\\firmware",
            "C:\\Users\\Example\\AppData\\Local\\Temp\\firmware",
            "C:\\x",
        ],
    )
    def test_drive_c(self, folder):
        refused("work_folder", plan_build, firmware(), BOARD, folder, PROJECT)
        out = folder + "\\projects\\" + PROJECT + "\\out"
        refused("work_folder", flash_command, BOARD, PORT, out, folder, PROJECT)

    @pytest.mark.parametrize("letter", list("BDEFGXYZbdfz"))
    def test_any_drive_but_a(self, letter):
        # Only drive A is accepted: a drive nobody thought of is refused, not let through.
        folder = letter + ":\\studio-work\\firmware"
        error = refused("work_folder", plan_build, firmware(), BOARD, folder, PROJECT)
        assert "drive " + letter.upper() + ":" in error.reason
        out = folder + "\\projects\\" + PROJECT + "\\out"
        refused("work_folder", flash_command, BOARD, PORT, out, folder, PROJECT)

    @pytest.mark.parametrize("letter", ["A", "a"])
    def test_drive_a(self, letter):
        folder = letter + ":\\studio-work\\firmware"
        plan = plan_build(firmware(), BOARD, folder, PROJECT)
        assert plan.work_folder == folder
        for argument in plan.compile_arguments:
            assert argument in LITERALS or argument == BOARD or argument.startswith(folder + "\\")

    def test_the_reason_names_drive_c(self):
        error = refused("work_folder", plan_build, firmware(), BOARD, "C:\\x", PROJECT)
        assert error.reason == "drive C: is not drive A, the only drive this project builds on"


class TestRefusesWorkFolderShape:
    """A folder whose drive cannot be read from its text is refused too."""

    @pytest.mark.parametrize(
        "folder", ["A:\\studio work\\firmware", "A:\\studio\\firm ware", "A:\\studio ", " A:\\x"]
    )
    def test_a_space(self, folder):
        # The ESP32 core's link step failed under such a folder on 2026-12-21.
        error = refused("work_folder", plan_build, firmware(), BOARD, folder, PROJECT)
        assert "holds a space" in error.reason

    @pytest.mark.parametrize(
        "folder",
        [
            "studio\\firmware",  # relative: lands on the current drive
            "\\studio\\firmware",  # rooted, no drive: the current drive
            "C:studio",  # drive-relative
            "A:studio",
            "A:",
            "A:\\",
            "A:\\studio\\",
            "A:\\\\studio",
            "A:/studio/firmware",
            "/tmp/firmware",
            "\\\\localhost\\C$\\studio",
            "\\\\?\\C:\\studio",
            "A:\\studio\\..\\..\\Users",
            "A:\\studio\\.\\firmware",
            "A:\\studio\\..",
            "%TEMP%\\firmware",
            "~\\firmware",
            "A:\\studio\\firmware:stream",
            "A:\\studio\\firmware.",
            "A:\\studio\\firmware ",
            "A:\\studio\\ firmware",
            "A:\\studio\\-firmware",
            "AB:\\studio",
            "1:\\studio",
            "",
            None,
            Path("A:/studio"),
        ],
    )
    def test_shape(self, folder):
        refused("work_folder", plan_build, firmware(), BOARD, folder, PROJECT)
        refused("work_folder", flash_command, BOARD, PORT, OUT, folder, PROJECT)

    @pytest.mark.parametrize("text", INJECTED + LEADING_DASH)
    def test_named_strings(self, text):
        folders = [text, WORK + "\\" + text]
        if text in INJECTED:
            folders.append(WORK + text)
        for folder in folders:
            refused("work_folder", plan_build, firmware(), BOARD, folder, PROJECT)
            refused("work_folder", flash_command, BOARD, PORT, OUT, folder, PROJECT)

    def test_a_hyphen_inside_a_folder_name_is_a_path_not_an_option(self):
        # "firmware--build-property" is a legal folder name. As an argument it
        # begins with the drive letter, so nothing can read it as an option.
        folder = WORK + "--build-property"
        plan = plan_build(firmware(), BOARD, folder, PROJECT)
        for argument in plan.compile_arguments:
            assert argument in LITERALS or not argument.startswith("-")

    def test_length(self):
        longest = "A:\\" + "x" * 60 + "\\" + "y" * 56
        assert len(longest) == 120
        assert plan_build(firmware(), BOARD, longest, PROJECT).work_folder == longest
        refused("work_folder", plan_build, firmware(), BOARD, longest + "y", PROJECT)

    def test_thirteen_folder_names(self):
        assert plan_build(firmware(), BOARD, "A:" + "\\x" * 12, PROJECT)
        refused("work_folder", plan_build, firmware(), BOARD, "A:" + "\\x" * 13, PROJECT)

    @pytest.mark.parametrize(
        "folder", ["A:\\studio\\NUL", "A:\\CON\\firmware", "A:\\studio\\com1.txt", "A:\\aux"]
    )
    def test_windows_device_names(self, folder):
        refused("work_folder", plan_build, firmware(), BOARD, folder, PROJECT)

    @pytest.mark.parametrize(
        "name, said", [("NUL", "'NUL' is a"), ("com1.txt", "'com1.txt' begins with a")]
    )
    def test_only_a_bare_device_name_is_called_one(self, name, said):
        with pytest.raises(BuildPlanRefused) as caught:
            plan_build(firmware(), BOARD, f"A:\\studio\\{name}", PROJECT)
        assert caught.value.reason == f"{said} Windows device name"


class TestRefusesPort:
    @pytest.mark.parametrize(
        "port",
        [
            "COM3\n",  # the plan's ^COM\d+$ accepts this with re.match
            "COM3\r",
            "COM3\x00",
            "COM\uff13",  # a full-width digit: \d accepts it
            "COM\u0663",  # an Arabic-Indic digit
            "COM3; calc",
            "COM3 --additional-urls x",
            "COM0",
            "COM01",
            "COM1000",
            "COM",
            "COM-3",
            "com3",
            " COM3",
            "COM3 ",
            "LPT1",
            "/dev/ttyUSB0",
            "\\\\.\\COM3",
            "",
            None,
            3,
        ]
        + with_injections("COM3"),
    )
    def test_port(self, port):
        refused("port", flash_command, BOARD, port, OUT, WORK, PROJECT)


class TestRefusesBoardId:
    BAD = with_injections(BOARD) + [
        CORE,  # two parts
        BOARD + ":example=1",  # board options
        BOARD + ":",
        CORE + ":",
        ":" + BOARD,
        "Examplevendor:examplearch:exampleboard",
        "examplevendor:examplearch:example board",
        "examplevendor:examplearch:example/board",
        "examplevendor:examplearch:" + "b" * 65,
        "v" * 33 + ":examplearch:exampleboard",
        "",
        None,
        ["examplevendor", "examplearch", "exampleboard"],
    ]

    @pytest.mark.parametrize("board", BAD)
    def test_plan(self, board):
        refused("board_id", plan_build, firmware(), board, WORK, PROJECT)

    @pytest.mark.parametrize("board", BAD)
    def test_flash(self, board):
        refused("board_id", flash_command, board, PORT, OUT, WORK, PROJECT)

    def test_longest_board_name_is_accepted(self):
        board = CORE + ":" + "b" * 64
        assert plan_build(firmware(), board, WORK, PROJECT).board_id == board

    def test_board_of_another_core(self):
        other = "othervendor:examplearch:exampleboard"
        error = refused("board_id", plan_build, firmware(), other, WORK, PROJECT)
        assert CORE in error.reason


class TestRefusesProjectId:
    BAD = with_injections(PROJECT) + [
        "Example-Project",
        "example_project",
        "example project",
        "example.project",
        "p" * 65,
        "..",
        "../x",
        "a/b",
        "a\\b",
        "com1",
        "nul",
        "",
        None,
        7,
    ]

    @pytest.mark.parametrize("project", BAD)
    def test_plan(self, project):
        refused("project_id", plan_build, firmware(), BOARD, WORK, project)

    @pytest.mark.parametrize("project", BAD)
    def test_flash(self, project):
        refused("project_id", flash_command, BOARD, PORT, OUT, WORK, project)

    def test_longest_id_is_accepted(self):
        assert plan_build(firmware(), BOARD, WORK, "p" * 64).project_id == "p" * 64


class TestRefusesSketchName:
    @pytest.mark.parametrize(
        "sketch",
        with_injections(SKETCH)
        + with_injections("example-sketch")
        + [
            "../example.ino",
            "example/../../x.ino",
            "/example/x.ino",
            "example\\x.ino",
            "C:x.ino",
            "example//x.ino",
            "example/",
            "example/x.cpp",
            "example/.hidden",
            "example sketch/x.ino",
            "a/b/c/d/e/f/g/h/i.ino",  # nine names
            "/".join(["s" * 31] * 8),  # eight names, 255 characters: the limit
            "nul/x.ino",
            "example/com1.ino",
            "",
            None,
        ],
    )
    def test_sketch(self, sketch):
        if sketch == "/".join(["s" * 31] * 8):
            assert plan_build(firmware(sketch=sketch), BOARD, WORK, PROJECT)
            sketch = sketch + "s"
        refused("firmware.sketch", plan_build, firmware(sketch=sketch), BOARD, WORK, PROJECT)


class TestRefusesLibraryName:
    @pytest.mark.parametrize(
        "name",
        with_injections("Example Sensor Library")
        + [
            "Example@4.5.6",  # arduino-cli's own name@version form
            "Example/Library",
            "Example\\Library",
            " Example",
            "Example ",
            "Example.",
            "L" * 65,
            "",
            None,
        ],
    )
    def test_name(self, name):
        block = firmware(libraries=[library(name)])
        refused("firmware.libraries[0].name", plan_build, block, BOARD, WORK, PROJECT)

    def test_longest_name_is_accepted(self):
        block = firmware(libraries=[library("L" * 64)])
        assert plan_build(block, BOARD, WORK, PROJECT).pins[1].name == "L" * 64

    def test_the_second_library_is_checked_too(self):
        block = firmware(libraries=[library(), library("Other; calc")])
        refused("firmware.libraries[1].name", plan_build, block, BOARD, WORK, PROJECT)

    def test_listed_twice(self):
        block = firmware(libraries=[library(), library("example sensor library", "9.9.9")])
        refused("firmware.libraries[1].name", plan_build, block, BOARD, WORK, PROJECT)

    @pytest.mark.parametrize("libraries", [[], "Example Sensor Library", {}, 0])
    def test_not_a_list(self, libraries):
        block = firmware(libraries=libraries)
        refused("firmware.libraries", plan_build, block, BOARD, WORK, PROJECT)

    def test_entry_not_an_object(self):
        block = firmware(libraries=["Example Sensor Library"])
        refused("firmware.libraries[0]", plan_build, block, BOARD, WORK, PROJECT)


NOT_PINS = [
    None,
    "",
    "latest",
    "1",
    "1.2.x",
    "^1.2.3",
    ">=1.2",
    "1.2.3-rc1",
    "1.2.3.4.5",
    "v1.2.3",
    "1.2.3\n",
    " 1.2.3",
    "1234567.0",
    1.2,
    "*",
]


class TestRefusesUnpinned:
    @pytest.mark.parametrize("version", NOT_PINS)
    def test_core(self, version):
        block = firmware(core={"name": CORE, "version": version})
        error = refused("firmware.core.version", plan_build, block, BOARD, WORK, PROJECT)
        assert error.reason.startswith("not pinned")

    @pytest.mark.parametrize("version", NOT_PINS)
    def test_library(self, version):
        block = firmware(libraries=[library(version=version)])
        error = refused("firmware.libraries[0].version", plan_build, block, BOARD, WORK, PROJECT)
        assert error.reason.startswith("not pinned")

    def test_core_with_no_version_key(self):
        block = firmware(core={"name": CORE})
        refused("firmware.core.version", plan_build, block, BOARD, WORK, PROJECT)

    def test_library_with_no_version_key(self):
        block = firmware(libraries=[{"name": "Example Sensor Library"}])
        refused("firmware.libraries[0].version", plan_build, block, BOARD, WORK, PROJECT)

    @pytest.mark.parametrize("core", [None, CORE, CORE + "@1.2.3", []])
    def test_core_not_an_object(self, core):
        refused("firmware.core", plan_build, firmware(core=core), BOARD, WORK, PROJECT)

    @pytest.mark.parametrize(
        "name", with_injections(CORE) + ["examplevendor", "Examplevendor:examplearch", "", None]
    )
    def test_core_name(self, name):
        block = firmware(core={"name": name, "version": "1.2.3"})
        refused("firmware.core.name", plan_build, block, BOARD, WORK, PROJECT)


class TestRefusesForbiddenOptions:
    """``--additional-urls`` and ``--build-property`` are never generated."""

    @pytest.mark.parametrize(
        "option",
        [
            "--additional-urls",
            "--build-property",
            "--additional-urls=https://example.invalid/index.json",
            "--build-property=example.flag=1",
            "--build-property=x",
            "--additional-urls=x",
            # No other option is generated either; these are ones the manual lists.
            "--board-options",
            "--upload-property",
            "--upload-field",
            "--library",
            "--libraries",
            "--programmer",
            "--profile",
            "--config-dir",
            "--input-file",
            "-v",
            "-",
            "--",
        ],
    )
    def test_a_command_holding_one_is_refused(self, option):
        compile_call = list(plan_build(firmware(), BOARD, WORK, PROJECT).compile_arguments)
        upload_call = flash_command(BOARD, PORT, OUT, WORK, PROJECT)
        for command in (compile_call, upload_call):
            for extra in ([option], [option, "x"]):
                refused("arguments", display_lines, command + extra)
                refused("arguments", display_lines, command[:2] + extra + command[2:])

    def test_an_option_of_the_other_command_is_refused(self):
        compile_call = list(plan_build(firmware(), BOARD, WORK, PROJECT).compile_arguments)
        upload_call = flash_command(BOARD, PORT, OUT, WORK, PROJECT)
        check = build_plan._checked_arguments
        assert check(compile_call, build_plan._COMPILE_FLAGS) == tuple(compile_call)
        assert check(upload_call, build_plan._UPLOAD_FLAGS) == tuple(upload_call)
        refused("arguments", check, upload_call, build_plan._COMPILE_FLAGS)
        refused("arguments", check, compile_call, build_plan._UPLOAD_FLAGS)

    @pytest.mark.parametrize("key", ["additional_urls", "build_property", "build_properties"])
    def test_a_firmware_block_cannot_ask_for_one(self, key):
        block = firmware(**{key: ["example.flag=1"]})
        refused("firmware", plan_build, block, BOARD, WORK, PROJECT)

    def test_neither_is_in_anything_generated(self):
        plan = plan_build(firmware(), BOARD, WORK, PROJECT)
        upload_call = flash_command(BOARD, PORT, OUT, WORK, PROJECT)
        assert build_plan.NEVER_GENERATED == ("--additional-urls", "--build-property")
        for name in build_plan.NEVER_GENERATED:
            assert name not in build_plan._COMPILE_FLAGS + build_plan._UPLOAD_FLAGS
            assert name not in plan.compile_arguments
            assert name not in upload_call
            assert name not in plan.config_text
        assert yaml.safe_load(plan.config_text)["board_manager"]["additional_urls"] == []


class TestRefusesOtherCharacters:
    """The last check on a command: the stated character set, whatever came before."""

    @pytest.mark.parametrize(
        "argument",
        INJECTED
        + ["x" + text for text in INJECTED]
        + [
            "a b",
            "a&b",
            "a|b",
            "a>b",
            "a<b",
            "a^b",
            "a%b%",
            "a*",
            "a?",
            "a=b",
            "a,b",
            "a/b",
            "a\tb",
            "",
        ]
        + [None, 7],
    )
    def test_argument(self, argument):
        refused("arguments", display_lines, ["arduino-cli", "compile", argument])


class TestRefusesBinaryPath:
    @pytest.mark.parametrize(
        "path",
        [
            OUT + "\\example-sketch.ino.bin",  # a file in it: slice 1 names the folder only
            OUT + "\\",
            OUT + "\\..\\..\\other-project\\out",
            OUT.lower(),
            OUT.replace("\\", "/"),
            WORK + "\\projects\\other-project\\out",
            WORK + "\\projects\\" + PROJECT + "\\build",
            WORK,
            "out",
            "C:\\Windows\\System32\\calc.exe",
            "A:\\elsewhere\\firmware.bin",
            OUT + "; calc",
            OUT + "\n",
            "--input-file",
            "",
            None,
            Path(OUT),
        ],
    )
    def test_a_path_this_tool_did_not_name(self, path):
        refused("binary_path", flash_command, BOARD, PORT, path, WORK, PROJECT)

    def test_the_folder_of_another_work_folder(self):
        other = "A:\\other-work"
        refused("binary_path", flash_command, BOARD, PORT, OUT, other, PROJECT)


class TestRefusesFirmwareBlock:
    @pytest.mark.parametrize("block", [None, "arduino", [], 0])
    def test_no_firmware_block(self, block):
        # ``firmware`` is null in every project manifest read on 2026-12-16.
        refused("firmware", plan_build, block, BOARD, WORK, PROJECT)

    def test_unknown_key(self):
        refused("firmware", plan_build, firmware(profile="x"), BOARD, WORK, PROJECT)

    @pytest.mark.parametrize("framework", [None, "platformio", "Arduino", "arduino ", ["arduino"]])
    def test_framework(self, framework):
        block = firmware(framework=framework)
        refused("firmware.framework", plan_build, block, BOARD, WORK, PROJECT)


# ---------------------------------------------------------------------------
# Every argument is accounted for
# ---------------------------------------------------------------------------

#: Written out here, not read from the module: the whole list of fixed words.
LITERALS = frozenset(
    [
        "arduino-cli",
        "compile",
        "upload",
        "--config-file",
        "--fqbn",
        "--build-path",
        "--output-dir",
        "--port",
        "--input-dir",
    ]
)
#: This file's own statement of the character set an argument may hold.
SAFE = re.compile(r"[A-Za-z0-9 :\\._-]+")


def kind(argument, work_folder, enumerated):
    """``literal``, ``enumerated``, ``path``, or ``None`` for anything else."""
    if argument in LITERALS:
        return "literal"
    if argument in enumerated:
        return "enumerated"
    if argument.startswith(work_folder + "\\"):
        names = argument[len(work_folder) + 1 :].split("\\")
        if all(name and name not in (".", "..") and not name.startswith("-") for name in names):
            return "path"
    return None


def assert_accounted_for(command, work_folder, enumerated):
    for argument in command:
        assert SAFE.fullmatch(argument), argument
        assert kind(argument, work_folder, enumerated) is not None, argument
        if argument.startswith("-"):
            assert argument in LITERALS, argument


WORK_FOLDERS = [WORK, "A:\\x", "a:\\Studio_1\\fw.d\\a-b", "A:" + "\\x" * 12]


class TestEveryArgumentIsAccountedFor:
    @pytest.mark.parametrize("work", WORK_FOLDERS)
    @pytest.mark.parametrize("sketch", ["example-sketch", SKETCH, "a/b/c/d/e/f/g/h.ino"])
    def test_compile_call(self, work, sketch):
        plan = plan_build(firmware(sketch=sketch), BOARD, work, PROJECT)
        kinds = [kind(argument, work, {BOARD}) for argument in plan.compile_arguments]
        assert kinds == [
            "literal",  # arduino-cli
            "literal",  # compile
            "literal",  # --config-file
            "path",
            "literal",  # --fqbn
            "enumerated",
            "literal",  # --build-path
            "path",
            "literal",  # --output-dir
            "path",
            "path",  # the sketch
        ]
        assert_accounted_for(plan.compile_arguments, work, {BOARD})

    @pytest.mark.parametrize("work", WORK_FOLDERS)
    @pytest.mark.parametrize("port", ["COM1", "COM42", "COM999"])
    def test_upload_call(self, work, port):
        out = work + "\\projects\\" + PROJECT + "\\out"
        command = flash_command(BOARD, port, out, work, PROJECT)
        kinds = [kind(argument, work, {BOARD, port}) for argument in command]
        assert kinds == [
            "literal",  # arduino-cli
            "literal",  # upload
            "literal",  # --config-file
            "path",
            "literal",  # --fqbn
            "enumerated",
            "literal",  # --port
            "enumerated",
            "literal",  # --input-dir
            "path",
        ]
        assert_accounted_for(command, work, {BOARD, port})

    def test_a_literal_is_never_taken_from_an_input(self):
        # A project called "compile" and a sketch called "upload" are paths, not words.
        plan = plan_build(firmware(sketch="upload"), BOARD, WORK, "compile")
        assert plan.compile_arguments.count("compile") == 1
        assert "upload" not in plan.compile_arguments
        assert plan.compile_arguments[-1] == WORK + "\\projects\\compile\\copy\\upload"

    HOSTILE = (
        INJECTED
        + [PROJECT + text for text in INJECTED]
        + LEADING_DASH
        + ["", " ", ".", "..", "..\\..", "C:\\x", "%TEMP%", "a b", "x", "COM3", "1.2.3", "A:\\x"]
    )

    @pytest.mark.parametrize("value", HOSTILE)
    @pytest.mark.parametrize(
        "position",
        [
            "sketch",
            "core_name",
            "core_version",
            "library_name",
            "library_version",
            "board",
            "work",
            "project",
        ],
    )
    def test_plan_is_refused_or_accounted_for(self, position, value):
        given = {
            "sketch": SKETCH,
            "core_name": CORE,
            "core_version": "1.2.3",
            "library_name": "Example Sensor Library",
            "library_version": "4.5.6",
            "board": BOARD,
            "work": WORK,
            "project": PROJECT,
        }
        given[position] = value
        block = firmware(
            sketch=given["sketch"],
            core={"name": given["core_name"], "version": given["core_version"]},
            libraries=[library(given["library_name"], given["library_version"])],
        )
        try:
            plan = plan_build(block, given["board"], given["work"], given["project"])
        except BuildPlanRefused:
            return
        assert_accounted_for(plan.compile_arguments, given["work"], {BOARD})
        config = yaml.safe_load(plan.config_text)
        for path in list(config["directories"].values()) + [config["build_cache"]["path"]]:
            assert kind(path, given["work"], set()) == "path", path
        for name, value in plan.environment:
            if name != "SOURCE_DATE_EPOCH":
                assert kind(value, given["work"], set()) == "path", (name, value)
        for path in (plan.source_folder, plan.copy_folder):
            assert kind(path, given["work"], set()) == "path", path

    @pytest.mark.parametrize("value", HOSTILE)
    @pytest.mark.parametrize("position", ["board", "port", "binary", "work", "project"])
    def test_flash_is_refused_or_accounted_for(self, position, value):
        given = {"board": BOARD, "port": PORT, "binary": OUT, "work": WORK, "project": PROJECT}
        given[position] = value
        try:
            command = flash_command(
                given["board"], given["port"], given["binary"], given["work"], given["project"]
            )
        except BuildPlanRefused:
            return
        # Only a value this file itself holds to be good may be the enumerated one.
        assert given["board"] == BOARD
        assert re.fullmatch(r"COM[1-9][0-9]{0,2}", given["port"])
        assert_accounted_for(command, given["work"], {BOARD, given["port"]})


# ---------------------------------------------------------------------------
# The module runs nothing
# ---------------------------------------------------------------------------


class TestModuleRunsNothing:
    def test_it_imports_nothing_that_runs_a_program_or_opens_a_file(self):
        tree = ast.parse(Path(build_plan.__file__).read_text(encoding="utf-8"))
        imported = set()
        called = set()
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                imported.update(alias.name for alias in node.names)
            elif isinstance(node, ast.ImportFrom):
                imported.add(node.module)
            elif isinstance(node, ast.Call) and isinstance(node.func, ast.Name):
                called.add(node.func.id)
        assert imported == {"__future__", "re", "dataclasses", "typing", "yaml"}
        assert not called & {"open", "exec", "eval", "compile", "__import__", "input"}


# ---------------------------------------------------------------------------
# The commands
# ---------------------------------------------------------------------------


def write_manifest(folder, **changes):
    document = {
        "schema_version": 1,
        "id": PROJECT,
        "name": "Example project",
        "firmware": firmware(),
    }
    document.update(changes)
    path = folder / "example-project.json"
    path.write_text(json.dumps(document), encoding="utf-8")
    return str(path)


class TestCommands:
    def test_firmware_plan_prints_the_plan(self, tmp_path):
        manifest = write_manifest(tmp_path)
        result = CliRunner().invoke(
            main, ["firmware-plan", manifest, "--board-id", BOARD, "--work-folder", WORK]
        )
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == plan_build(firmware(), BOARD, WORK, PROJECT).as_dict()

    def test_bus_scan_plan_prints_the_plan(self):
        board = TestBusScanPlan.BOARDS[1]
        result = CliRunner().invoke(
            main, ["bus-scan-plan", "--board-id", board, "--work-folder", WORK]
        )
        assert result.exit_code == 0, result.output
        assert json.loads(result.output) == plan_bus_scan(board, WORK).as_dict()

    def test_bus_scan_plan_for_another_board(self):
        result = CliRunner().invoke(
            main, ["bus-scan-plan", "--board-id", BOARD, "--work-folder", WORK]
        )
        assert result.exit_code == 1
        assert "refused: board_id" in result.output

    def test_firmware_plan_with_no_firmware_block(self, tmp_path):
        # The shape of every project manifest read on 2026-12-16: "firmware": null.
        manifest = write_manifest(tmp_path, firmware=None)
        result = CliRunner().invoke(
            main, ["firmware-plan", manifest, "--board-id", BOARD, "--work-folder", WORK]
        )
        assert result.exit_code != 0
        assert "no firmware block" in result.output
        assert "arduino-cli" not in result.output

    def test_the_project_name_is_not_read(self, tmp_path):
        manifest = write_manifest(tmp_path, name="Example; calc")
        result = CliRunner().invoke(
            main, ["firmware-plan", manifest, "--board-id", BOARD, "--work-folder", WORK]
        )
        assert result.exit_code == 0, result.output
        assert "calc" not in result.output

    def test_a_project_id_holding_a_command_is_refused(self, tmp_path):
        manifest = write_manifest(tmp_path, id="example; calc")
        result = CliRunner().invoke(
            main, ["firmware-plan", manifest, "--board-id", BOARD, "--work-folder", WORK]
        )
        assert result.exit_code != 0
        assert "refused: project_id" in result.output
        assert "compile" not in result.output

    def test_firmware_plan_with_a_file_that_is_not_json(self, tmp_path):
        path = tmp_path / "broken.json"
        path.write_text("{", encoding="utf-8")
        result = CliRunner().invoke(
            main, ["firmware-plan", str(path), "--board-id", BOARD, "--work-folder", WORK]
        )
        assert result.exit_code != 0
        assert "is not JSON" in result.output

    def test_firmware_plan_with_a_file_that_is_not_a_manifest(self, tmp_path):
        path = tmp_path / "list.json"
        path.write_text("[]", encoding="utf-8")
        result = CliRunner().invoke(
            main, ["firmware-plan", str(path), "--board-id", BOARD, "--work-folder", WORK]
        )
        assert result.exit_code != 0
        assert "is not a project manifest" in result.output

    def flash(self, **changes):
        options = {
            "--board-id": BOARD,
            "--port": PORT,
            "--binary-path": OUT,
            "--work-folder": WORK,
            "--project-id": PROJECT,
        }
        options.update(changes)
        arguments = ["flash-command"]
        for name, value in options.items():
            arguments.append(name + "=" + value)
        return CliRunner().invoke(main, arguments)

    def test_a_projects_id_alone_is_not_given_an_upload_call(self):
        result = self.flash()
        assert result.exit_code != 0
        assert result.output == (
            "Error: refused: project_id: 'example-project' is not 'bus-scan'. The call for a "
            "project's sketch needs the project's manifest and the kept result of its bus scan\n"
        )

    def test_a_device_string_holding_a_command_is_refused(self):
        result = self.flash(**{"--port": "COM3; calc"})
        assert result.exit_code != 0
        assert "refused: port" in result.output
        assert "'arduino-cli'" not in result.output
        assert "upload" not in result.output

    def test_a_binary_path_this_tool_did_not_name_is_refused(self):
        result = self.flash(**{"--binary-path": "A:\\elsewhere\\firmware.bin"})
        assert result.exit_code != 0
        assert "refused: binary_path" in result.output
        assert "'arduino-cli'" not in result.output
