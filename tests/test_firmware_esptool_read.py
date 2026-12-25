"""
Tests for the one place that starts esptool (docs/FLASH_COPY.md).

No board, no serial port and no esptool take part. The reader is given an
empty file named esptool, which is never started, and a stand-in that answers
in its place (tests/fake_esptool.py). The chip, its flash, the port name
PORT-FOR-TESTS and the hardware address the stand-in prints are all made up.

Every test that takes only ``bench`` reaches the module through ``bench.tool``,
so that the breakage run (test_firmware_flash_copy_breaks.py) can call it with
a changed copy of the module.
"""

from __future__ import annotations

import os
import subprocess
import sys
import time

import pytest

from . import fake_esptool, flash_copy_bench
from .flash_copy_bench import BLOCK, PIECE, PORT

MADE_UP_ADDRESS = "02:00:00:00:00:01"


@pytest.fixture
def bench(tmp_path):
    with flash_copy_bench.bench(tmp_path) as made:
        yield made


def _scratch(bench):
    return os.path.join(bench.folder, "scratch.tmp")


def _write(path, data):
    with open(path, "wb") as handle:
        handle.write(data)


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


# What may start, and how


def test_a_write_command_is_refused_and_nothing_starts(bench):
    bench.chip()
    reader = bench.reader()
    for command in (
        "write-flash",
        "erase-flash",
        "erase-region",
        "write_flash",
        "run",
        "read-mac",
        "",
        "read-flash --erase-all",
        "READ-FLASH",
    ):
        with pytest.raises(bench.tool.ReadRefused) as refused:
            reader.run(command, [0, bench.program], 60)
        assert str(refused.value).startswith("command: "), command
    assert bench.started == []
    assert bench.calls() == []


def test_the_commands_that_may_start_are_three(bench):
    assert tuple(bench.tool.READ_ONLY) == ("read-flash", "verify-flash", "flash-id")


def test_nothing_starts_unless_the_guard_names_the_port(bench):
    bench.chip()
    reader = bench.reader()
    guard = bench.tool.GUARD
    for value in (None, "", "ANOTHER-PORT", PORT.lower(), PORT + " "):
        if value is None:
            os.environ.pop(guard, None)
        else:
            os.environ[guard] = value
        with pytest.raises(bench.tool.ReadRefused) as refused:
            reader.run("flash-id", [], 60)
        assert str(refused.value).startswith(guard + ": "), value
    assert bench.started == []
    os.environ[guard] = PORT
    assert reader.run("flash-id", [], 60).code == 0
    assert len(bench.started) == 1


def test_the_program_has_to_be_esptool_by_its_full_path(bench):
    other = os.path.join(bench.folder, "esptool.py")
    _write(other, b"")
    folder = os.path.join(bench.folder, "folder", "esptool.exe")
    os.makedirs(folder)
    missing = os.path.join(bench.folder, "missing", "esptool")
    for program in ("esptool", "esptool.exe", other, folder, missing, sys.executable, ""):
        with pytest.raises(bench.tool.ReadRefused) as refused:
            bench.tool.Esptool(program, PORT, fake_esptool.CHIP, start=bench.play)
        assert str(refused.value).startswith("esptool: "), program
    assert bench.started == []


def test_a_port_or_chip_that_is_not_a_plain_word_is_refused(bench):
    for port in ("-p", "--port", "COM1 --erase-all", "", "a b", "COM1\n"):
        with pytest.raises(bench.tool.ReadRefused) as refused:
            bench.tool.Esptool(bench.program, port, fake_esptool.CHIP, start=bench.play)
        assert str(refused.value).startswith("port: "), port
    for chip in ("auto", "", "-c", "esp32s3 --no-stub", "esp32s3\n"):
        with pytest.raises(bench.tool.ReadRefused) as refused:
            bench.tool.Esptool(bench.program, PORT, chip, start=bench.play)
        assert str(refused.value).startswith("chip: "), chip
    assert bench.started == []


def test_the_command_line_that_is_started(bench):
    bench.chip()
    scratch = _scratch(bench)
    assert bench.reader().read_flash(0, BLOCK, scratch).result == "ok"
    assert len(bench.started) == 1
    argv, options = bench.started[0]
    assert argv == [
        bench.program,
        "--chip",
        "esp32s3",
        "--port",
        PORT,
        "read-flash",
        "0x0",
        "0x1000",
        scratch,
    ]
    assert options["stdin"] == subprocess.DEVNULL
    assert options["stdout"] == subprocess.PIPE
    assert options["stderr"] == subprocess.STDOUT
    assert "shell" not in options
    # A session of its own, so that the whole family can be ended. Windows has none.
    assert options.get("start_new_session", False) == (os.name != "nt")


def test_an_argument_is_a_number_or_a_full_path(bench):
    bench.chip()
    reader = bench.reader()
    for arguments in ([-1, BLOCK, _scratch(bench)], [0, BLOCK, "scratch.tmp"], [0, "--erase-all"]):
        with pytest.raises(bench.tool.ReadRefused) as refused:
            reader.run("read-flash", arguments, 60)
        assert str(refused.value).startswith("argument: "), arguments
    assert bench.started == []


def test_the_hardware_address_is_left_out(bench):
    bench.chip()
    run = bench.reader().run("flash-id", [], 60)
    assert run.code == 0
    assert MADE_UP_ADDRESS not in run.text
    assert "(left out)" in run.text


# What a read gives


def test_a_read_gives_the_bytes_and_removes_its_file(bench):
    flash = bench.chip()
    scratch = _scratch(bench)
    read = bench.reader().read_flash(3 * BLOCK, 2 * BLOCK, scratch)
    assert read.result == "ok"
    assert read.data == flash[3 * BLOCK : 5 * BLOCK]
    assert read.left_running is False
    assert not os.path.lexists(scratch)
    assert len(bench.calls("read-flash")) == 1


def test_a_read_stops_at_a_block_that_fills_whole_packets(bench):
    at = 5 * BLOCK
    flash = bench.chip(stoppers=((at, 62),))
    reader = bench.reader()
    scratch = _scratch(bench)
    whole = reader.read_flash(at, BLOCK, scratch)
    assert whole.result == "stopped"
    assert not os.path.lexists(scratch)
    # The same block in two parts: neither reply is a whole number of packets.
    first = reader.read_flash(at, BLOCK - 1, scratch)
    second = reader.read_flash(at + BLOCK - 1, 1, scratch)
    assert (first.result, second.result) == ("ok", "ok")
    assert first.data + second.data == flash[at : at + BLOCK]
    # A longer read that holds the block stops as well.
    assert reader.read_flash(0, 8 * BLOCK, scratch).result == "stopped"
    assert reader.read_flash(0, 5 * BLOCK, scratch).result == "ok"


def test_a_port_that_does_not_open_is_no_link(bench):
    flash = bench.chip()
    bench.set("no_link", 1)
    reader = bench.reader()
    scratch = _scratch(bench)
    assert reader.read_flash(0, BLOCK, scratch).result == "no-link"
    again = reader.read_flash(0, BLOCK, scratch)
    assert again.result == "ok"
    assert again.data == flash[:BLOCK]


def test_a_good_exit_with_a_short_file_is_not_ok(bench):
    bench.chip()
    bench.set("short", 1)
    scratch = _scratch(bench)
    read = bench.reader().read_flash(0, BLOCK, scratch)
    assert read.result == "other"
    assert "exit code 0 but the file has 4095 bytes, wanted 4096" in read.detail
    assert not os.path.lexists(scratch)


def test_a_good_exit_without_a_file_is_not_ok(bench):
    bench.chip()
    bench.set("nofile", 1)
    read = bench.reader().read_flash(0, BLOCK, _scratch(bench))
    assert read.result == "other"
    assert "exit code 0 but wrote no file" in read.detail


def test_a_scratch_file_that_is_already_there_is_refused(bench):
    bench.chip()
    scratch = _scratch(bench)
    _write(scratch, b"not mine")
    with pytest.raises(bench.tool.ReadRefused) as refused:
        bench.reader().read_flash(0, BLOCK, scratch)
    assert str(refused.value).startswith("scratch: ")
    assert bench.started == []
    assert _read(scratch) == b"not mine"


# The time limit


def test_a_run_at_its_time_limit_ends_the_family_then_the_program(bench):
    bench.chip()
    bench.hang = ("read-flash", "once")
    scratch = _scratch(bench)
    read = bench.reader().read_flash(0, BLOCK, scratch, seconds=1)
    assert read.result == "timed-out"
    assert bench.ended == [0]
    assert bench.kills == 1
    assert read.left_running is False
    assert not os.path.lexists(scratch)


def test_a_family_that_cannot_be_ended_still_ends_the_program(bench):
    """Review point A1: a failure to end the family used to leave esptool running."""
    bench.chip()
    bench.hang = ("read-flash", "once")
    failures = (
        FileNotFoundError("taskkill"),
        subprocess.TimeoutExpired("taskkill", 20),
        ProcessLookupError(),
        PermissionError(),
    )
    for number, failure in enumerate(failures, 1):

        def fails(pid, failure=failure):
            raise failure

        read = bench.reader(end_family=fails).read_flash(0, BLOCK, _scratch(bench), seconds=1)
        assert read.result == "timed-out", failure
        assert read.left_running is False
        assert bench.kills == number


def test_an_interrupt_ends_the_program_and_goes_on_up(bench):
    bench.chip()
    bench.hang = ("read-flash", "interrupt")
    scratch = _scratch(bench)
    with pytest.raises(KeyboardInterrupt):
        bench.reader().read_flash(0, BLOCK, scratch, seconds=1)
    assert bench.ended == [0]
    assert bench.kills == 1
    assert not os.path.lexists(scratch)


def test_a_family_that_stays_is_reported_as_left_running(bench):
    bench.chip()
    bench.hang = ("read-flash", "stuck")
    reader = bench.reader()
    reader.grace = 0.01
    read = reader.read_flash(0, BLOCK, _scratch(bench), seconds=1)
    assert read.result == "timed-out"
    assert read.left_running is True
    assert bench.ended == [0]
    assert bench.kills == 1


def test_the_family_of_no_program_is_not_ended(bench):
    """0 and 1 name no program of ours: on Linux they would name whole groups."""
    for pid in (1, 0, -1):
        with pytest.raises(ProcessLookupError):
            bench.tool.end_family_of(pid)


# The check and the size


def test_verify_says_matched_differs_or_unsure(bench):
    flash = bench.chip()
    reader = bench.reader()
    image = os.path.join(bench.folder, "image.bin")
    piece = os.path.join(bench.folder, "piece.bin")
    _write(image, flash)
    _write(piece, flash[PIECE : 2 * PIECE])
    assert reader.verify_flash(0, image).result == "matched"
    assert reader.verify_flash(PIECE, piece).result == "matched"
    assert reader.verify_flash(0, piece).result == "differs"
    changed = bytearray(flash)
    changed[1234] ^= 0x01
    _write(image, bytes(changed))
    assert reader.verify_flash(0, image).result == "differs"
    _write(image, flash)
    # Review point A3: both verdicts in one answer are no verdict.
    bench.set("both")
    assert reader.verify_flash(0, image).result == "unsure"
    bench.unset("both")
    bench.set("no_link", 1)
    assert reader.verify_flash(0, image).result == "unsure"
    assert reader.verify_flash(0, image).result == "matched"


def test_the_flash_size_is_read_from_the_answer(bench):
    bench.chip()
    reader = bench.reader()
    assert reader.flash_size().size == 4 * PIECE
    bench.set("no_size")
    assert reader.flash_size().size is None


# With the stand-in started as a program


def test_a_real_child_reads_end_to_end(bench):
    flash = bench.chip(stoppers=((5 * BLOCK, 62),))
    reader = bench.reader(start=bench.child)
    scratch = _scratch(bench)
    assert reader.flash_size().size == len(flash)
    read = reader.read_flash(0, BLOCK, scratch)
    assert read.result == "ok"
    assert read.data == flash[:BLOCK]
    assert reader.read_flash(5 * BLOCK, BLOCK, scratch).result == "stopped"
    image = os.path.join(bench.folder, "image.bin")
    _write(image, flash)
    assert reader.verify_flash(0, image).result == "matched"
    assert MADE_UP_ADDRESS not in reader.run("flash-id", [], 60).text
    assert bench.ended == []


def test_a_real_child_that_hangs_is_ended_with_what_it_started(bench):
    """The stand-in starts a program of its own that holds the output, as esptool.exe does."""
    bench.chip()
    bench.set("hang", 60)
    reader = bench.reader(start=bench.child, end_family=bench.tool.end_family_of)
    reader.grace = 10
    began = time.monotonic()
    read = reader.read_flash(0, BLOCK, _scratch(bench), seconds=6)
    took = time.monotonic() - began
    assert read.result == "timed-out"
    assert os.path.isfile(os.path.join(bench.store, fake_esptool.HUNG))
    # Had the stand-in's own program stayed, it would hold the output until its 60 seconds are over.
    assert read.left_running is False
    assert took < 30
