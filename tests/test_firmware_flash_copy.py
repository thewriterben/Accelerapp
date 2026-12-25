"""The copy of a board's flash, piece by piece, against a stand-in for esptool.

Nothing here talks to a board, starts esptool or opens a port. The flash is made up
(random bytes from a fixed seed), the port is a made-up name, and the reader of a bench
plays the stand-in in ``fake_esptool.py`` inside this process. What the numbers should
be is worked out by hand from the method in ``docs/FLASH_COPY.md``, not copied from a
run of the code.

The tests that take only ``bench`` reach the code through ``bench.tool`` and
``bench.copy``: ``test_firmware_flash_copy_breaks.py`` calls them again against copies
of the two modules that it has broken on purpose.
"""

from __future__ import annotations

import dataclasses
import hashlib
import json
import os
import sys

import pytest
from click.testing import CliRunner

from accelerapp import cli
from accelerapp.firmware import flash_copy

from . import fake_esptool, flash_copy_bench
from .flash_copy_bench import BLOCK, PIECE, PORT


@pytest.fixture
def bench(tmp_path):
    with flash_copy_bench.bench(tmp_path) as made:
        yield made


class CutOff(BaseException):
    """A run that is cut off. Not a KeyboardInterrupt: that one would end pytest itself."""


class _Wrapped:
    """A reader that passes everything on to another one; the classes below change one answer."""

    def __init__(self, reader):
        self._reader = reader

    def __getattr__(self, name):
        return getattr(self._reader, name)


class _OneByteShort(_Wrapped):
    """Every read says ok and comes back one byte short."""

    def read_flash(self, address, size, scratch, seconds=120.0):
        read = self._reader.read_flash(address, size, scratch, seconds)
        return dataclasses.replace(read, data=read.data[:-1])


class _EndsAt(_Wrapped):
    """The read that starts at one address reaches its time limit."""

    def __init__(self, reader, address):
        super().__init__(reader)
        self._address = address

    def read_flash(self, address, size, scratch, seconds=120.0):
        read = self._reader.read_flash(address, size, scratch, seconds)
        if address == self._address:
            return dataclasses.replace(read, result="timed-out", data=b"")
        return read


class _LeavesAFileInTheLock(_Wrapped):
    """The whole check leaves a file in the lock folder, so that the folder cannot be removed."""

    def __init__(self, reader, lock):
        super().__init__(reader)
        self._lock = lock

    def verify_flash(self, address, image, seconds=600.0):
        _write(os.path.join(self._lock, "in-the-way.txt"), b"")
        return self._reader.verify_flash(address, image, seconds)


def _read(path):
    with open(path, "rb") as handle:
        return handle.read()


def _write(path, data):
    with open(path, "wb") as handle:
        handle.write(data)


def _copied(bench, **chip):
    """A chip and a whole copy of it in pieces. The calls made so far are forgotten."""
    flash = bench.chip(**chip)
    assert bench.job().copy() == len(flash) // PIECE
    bench.forget_calls()
    return flash


def _values(records, key):
    return [record[key] for record in records if key in record]


def _gave_up(bench, run):
    """The words a run gives up with."""
    with pytest.raises(bench.copy.GiveUp) as gave_up:
        run()
    return str(gave_up.value)


# --- the parts that need no esptool at all -------------------------------------------


def test_a_size_is_read_as_a_person_writes_it():
    assert flash_copy.flash_size_from("16MB") == 16 * 1024 * 1024
    assert flash_copy.flash_size_from("512KB") == 512 * 1024
    assert flash_copy.flash_size_from("16777216") == 16777216
    assert flash_copy.flash_size_from("0x1000000") == 16777216
    assert flash_copy.flash_size_from(" 1MB ") == 4 * PIECE
    for word in ("", "big", "16GB", "1.5MB", "MB"):
        with pytest.raises(flash_copy.CopyRefused) as refused:
            flash_copy.flash_size_from(word)
        assert refused.value.field == "flash_size"


def test_a_job_needs_a_whole_number_of_pieces_and_a_folder(tmp_path):
    for size in (0, -PIECE, PIECE + 1, PIECE - BLOCK, True, "16MB", float(PIECE)):
        with pytest.raises(flash_copy.CopyRefused) as refused:
            flash_copy.Job(str(tmp_path), None, size)
        assert refused.value.field == "flash_size"
    with pytest.raises(flash_copy.CopyRefused) as refused:
        flash_copy.Job(str(tmp_path / "not-there"), None, PIECE)
    assert refused.value.field == "out"
    job = flash_copy.Job(str(tmp_path), None, 3 * PIECE)
    assert list(job.addresses()) == [0, PIECE, 2 * PIECE]


def test_a_reply_that_fills_whole_packets_is_told_by_counting():
    # 4,096 bytes, one more for each 0xC0 or 0xDB, two for the frame: 62 special bytes
    # give 4,160, which is 65 packets of 64.
    def block(c0, db=0):
        return bytes([0xC0]) * c0 + bytes([0xDB]) * db + bytes(BLOCK - c0 - db)

    assert flash_copy.escapes(b"\xc0\x00\xdb\xdb\x01") == 3
    for specials in (62, 126, 190):
        assert flash_copy.fills_whole_packets(block(specials))
    assert flash_copy.fills_whole_packets(block(31, 31))
    for specials in (0, 61, 63, 64, 125):
        assert not flash_copy.fills_whole_packets(block(specials))


def test_only_the_last_whole_read_of_a_piece_made_it():
    stopped = {"addr": 0, "size": PIECE, "result": "stopped"}
    split = {"split": 5 * BLOCK, "cut": [BLOCK - 1, 1]}
    good = {"addr": 0, "size": PIECE, "result": "ok"}
    records = [
        {"piece_start": 0},
        stopped,
        split,
        {"piece_start": 0},  # the run before was cut off, the piece starts again
        good,
        {"piece_read": 0},
        {"piece_start": PIECE},  # started and never read to its end
        {"split": PIECE + BLOCK, "cut": [BLOCK - 1, 1]},
    ]
    assert flash_copy.made_by(records) == {0: [good]}


# --- the copy ------------------------------------------------------------------------


def test_first_run_reads_every_piece(bench):
    planted = ((5 * BLOCK, 62), (63 * BLOCK, 62), (64 * BLOCK, 126), (200 * BLOCK, 190))
    flash = bench.chip(stoppers=planted)
    said = []
    job = bench.job(say=said.append)
    assert job.copy() == 4
    for address in job.addresses():
        assert _read(job.piece(address)) == flash[address : address + PIECE]
    assert sorted(_values(job.records(), "split")) == [address for address, _ in planted]
    assert _values(job.records(), "whole_after_cuts") == []
    assert len(bench.calls("flash-id")) == 1
    assert not os.path.lexists(job.lock)
    assert said[-1].startswith("4 of 4")


def test_a_second_run_reads_only_the_missing_piece(bench):
    flash = _copied(bench)
    job = bench.job()
    os.remove(job.piece(2 * PIECE))
    assert job.copy() == 1
    assert len(bench.calls("read-flash")) == 1
    assert _read(job.piece(2 * PIECE)) == flash[2 * PIECE : 3 * PIECE]
    bench.forget_calls()
    assert bench.job().copy() == 0
    assert bench.calls() == []


def test_a_piece_that_is_too_short_is_read_again(bench):
    flash = _copied(bench)
    job = bench.job()
    _write(job.piece(PIECE), flash[PIECE : 2 * PIECE - 1])
    assert job.copy() == 1
    assert _read(job.piece(PIECE)) == flash[PIECE : 2 * PIECE]


def test_a_port_that_does_not_answer_is_tried_again(bench):
    flash = _copied(bench)
    job = bench.job()
    os.remove(job.piece(0))
    bench.set("no_link", 2)
    assert job.copy() == 1
    assert len(bench.calls("read-flash")) == 3
    assert len(bench.waits) == 2
    assert _read(job.piece(0)) == flash[:PIECE]


def test_a_port_that_never_answers_ends_the_run(bench):
    bench.chip()
    bench.set("no_link", 100)
    job = bench.job()
    assert "did not answer 6 times" in _gave_up(bench, job.copy)
    assert len(bench.calls("read-flash")) == 6
    assert len(bench.waits) == 5  # none after the last try
    assert bench.in_parts() == ["attempts.jsonl"]
    assert not os.path.lexists(job.lock)


def test_a_block_that_always_stops_is_named(bench):
    bench.chip()
    bench.set("dead", 5 * BLOCK + 7)
    words = _gave_up(bench, bench.job().copy)
    assert "stops however it is read" in words
    assert hex(5 * BLOCK) in words


def test_a_one_off_stop_ends_in_a_whole_read_of_the_block(bench):
    # One read stops for no reason that the bytes show. The halving then ends at the last
    # block of the piece, and this one stops at every cut: it has to be read whole again.
    flash = bench.chip(odd=(63 * BLOCK,))
    bench.set("glitch", 1)
    job = bench.job()
    assert job.copy() == 4
    assert _read(job.piece(0)) == flash[:PIECE]
    assert _values(job.records(), "whole_after_cuts") == [63 * BLOCK]
    assert _values(job.records(), "split") == []


def test_a_read_that_ends_well_with_a_short_file_is_not_kept(bench):
    bench.chip()
    bench.set("short", 1)
    assert "but the file has" in _gave_up(bench, bench.job().copy)
    assert bench.in_parts() == ["attempts.jsonl"]


def test_a_piece_of_the_wrong_length_is_not_written(bench):
    bench.chip()
    job = bench.job(reader=_OneByteShort(bench.reader()))
    assert "came out with %d bytes" % (PIECE - 1) in _gave_up(bench, job.copy)
    assert bench.in_parts() == ["attempts.jsonl"]


def test_the_limit_on_stopped_reads_holds(bench):
    bench.chip(stoppers=((5 * BLOCK, 62),))
    job = bench.job()
    job.max_stops = 2
    assert "more than 2 reads stopped" in _gave_up(bench, job.copy)


def test_the_time_limit_holds(bench):
    bench.chip()
    job = bench.job()
    job.max_seconds = -1
    assert "time limit" in _gave_up(bench, job.copy)
    assert bench.calls("read-flash") == []


def test_a_read_at_its_time_limit_ends_the_copy(bench):
    bench.chip()
    bench.hang = ("read-flash", "once")
    job = bench.job()
    assert "did not end within 120 seconds" in _gave_up(bench, job.copy)
    assert bench.ended == [0]
    assert bench.kills == 1
    assert not os.path.lexists(job.lock)


def test_a_leftover_program_keeps_the_lock(bench):
    bench.chip()
    bench.hang = ("read-flash", "stuck")
    reader = bench.reader()
    reader.grace = 0.01
    job = bench.job(reader=reader)
    words = _gave_up(bench, job.copy)
    assert "could not be ended" in words
    assert job.lock in words
    assert os.path.isdir(job.lock)
    bench.hang = None
    assert "seems to be running" in _gave_up(bench, bench.job().copy)


def test_a_lock_keeps_copy_and_finish_out(bench):
    _copied(bench)
    job = bench.job()
    os.mkdir(job.lock)
    for run in (bench.job().copy, bench.job().finish):
        assert "seems to be running" in _gave_up(bench, run)
    assert bench.calls() == []
    assert os.path.isdir(job.lock)
    assert not os.path.lexists(job.image)


def test_half_a_line_in_the_log_spoils_nothing_after_it(bench):
    _copied(bench)
    job = bench.job()
    os.remove(job.piece(2 * PIECE))
    with open(job.log, "ab") as handle:
        handle.write(b'{"piece_start": 5242')  # a run that was cut off in the middle of a line
    assert bench.job().copy() == 1
    reader = bench.job()
    records = reader.records()
    assert reader.unreadable == 1
    assert _values(records, "piece_start").count(2 * PIECE) == 2
    assert bench.job().finish()["log_lines_unreadable"] == 1


def test_another_flash_size_than_the_chips_is_refused(bench):
    bench.chip()
    job = bench.copy.Job(bench.out, bench.reader(), 8 * PIECE, pause=0.0)
    job.sleep = bench.waits.append
    with pytest.raises(bench.copy.CopyRefused) as refused:
        job.copy()
    assert refused.value.field == "flash_size"
    assert len(bench.calls("flash-id")) == 1
    assert bench.calls("read-flash") == []
    assert bench.in_parts() == []
    assert not os.path.lexists(job.lock)


def test_a_chip_that_names_no_size_is_not_read(bench):
    bench.chip()
    bench.set("no_size")
    assert "did not say how large" in _gave_up(bench, bench.job().copy)
    assert bench.calls("read-flash") == []


def test_copy_refuses_an_earlier_log_before_reading(bench):
    bench.chip()
    for name in (bench.copy.KEPT_LOG, bench.copy.REPORT):
        _write(bench.path(name), b"{}\n")
        words = _gave_up(bench, bench.job().copy)
        assert "in the way" in words
        assert name in words
        os.remove(bench.path(name))
    assert bench.calls() == []
    assert bench.in_parts() == []


def test_links_in_the_folder_are_refused(bench):
    _copied(bench)
    job = bench.job()
    target = os.path.join(bench.folder, "elsewhere.bin")
    for link in (job.unchecked, job.image, job.piece(PIECE)):
        if os.path.lexists(link):
            os.remove(link)
        try:
            os.symlink(target, link)
        except (OSError, NotImplementedError, AttributeError):
            pytest.skip("this system lets this user make no symbolic link")
        try:
            for run in (bench.job().copy, bench.job().finish):
                with pytest.raises(bench.copy.CopyRefused) as refused:
                    run()
                assert refused.value.field == "out"
                assert "is a link" in str(refused.value)
        finally:
            os.remove(link)
    assert bench.calls() == []
    assert not os.path.lexists(target)  # nothing was written through a link
    assert not os.path.lexists(job.lock)


def test_a_junction_in_place_of_the_parts_folder_is_refused(bench):
    if os.name != "nt":
        pytest.skip("a junction is a thing of Windows")
    import _winapi

    bench.chip()
    job = bench.job()
    elsewhere = os.path.join(bench.folder, "elsewhere")
    os.mkdir(elsewhere)
    try:
        _winapi.CreateJunction(elsewhere, job.parts)
    except OSError:
        pytest.skip("this system lets this user make no junction")
    try:
        for run in (bench.job().copy, bench.job().finish):
            with pytest.raises(bench.copy.CopyRefused) as refused:
                run()
            assert refused.value.field == "out"
            assert "is a link" in str(refused.value)
        assert os.listdir(elsewhere) == []
        assert bench.calls() == []
    finally:
        os.rmdir(job.parts)


# --- the finish ----------------------------------------------------------------------


def test_finish_refuses_while_a_piece_is_missing(bench):
    _copied(bench)
    job = bench.job()
    os.remove(job.piece(PIECE))
    words = _gave_up(bench, bench.job().finish)
    assert "pieces are missing" in words
    assert hex(PIECE) in words
    assert bench.calls() == []
    assert not os.path.lexists(job.unchecked)


def test_finish_refuses_while_an_earlier_log_is_in_the_way(bench):
    _copied(bench)
    earlier = bench.path(bench.copy.KEPT_LOG)
    _write(earlier, b"an earlier log\n")
    assert "in the way" in _gave_up(bench, bench.job().finish)
    assert bench.calls() == []
    assert _read(earlier) == b"an earlier log\n"


def test_finish_names_the_file_and_reports(bench):
    # One block that stops, in the first piece: 13 reads for that piece (5 stopped, 8 ok)
    # and one for each of the other three.
    flash = _copied(bench, stoppers=((5 * BLOCK, 62),))
    job = bench.job()
    _write(os.path.join(job.parts, "notes.txt"), b"mine\n")
    _write(os.path.join(job.parts, "piece_extra.bin"), b"mine too\n")
    report = bench.job().finish()
    assert _read(job.image) == flash
    assert report["bytes"] == len(flash) == 4 * PIECE
    assert report["sha256"] == hashlib.sha256(flash).hexdigest()
    assert (report["reads"], report["reads_ok"], report["reads_stopped"]) == (16, 11, 5)
    assert (report["reads_no_link"], report["reads_other"]) == (0, 0)
    assert (report["blocks"], report["blocks_not_blank"]) == (256, 256)
    assert report["last_block_not_blank"] == "0xff000"
    assert report["pieces"] == 4
    assert not report["pieces_without_a_read_record"]
    assert report["blocks_predicted_to_stop"] == ["0x5000"]
    assert report["blocks_read_in_two_parts"] == ["0x5000"]
    assert report["blocks_read_whole_after_cuts"] == []
    assert report["split_but_not_predicted"] == []
    assert report["predicted_but_not_split"] == []
    assert report["prediction_matches"] is True
    assert report["finished_after_an_interrupted_finish"] is False
    assert report["log_lines_unreadable"] == 0
    assert report["notes"] == []
    assert report["left_in_parts_folder"] == ["notes.txt", "piece_extra.bin"]
    assert json.loads(_read(job.report_file).decode("utf-8"))["sha256"] == report["sha256"]
    kept = _read(job.kept_log).decode("utf-8").splitlines()
    assert len([line for line in kept if '"result"' in line]) == 16
    names = (bench.copy.IMAGE, bench.copy.KEPT_LOG, bench.copy.REPORT, bench.copy.PARTS)
    assert sorted(os.listdir(bench.out)) == sorted(names)
    assert bench.in_parts() == ["notes.txt", "piece_extra.bin"]
    assert len(bench.calls("flash-id")) == 1
    assert len(bench.calls("verify-flash")) == 1
    assert bench.calls("read-flash") == []


def test_a_whole_check_that_did_not_run_removes_nothing(bench):
    _copied(bench)
    bench.set("no_link", 1)
    job = bench.job()
    assert "did not run to its end" in _gave_up(bench, job.finish)
    assert len(bench.calls("verify-flash")) == 1
    assert not os.path.lexists(job.image)
    assert all(job.has(address) for address in job.addresses())
    assert bench.job().finish()["bytes"] == 4 * PIECE


def test_two_verdicts_in_one_answer_are_no_match(bench):
    _copied(bench)
    bench.set("both")
    job = bench.job()
    assert "did not run to its end" in _gave_up(bench, job.finish)
    assert not os.path.lexists(job.image)
    bench.unset("both")
    assert bench.job().finish()["bytes"] == 4 * PIECE


def test_a_changed_piece_is_named_removed_and_read_again(bench):
    flash = _copied(bench)
    job = bench.job()
    changed = bytearray(flash[2 * PIECE : 3 * PIECE])
    changed[100] ^= 0xFF
    _write(job.piece(2 * PIECE), bytes(changed))
    words = _gave_up(bench, bench.job().finish)
    assert "NOT match" in words
    assert hex(2 * PIECE) in words
    assert len(bench.calls("verify-flash")) == 5  # the whole file, then each piece
    assert not os.path.lexists(job.image)
    assert [job.has(address) for address in job.addresses()] == [True, True, False, True]
    assert bench.job().copy() == 1
    assert _read(job.piece(2 * PIECE)) == flash[2 * PIECE : 3 * PIECE]
    assert bench.job().finish()["sha256"] == hashlib.sha256(flash).hexdigest()
    assert _read(job.image) == flash


def test_a_whole_file_that_differs_while_every_piece_matches(bench):
    _copied(bench)
    bench.set("differs", 1)
    job = bench.job()
    assert "although every piece matches" in _gave_up(bench, job.finish)
    assert len(bench.calls("verify-flash")) == 5
    assert all(job.has(address) for address in job.addresses())
    assert not os.path.lexists(job.image)
    assert bench.job().finish()["bytes"] == 4 * PIECE


def test_a_cut_short_finish_is_checked_again(bench):
    flash = _copied(bench)
    job = bench.job()

    def cut_off():
        raise CutOff()

    job.tidy = cut_off
    with pytest.raises(CutOff):
        job.finish()
    assert _read(job.image) == flash
    assert not os.path.lexists(job.lock)

    changed = bytearray(flash)
    changed[7] ^= 0xFF
    _write(job.image, bytes(changed))
    bench.forget_calls()
    assert "does NOT match the chip now" in _gave_up(bench, bench.job().finish)
    assert len(bench.calls("verify-flash")) == 1
    assert _read(job.image) == bytes(changed)  # nothing was removed
    assert all(job.has(address) for address in job.addresses())

    _write(job.image, flash)
    report = bench.job().finish()
    assert report["finished_after_an_interrupted_finish"] is True
    assert report["sha256"] == hashlib.sha256(flash).hexdigest()
    assert (report["reads"], report["reads_ok"]) == (4, 4)
    assert not os.path.lexists(job.parts)
    assert not os.path.lexists(job.lock)


def test_a_checked_copy_is_not_read_or_finished_again(bench):
    flash = _copied(bench)
    bench.job().finish()
    bench.forget_calls()
    for run in (bench.job().copy, bench.job().finish):
        assert "already a checked copy" in _gave_up(bench, run)
    assert bench.calls() == []
    assert _read(bench.job().image) == flash


def test_a_foreign_file_does_not_make_finish_check_again(bench):
    _copied(bench)
    bench.job().finish()
    job = bench.job()
    os.mkdir(job.parts)
    _write(os.path.join(job.parts, "notes.txt"), b"mine\n")
    bench.forget_calls()
    assert "already a checked copy" in _gave_up(bench, bench.job().finish)
    assert bench.calls() == []


def test_a_lock_that_cannot_be_removed_is_a_note(bench):
    flash = _copied(bench)
    job = bench.job()
    job.reader = _LeavesAFileInTheLock(job.reader, job.lock)
    report = job.finish()
    assert _read(job.image) == flash
    assert len(report["notes"]) == 1
    assert "could not be removed" in report["notes"][0]
    assert job.lock in report["notes"][0]
    assert "seems to be running" in _gave_up(bench, bench.job().finish)


def test_the_report_counts_only_reads_that_made_a_piece(bench):
    # Two reads stop for no reason that the bytes show, so the first run cuts block 31 in
    # two. Then that run ends before its piece is whole, and the piece is thrown away. The
    # second run reads the piece in one go. The file that is checked holds no byte from the
    # first run, so the report names no block read in two parts.
    bench.chip()
    bench.set("glitch", 2)
    first = bench.job(reader=_EndsAt(bench.reader(), PIECE // 2))
    assert "did not end within" in _gave_up(bench, first.copy)
    assert _values(first.records(), "split") == [31 * BLOCK]
    assert bench.in_parts() == ["attempts.jsonl"]
    assert bench.job().copy() == 4
    report = bench.job().finish()
    assert report["blocks_read_in_two_parts"] == []
    assert report["split_but_not_predicted"] == []
    assert report["prediction_matches"] is True
    # every read of both runs is still counted: 10 in the first, 4 in the second
    assert (report["reads"], report["reads_ok"], report["reads_stopped"]) == (14, 11, 2)


def test_a_stop_that_was_not_predicted_is_named(bench):
    bench.chip()
    bench.set("glitch", 1)
    assert bench.job().copy() == 4
    report = bench.job().finish()
    assert report["blocks_predicted_to_stop"] == []
    assert report["blocks_read_in_two_parts"] == [hex(63 * BLOCK)]
    assert report["split_but_not_predicted"] == [hex(63 * BLOCK)]
    assert report["predicted_but_not_split"] == []
    assert report["prediction_matches"] is False
    assert (report["reads"], report["reads_ok"], report["reads_stopped"]) == (12, 11, 1)


def test_the_bench_numbers_on_a_flash_like_the_boards(bench):
    # The one board that was copied: 16 MiB, three blocks whose reply fills whole packets,
    # all three in the piece at 0xC0000. That piece takes 26 reads (10 stopped), each of
    # the other 63 takes one.
    stoppers = ((0xC9000, 62), (0xD9000, 190), (0xDE000, 62))
    flash = bench.chip(pieces=64, stoppers=stoppers)
    assert bench.job().copy() == 64
    report = bench.job().finish()
    assert report["bytes"] == 16777216
    assert (report["blocks"], report["pieces"]) == (4096, 64)
    assert (report["reads"], report["reads_ok"], report["reads_stopped"]) == (89, 79, 10)
    assert report["blocks_predicted_to_stop"] == ["0xc9000", "0xd9000", "0xde000"]
    assert report["blocks_read_in_two_parts"] == ["0xc9000", "0xd9000", "0xde000"]
    assert report["prediction_matches"] is True
    assert report["blocks_not_blank"] == flash_copy_bench.FILLED * PIECE // BLOCK
    assert report["last_block_not_blank"] == "0x1ff000"
    assert len(bench.calls("flash-id")) == 2
    assert len(bench.calls("read-flash")) == 89
    assert len(bench.calls("verify-flash")) == 1
    assert _read(bench.path(bench.copy.IMAGE)) == flash


# --- the two commands ----------------------------------------------------------------


def _arguments(bench, command, size="1MB"):
    return [
        command,
        "--esptool",
        bench.program,
        "--port",
        PORT,
        "--chip",
        fake_esptool.CHIP,
        "--flash-size",
        size,
        "--out",
        bench.out,
    ]


def _json(result):
    """What a command printed. Notes and progress come first and hold no brace."""
    return json.loads(result.output[result.output.index("{") :])


@pytest.fixture
def played(bench, monkeypatch):
    """The commands get the reader of the bench in place of one that starts esptool."""
    monkeypatch.setattr(cli, "Esptool", lambda program, port, chip: bench.reader())
    return bench


def test_the_two_commands_copy_and_finish(played):
    flash = played.chip()
    copied = CliRunner().invoke(cli.main, _arguments(played, "flash-copy"))
    assert copied.exit_code == 0, copied.output
    assert _json(copied) == {"pieces_read": 4, "pieces": 4, "notes": []}
    finished = CliRunner().invoke(cli.main, _arguments(played, "flash-copy-finish"))
    assert finished.exit_code == 0, finished.output
    assert _json(finished)["sha256"] == hashlib.sha256(flash).hexdigest()
    assert _read(played.path(flash_copy.IMAGE)) == flash


def test_a_program_that_is_not_esptool_is_refused_by_the_command(bench):
    bench.chip()
    arguments = _arguments(bench, "flash-copy")
    arguments[2] = sys.executable
    result = CliRunner().invoke(cli.main, arguments)
    assert result.exit_code == 2, result.output
    assert "refused" in result.output
    assert bench.started == []
    assert bench.calls() == []


def test_the_command_starts_nothing_without_the_guard(played, monkeypatch):
    played.chip()
    monkeypatch.delenv(played.tool.GUARD)
    result = CliRunner().invoke(cli.main, _arguments(played, "flash-copy"))
    assert result.exit_code == 2, result.output
    assert "refused" in result.output
    assert played.tool.GUARD in result.output
    assert played.started == []
    assert not os.path.lexists(played.path(flash_copy.LOCK))


def test_finish_by_command_gives_up_while_pieces_are_missing(played):
    played.chip()
    result = CliRunner().invoke(cli.main, _arguments(played, "flash-copy-finish"))
    assert result.exit_code == 1, result.output
    assert "pieces are missing" in result.output
    assert played.started == []


def test_a_size_that_is_no_size_is_refused_by_the_command(played):
    played.chip()
    result = CliRunner().invoke(cli.main, _arguments(played, "flash-copy", size="lots"))
    assert result.exit_code == 2, result.output
    assert "refused" in result.output
    assert played.started == []
