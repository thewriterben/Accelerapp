# Flash copy

Before a project's own firmware goes on a board, `accelerapp flash-copy` and
`accelerapp flash-copy-finish` keep a copy of everything the board's flash holds, so
that what the board was delivered with is not lost at the first upload. They read
with Espressif's esptool and check the finished file against the chip. They write
nothing to the chip: of esptool's commands only `flash-id`, `read-flash` and
`verify-flash` can start. `BUS_SCAN.md`, "What a first run still needs", names the
bench step of the Robot Board that this is.

The copy is made in pieces, because one read of the whole flash does not get through
with esptool 5.3.1 over the chip's own USB connection (see "The fault").

**One board has been copied this way, on 2026-12-24, by the scripts these two
commands were made from. No board has run the commands themselves.** Their tests
use a stand-in for esptool that opens no port. "What was measured on one board" is
about that one copy, and "What the tests show" about the rest.

## The fault

esptool first loads a small helper program into the chip's memory, which it calls
the stub flasher, and reads the flash through it. With esptool 5.3.1 and that
helper, over the USB connection that is built into the chip, a read stopped at
certain blocks of the flash, and at the same ones each time. esptool then ends with
`Packet content transfer stopped` and exit code 2.

Which blocks can be counted beforehand. Take the flash in blocks of 4,096 bytes.
For a block count 4,096, one more for each of its bytes that has the value 0xC0 or
0xDB, and 2 more. When the sum is a multiple of 64, a read that holds the whole
block stops at it. On the board that was copied the count names 3 of the 4,096
blocks, and those are the three at which reads stopped.

The count stands for the length of the helper's answer for one block: its bytes,
with each of the two values sent as two bytes, and one byte before and one after.
64 bytes is taken as one packet of that connection. This is a description that fits
one board. Neither esptool's source nor the helper's was read for this page, and why
an answer of such a length stops the transfer was not looked into here. A comment
in the issue below describes a fault of this kind, for reads without the helper.

esptool 5.3.1 can also load an older helper, with `--stub-version 1`. With it the
block that stops the default helper was read whole. But each of the three reads
above 64 KiB that were tried stalled, with `Serial data stream stopped: Possible
serial noise or corruption.`, and the reads that got through ran at about
91 kbit/s, where the default helper reached 1,221 kbit/s. The cause of that is not
known either.

Espressif's esptool issue 1184 looks like the same fault. Its title is "C6 fails to
read with --no-stub at same place every time, and different place but fails reliably
with stub.", and it was reported with esptool 5.3.1 on Windows 11 for an ESP32-C6.
Runs pasted into its comments end with the same message. The comments of the person
who closed it, read on 2026-12-24, say two things:

- **With the helper:** a comment of 2026-08-31 says that the issue is fixed in
  esptool's master branch, and one of 2026-09-04 says that version 5.4.0 is
  published and "shouldn't have this stub issue". The comments that were read do
  not say what the cause was.
- **Without the helper** (`--no-stub`): a comment of 2026-09-04 says that the fault
  is in the chip's ROM and that esptool will not work around it. When the end of an answer fills the 64-byte buffer of the
  USB connection exactly, nothing closes the transfer, and the PC waits for the
  rest. The comment names the ESP32-C5, C6, C61, H2 and P4. The ESP32-S3 of the
  measured board is not among them.

Neither was tried here: 5.3.1 is the only esptool that was run, and always with a
helper. So it is not shown that the measured board has the fault of that issue, nor
that 5.4.0 reads its flash without a stop.

## The method

1. `flash-copy` asks the chip how large its flash is, with `flash-id`, and refuses
   when that is not the size it was given.
2. It reads the flash in pieces of 256 KiB, one `read-flash` each, and keeps each
   piece as a file of its own. The next run reads only the pieces that are missing.
3. When a read stops, the first half of that stretch is read. If it gets through,
   the stop has to be in the second half, which is halved in the same way without
   being read whole first. If it stops, it is halved in the same way, and the second
   half is then read as a stretch of its own. This goes down to one block of
   4,096 bytes.
4. That block is read in two parts, of 4,095 bytes and of 1 byte. By the count
   above, neither part's answer fills whole packets when the whole block's does. If
   a part stops all the same, the block is tried as 1 + 4,095 and as 2,048 + 2,048,
   and then once more whole, in case the stop was a single event. A block that stops
   every time ends the run, and the message names it.
5. A read is kept only when esptool ends with exit code 0 and its file has exactly
   the length that was asked for.
6. `flash-copy-finish` joins the pieces into one file and has esptool run
   `verify-flash` over all of it: the chip computes a digest of its whole flash, and
   esptool compares it with the file's. The file gets its final name,
   `flash-copy.bin`, only when esptool prints `Verification successful (digest
   matched).`, prints no mismatch and ends with exit code 0.
7. When that check finds a mismatch, each piece is checked by itself. The pieces
   that differ are removed, so that the next `flash-copy` reads them again, and the
   message names them and the pieces whose own check did not run.

## Using it

Both commands take the same inputs:

```
accelerapp flash-copy --esptool PATH --port PORT --chip CHIP --flash-size SIZE --out FOLDER
accelerapp flash-copy-finish --esptool PATH --port PORT --chip CHIP --flash-size SIZE --out FOLDER
```

| Input | What it is |
|---|---|
| `--esptool` | The full path of the esptool program, a file named `esptool` or `esptool.exe`. Nothing is looked for on the path and nothing is installed. The Arduino ESP32 core brings one |
| `--port` | The board's serial port, `COM7` or `/dev/ttyACM0` for example |
| `--chip` | The type of chip as esptool names it, `esp32s3` for example |
| `--flash-size` | The size of the flash: `16MB`, a number of bytes, or `0x1000000`. It has to be a whole number of pieces of 256 KiB, and the size the chip itself names |
| `--out` | The folder for the copy. It has to be there already |

esptool starts only when the environment variable `XR_BOARD` is set to the same
port. A command line that was copied from somewhere then starts nothing by itself:

```
$env:XR_BOARD = "PORT"
```

in PowerShell, or `export XR_BOARD=PORT` in bash. Take it away again when the copy
is made, with `Remove-Item Env:XR_BOARD` or `unset XR_BOARD`.

Run `flash-copy` until it ends with 0, then `flash-copy-finish`. Progress goes to
the error stream. When a command ends with 0, its standard output is JSON: from
`flash-copy` the number of pieces this run read, the number of pieces in all, and
notes; from `flash-copy-finish` the report.

| Exit code | Meaning |
|---|---|
| 0 | `flash-copy`: every piece is there. `flash-copy-finish`: the copy is checked and has its name |
| 1 | The run gave up or was interrupted, or a file could not be read, written or deleted. What was read is kept, and the message says what to do, which is mostly to run the command again. Also when a checked copy, or the log or report of an earlier one, is already in the folder |
| 2 | Refused, and esptool was not started for a read: an input is wrong, `XR_BOARD` does not name the port, one of the tool's own names in the folder is a link, or the chip names another flash size |

Three things to know before a run:

- **Every run of esptool resets the board, when it starts and when it ends**, so the
  program on the board starts again each time. A stand-in with the three blocks of
  the measured board makes the two commands start esptool 92 times: twice for the
  size, 89 reads and the check.
- **The copy holds everything the flash holds.** That can include what the board's
  firmware saved, such as the name and password of a network. Keep the file as
  carefully as the board, and out of every repository.
- **Nothing here puts a copy back on a board.** esptool's `write-flash` would, and
  these commands cannot start it.

`flash-copy` gives up after 40 minutes, after more than 1,500 stopped reads, or when
the port did not answer six times in a row, with two seconds between the tries. A read is ended after
120 seconds, the question about the size after 60, and the whole check after 600.
In each case what was read is kept, and the next run goes on from there.

### What is in the folder

| Name | What it is |
|---|---|
| `flash-copy.parts` | A folder with the pieces, `piece_<address>.bin`, and the log of their reads, `attempts.jsonl`. `flash-copy-finish` removes its files when the copy is checked, and the folder when nothing else is in it |
| `flash-copy.lock` | A folder that is there while a command runs, so that two do not work in one folder. A run that was ended from outside leaves it; the next run then says so and starts nothing until it is deleted |
| `flash-copy.unchecked.bin` | The joined file before its check |
| `flash-copy.bin` | The checked copy |
| `flash-copy.report.json` | The report |
| `flash-copy.attempts.jsonl` | The log of every read, kept beside the copy |

The commands write and delete nothing else in the folder, except that the report
and the kept log are written with `.part` after their names and a piece with `.new`,
for the moment before each gets its name. In the parts folder a read also has a file
of its own, `attempt-<run>-<number>.tmp`, which is removed when the read ends. The
commands refuse when a checked copy, a kept log or a report is already there, so one
folder holds one copy.

### The report

| Key | What it says |
|---|---|
| `bytes`, `sha256` | The length of the copy and its SHA-256 |
| `whole_check_seconds` | How long esptool's check of the whole file took |
| `blocks`, `blocks_not_blank`, `last_block_not_blank` | How many blocks of 4,096 bytes the copy has, how many hold a byte other than 0xFF, and the address of the last of those |
| `blocks_predicted_to_stop` | The blocks the count of "The fault" names, counted over the checked copy |
| `blocks_read_in_two_parts` | The blocks that were read in two parts, among the reads that made the pieces of this copy |
| `blocks_read_whole_after_cuts` | The blocks that stopped in every pair of parts and were then read whole |
| `split_but_not_predicted`, `predicted_but_not_split` | Where those lists and the count disagree. A read that stopped once for another reason shows up in the first |
| `prediction_matches` | `true` when the blocks read in two parts are exactly the predicted ones. `null` when the log does not say how every piece was read |
| `pieces`, `pieces_without_a_read_record` | The number of pieces, and the pieces whose reads the log does not hold |
| `reads`, `reads_ok`, `reads_stopped`, `reads_no_link`, `reads_other`, `seconds_in_reads` | Every read in the log, also those of a piece that was read again later |
| `log_lines_unreadable` | Lines of the log that could not be read, which a run that was cut off in the middle of a line leaves |
| `finished_after_an_interrupted_finish` | `true` when an earlier `flash-copy-finish` was cut off after the file had its name. The file is then checked again and not taken on trust |
| `notes`, `left_in_parts_folder` | What a person should look at: a lock folder that could not be removed, and files of other names in the parts folder. In the printed report; see "Open points", 8 |

## What was measured on one board

On 2026-12-24, on a Seeed Studio XIAO Robot Board, whose module is a XIAO ESP32-S3
Plus with 16 MB of flash. The PC ran Windows and esptool 5.3.1 as the Arduino ESP32
core installs it, and the cable went from a USB hub to the module's own USB port.
The scripts these commands were made from did the reading. Nothing was written to
the board.

Two reads of the whole flash, before any of this was written:

| Helper | Result |
|---|---|
| Default | Stopped at 0xC9000, after 823,296 bytes (4.9%): `Packet content transfer stopped` |
| Older, `--stub-version 1` | Stopped after 4,096 bytes: `Serial data stream stopped: Possible serial noise or corruption.` |

Seventeen single runs to find out where and why:

| Helper | Run | Result |
|---|---|---|
| Default | Read 4,096 bytes at 0x0 | Read, 1.5 s |
| Default | Read the block at 0xC9000 by itself | Stopped after 4.4 s |
| Default | Read its first 4,095 bytes, then its last byte | Both read, 1.4 s each |
| Default | Read 256 KiB at 0x0 | Read, 3.1 s. esptool's own figure is 1.7 s, 1221.4 kbit/s |
| Default | `verify-flash` of that file | Matched, 1.8 s |
| Default | `verify-flash` at 0xC9000 of the file of 4,095 bytes | `Verification failed (digest mismatch).`, exit code 2 |
| Default | `verify-flash` of the two parts as one file | Matched |
| Default | Read 4,096 bytes at 0x0 again | Read, the same bytes as the first time |
| Older | Read 4,096, 4,096 and 8,192 bytes | Read, at 92.8, 90.0 and 90.9 kbit/s |
| Older | Read the block at 0xC9000 whole | Read, the same bytes as the two parts |
| Older | Read 256 KiB, twice | Stopped after 4.8 s and after 9.9 s. The last progress shown was 61,440 of 262,144 bytes |
| Older | Read 16,384 and 65,536 bytes | Read, at 90.6 and 91.5 kbit/s, the same bytes as with the default helper |

The block at 0xC9000 holds 62 bytes of value 0xC0 or 0xDB: 4,096 + 62 + 2 = 4,160,
which is 65 × 64.

The check of the 4,095 bytes by themselves failed, although the same bytes matched
as part of the whole block. The stand-in of the tests models this by filling a file
up to a multiple of four bytes with 0xFF before it compares. That esptool does so
was not read from its source.

The copy, with the default helper:

| What | Number |
|---|---|
| Pieces of 262,144 bytes | 64. 63 were read whole at the first try, and the piece at 0xC0000 was halved down to three blocks |
| Reads | 89: 79 read, 10 stopped, none without an answer from the port |
| Time in reads | 264.6 s |
| Blocks read as 4,095 + 1 bytes | 3: 0xC9000 (62 such bytes), 0xD9000 (190) and 0xDE000 (62) |
| Blocks the count names, of 4,096 | The same three |
| The 10 reads that stopped | Each held one of the three blocks whole |
| The 79 reads that got through | 73 held none of the three. The other 6 are the two parts of each |

The check: `verify-flash` over all 16,777,216 bytes said `Verification successful
(digest matched).` in three runs, of 28.5 s, 28.6 s and 28.5 s. The digest is an MD5
that the chip computes.

That is 110 runs of esptool: the 17 single ones, 89 reads, 3 whole checks and one
`flash-id`, which answered `Detected flash size: 16MB`.

### What was not tried

- Putting a copy back on a board. Until that is done, the copy is known to equal the
  flash, and not known to bring a board back to what it was.
- Comparing the copy with the example firmware the maker publishes.
- A read without a helper, `--no-stub`. Issue 1184 says that it fails on other
  chips, for a fault in their ROM, and does not name this board's chip.
- A newer esptool. 5.3.1 is the only version that was run. If 5.4.0 has the fix
  that issue 1184 speaks of, every piece may be read at the first try, and the
  halving would have nothing to do. `flash-copy-finish` would still be the check of
  the copy.
- A whole copy in pieces of 64 KiB or less with the older helper. By the single
  runs it might get through, at about a thirteenth of the speed.
- The same reads without the USB hub that was between the PC and the board.
- Any other board, chip, operating system or cable.

## What the tests show

`tests/fake_esptool.py` stands in for esptool. It answers the three commands from a
file that plays the flash, stops a read at every block whose answer fills whole
packets, by a count of its own, and can be told to fail in other ways: a port that
does not answer, a good exit with a short file or with none, two verdicts in one
answer, a run that hangs. The tests make whole copies against it, among them one of
16 MiB with the three blocks of the measured board, which takes the same 89 reads
with 10 stopped. Two tests start the stand-in as a real program, one of them to see
the time limit end it together with what it started.

`tests/test_firmware_flash_copy_breaks.py` changes the two modules in 38 ways, one
at a time: a refusal is taken out, a check no longer gives up, a fix is undone. For
each it checks that a named test fails. Two changes that alter
nothing have to pass.

The tests set `XR_BOARD` themselves, to a made-up port name, and the hardware
address the stand-in prints is made up too, for the test that checks it is left out.
None of this shows what a real esptool or a real board does.

## Decisions

1. **Three commands can start, and one place starts them.** `flash-id`,
   `read-flash` and `verify-flash` are the whole list in
   `accelerapp.firmware.esptool_read`, which is where the two commands start
   esptool. `accelerapp.firmware.flash_copy` starts no program and opens no port.
   The list is about these two commands: other modules of Accelerapp that name
   esptool are not behind it.
2. **`XR_BOARD` has to name the port.** It is a second statement of which board is
   meant, made outside the command line. The name is that of the scripts the
   commands come from.
3. **The path of esptool is an input.** It has to be a full path to a file named
   `esptool` or `esptool.exe`. Any other program is refused, and nothing is searched
   for or downloaded.
4. **The flash size is an input, and the chip is asked too.** A copy of another
   length than the chip names is refused before a byte is read.
5. **A piece is kept only whole**, and the log says which reads made it. The report
   counts a block as read in two parts only when that read is in a piece of the
   copy; a read whose piece was thrown away counts under `reads` and nowhere else.
6. **The final name comes last.** It is given after the whole check, and a match
   needs the exit code 0, esptool's sentence for a match and no sentence for a
   mismatch. An answer with both is no match.
7. **A time limit ends everything esptool started.** The esptool program can be a
   starter, whose child holds the output and the port. On Windows the whole tree
   is ended with `taskkill /T /F`, called by its full path, and elsewhere the
   process group. When that fails, the starter is still ended. Whether a process is
   alive is never asked with signal 0, which on Windows ends it.
8. **A program that could not be ended keeps the lock.** It may still hold the port,
   so the next run starts nothing until a person has ended it and deleted the lock
   folder.
9. **Hardware addresses are left out.** What esptool prints can hold the chip's
   hardware address. Anything of that form is taken out of its output before any of
   it is kept or shown.
10. **Links are refused.** When one of the tool's own names in the folder is a link,
    or the parts folder, or anything in it, esptool is not started and no file is
    written.

## Open points

1. **A piece that is cut off is read again from its start.** A run that ends inside
   a piece keeps none of that piece's finished reads. On the measured board this is
   the piece with the three blocks, which took 26 of the 89 reads.
2. **A power cut.** A piece and the joined file are written through to the disk
   before they get their names. Whether the names themselves survive a power cut was
   not tried.
3. **Links are looked for when a run starts**, not again before each write.
4. **A chip that does not name its flash size cannot be copied.** The run ends
   before a read.
5. **The size is asked once by each command.** That is two more runs of esptool,
   each with its resets of the board, than the reads and the check need.
6. **On Windows a starter that has already ended hides what it started.** `taskkill`
   then finds no tree. The run is reported as one that left a program running, and
   the lock is kept.
7. **Ending a process group has run only in the tests**, on the Linux machines of
   the continuous integration, against the stand-in.
8. **The report file is written before the parts folder is tidied.** The names left
   in that folder, and a note that the lock folder could not be removed, are in the
   printed report and not in the file.
9. **A stop and a port that does not answer are told apart by esptool's words**, as
   version 5.3.1 prints them. With other words a read ends the run as one that ended
   in an unknown way. Nothing wrong is kept then, and nothing more is read. The
   check is read the same way: with other words for a match or a mismatch,
   `flash-copy-finish` says that the check did not run, gives no file its final
   name and removes no piece.
10. **The limit of 600 seconds for the whole check** was not reached by any run, so
    it has ended only the stand-in.

## Sources

Read on 2026-12-24.

- `espressif/esptool`, issue 1184, "C6 fails to read with --no-stub at same place
  every time, and different place but fails reliably with stub. (ESPTOOL-1373)",
  https://github.com/espressif/esptool/issues/1184, opened on 2026-08-28 and closed
  on 2026-08-31. Read: its title, its state and dates, the setup its report names,
  and five comments of the person who closed it (2026-08-28, 2026-08-31, 2026-09-02
  and two of 2026-09-04). The rest of the report and the other comments were only
  searched for a few words.
- The record of the copy of 2026-12-24, which is kept outside every repository. The
  numbers under "What was measured on one board" are from it.
- What esptool 5.3.1 printed in those runs, for the sentences the commands look for.
