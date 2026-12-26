"""
Tests for keeping a readings check's result (``accelerapp.firmware.readings_result``).

Every capture and every build here is made up: no board has run the sketch.
"""

import hashlib
import json
import os

import pytest
from click.testing import CliRunner

from accelerapp import __version__
from accelerapp.cli import main
from accelerapp.firmware.inputs import InputRefused, read_elf, read_program

from .test_firmware_bus_scan_result import sha256
from .test_firmware_readings import capture, line, minute


def make_build(elf, content=b" of a build", rest=b"\xff" * 40):
    """Write an ELF file and, beside it, the program made from it."""
    elf.write_bytes(b"\x7fELF" + content)
    # The ESP32 core has the ELF file's SHA-256 written at this offset.
    made_from = hashlib.sha256(elf.read_bytes()).digest()
    elf.with_suffix(".bin").write_bytes(bytes(0xB0) + made_from + rest)


@pytest.fixture
def elf(tmp_path):
    make_build(tmp_path / "sketch.ino.elf")
    return tmp_path / "sketch.ino.elf"


def run(elf, *options, between=(), save="readings.json", log_text=None):
    build = sha256(elf.read_bytes())
    log = elf.with_name("serial-1-qtpy.log")
    text = log_text or capture(line(1, elf=build), *between, line(2, elf=build))
    log.write_text(text, encoding="utf-8")
    given = ["readings-check", str(log), "--elf", str(elf), "--save", str(elf.with_name(save))]
    return CliRunner().invoke(main, [*given, *options])


class TestSave:
    def test_what_to_try_is_printed_before_the_reference(self, elf):
        lines = run(elf, "--pressure", "300", "400").output.splitlines()
        assert lines[-2].startswith("saved, ") and lines[-1] == "failed"
        assert any(text.startswith("what to try, for: ") for text in lines[:-2])

    @pytest.mark.parametrize("ranges, passed", [((), True), (("--pressure", "300", "400"), False)])
    def test_it_is_kept_with_what_it_judged(self, elf, ranges, passed):
        result = run(elf, "--json", *ranges)
        assert result.exit_code == (0 if passed else 1), result.output
        printed = json.loads(result.output)
        reference = printed.pop("reference")
        # What to try next is printed, and is no part of the result that is kept.
        assert list(printed)[-1] == "next_steps"
        assert (printed.pop("next_steps") == []) is passed
        kept = elf.with_name("readings.json").read_bytes()
        assert reference == {"kind": "test_result", "id": "readings.json", "sha256": sha256(kept)}
        document = json.loads(kept)
        assert list(document) == ["format", "accelerapp_version", "judged", "result"]
        assert document["format"] == "accelerapp-readings-result/1"
        assert document["accelerapp_version"] == __version__
        assert document["result"] == printed and printed["passed"] is passed
        files = {
            "capture": elf.with_name("serial-1-qtpy.log"),
            "elf": elf,
            "program": elf.with_name("sketch.ino.bin"),
        }
        assert document["judged"] == {
            key: {
                "name": path.name,
                "bytes": len(path.read_bytes()),
                "sha256": sha256(path.read_bytes()),
            }
            for key, path in files.items()
        }

    def test_hours_make_it_a_result_of_another_kind(self, elf):
        """A reader that knows only an ordinary result must not take a day for one."""
        text = capture(*minute(361, elf=sha256(elf.read_bytes())))
        kept = {}
        for name, hours in {"day.json": ["--hours", "1"], "minute.json": []}.items():
            assert run(elf, *hours, save=name, log_text=text).exit_code == 0
            kept[name] = json.loads(elf.with_name(name).read_bytes())
        assert [one["format"] for one in kept.values()] == [
            *("accelerapp-soak-result/1", "accelerapp-readings-result/1"),
        ]
        day, minutes = (one["result"] for one in kept.values())
        assert (day["hours"], day["since_start"]["seconds"]) == (1, 3650)
        assert set(day) - set(minutes) == {"hours", "since_start"}

    def test_the_reference_is_printed_as_text(self, elf):
        result = run(elf)
        kept = elf.with_name("readings.json").read_bytes()
        reference = {"kind": "test_result", "id": "readings.json", "sha256": sha256(kept)}
        assert result.output.splitlines()[-2:] == [
            f"saved, build record reference: {json.dumps(reference)}",
            "passed",
        ]

    def test_the_ranges_given_are_in_it(self, elf):
        run(elf, "--temperature", "20", "22.5")
        document = json.loads(elf.with_name("readings.json").read_bytes())
        assert {found["name"]: found["expected"] for found in document["result"]["quantities"]} == {
            "temperature": [20.0, 22.5],
            "humidity": None,
            "pressure": None,
        }

    def test_same_files_and_ranges_same_bytes(self, elf):
        kept = {}
        for name, ranges in {
            "first.json": (),
            "second.json": (),
            "third.json": ("--temperature", "20", "22.5"),
        }.items():
            assert run(elf, *ranges, save=name).exit_code == 0
            kept[name] = elf.with_name(name).read_bytes()
        assert kept["first.json"] == kept["second.json"] != kept["third.json"]

    def test_no_text_from_the_device_is_kept(self, elf):
        assert run(elf, between=["the device made this up"]).exit_code == 0
        assert b"made this up" in elf.with_name("serial-1-qtpy.log").read_bytes()
        assert b"made this up" not in elf.with_name("readings.json").read_bytes()

    def test_what_cannot_be_judged_is_not_kept(self, elf):
        result = run(elf, "--temperature", "30", "20")
        assert result.exit_code == 2 and "cannot be judged: temperature" in result.output
        assert not elf.with_name("readings.json").exists()

    def test_a_file_that_is_there_is_not_replaced(self, elf):
        elf.with_name("readings.json").write_bytes(b"older")
        # It is refused before the build is read.
        elf.with_suffix(".bin").unlink()
        result = run(elf)
        assert result.exit_code == 2
        assert "--save: readings.json is already there" in result.output
        assert elf.with_name("readings.json").read_bytes() == b"older"

    def test_a_result_that_cannot_be_saved_ends_with_2(self, elf, monkeypatch):
        def full(handle):
            raise OSError(28, "No space left on device")

        monkeypatch.setattr(os, "fsync", full)
        result = run(elf)
        assert result.exit_code == 2
        assert "--save: readings.json cannot be written: No space left on device" in result.output
        assert "passed" not in result.output.splitlines()
        assert not elf.with_name("readings.json").exists()


class TestBuild:
    """A kept result names the program that was flashed, not only its ELF file."""

    def test_it_has_to_be_given(self, elf):
        run(elf)
        log, save = elf.with_name("serial-1-qtpy.log"), elf.with_name("without.json")
        result = CliRunner().invoke(main, ["readings-check", str(log), "--save", str(save)])
        assert result.exit_code == 2 and "--save: needs --elf" in result.output
        assert not save.exists()

    def test_the_program_has_to_be_there(self, elf):
        elf.with_suffix(".bin").unlink()
        result = run(elf)
        assert result.exit_code == 2
        assert "--elf: " in result.output and "sketch.ino.bin cannot be read" in result.output
        assert not elf.with_name("readings.json").exists()

    @pytest.mark.parametrize("start, end", [(0xB0, 0xCF), (0xB1, 0xD0), (0, 0xB0), (0, 0)])
    def test_the_program_has_to_hold_the_whole_hash_at_its_place(self, elf, start, end):
        program = elf.with_suffix(".bin")
        whole = program.read_bytes()
        # Without the bytes that are left out, the hash is cut short or in another place.
        program.write_bytes(whole[start:end] if start == 0 else bytes(0xB0) + whole[start:end])
        with pytest.raises(InputRefused, match="does not hold the SHA-256 of sketch.ino.elf"):
            read_program(elf, read_elf(elf)["sha256"])

    def test_a_program_of_another_build(self, elf):
        elf.write_bytes(b"\x7fELF of a later build")
        result = run(elf)
        assert result.exit_code == 2
        assert "does not hold the SHA-256 of sketch.ino.elf" in result.output
        assert not elf.with_name("readings.json").exists()

    def test_long_files_are_hashed_whole(self, elf):
        make_build(elf, content=bytes(range(256)) * 9000, rest=bytes(range(255)) * 9000)
        program = elf.with_suffix(".bin")
        for path, found in {
            elf: read_elf(elf),
            program: read_program(elf, sha256(elf.read_bytes())),
        }.items():
            data = path.read_bytes()
            assert len(data) > 2 << 20
            assert found == {"name": path.name, "bytes": len(data), "sha256": sha256(data)}

    @pytest.mark.parametrize("data", [b"", b"\x7fEL", b"MZ\x90\x00"])
    def test_another_kind_of_file_is_no_elf_file(self, tmp_path, data):
        (tmp_path / "sketch.ino.elf").write_bytes(data)
        with pytest.raises(InputRefused, match="is not an ELF file"):
            read_elf(tmp_path / "sketch.ino.elf")
