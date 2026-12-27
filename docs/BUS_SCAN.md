# Bus scan check

Before a project's own firmware goes on a board, a small test sketch scans one of
the board's I2C buses and `accelerapp.firmware.bus_scan` checks that the parts
the manifest names are the parts that answer. It belongs to the studio's firmware
build tool (OBC Master, `docs/electronics-design-studio/PLAN.md`, row A7).

There are two sketches, each for one board. **Both compile, and no board has run
either.** What is said here about how the ESP32 Arduino core behaves on a board
comes from reading its source (see "Sources").

The tests also run both sketches on a computer, against a simulated bus. Where
neither `g++` nor `clang++` is on the path, they skip that part. The simulated bus
is this project's own model of the core's I2C calls, so it shows what a sketch
prints for an answer, not that a real part gives it.

## Using it

The sketches are in `src/accelerapp/firmware/test_sketches`. The board id says which
one is built:

| Board | Sketch | Board id (`ID`) | What it scans |
|---|---|---|---|
| Adafruit QT Py ESP32-S3 | `bus_scan_qtpy_esp32s3` | `esp32:esp32:adafruit_qtpy_esp32s3_nopsram` or `esp32:esp32:adafruit_qtpy_esp32s3_n4r2` | The bus on its plug-in socket |
| Seeed Studio XIAO Robot Board | `bus_scan_xiao_robot_board` | `esp32:esp32:XIAO_ESP32S3_Plus` | The bus that its motion sensor and its two Grove I2C ports share |

The Robot Board's id is that of the module on it, a XIAO ESP32-S3 Plus: the core
4.0.0 has no definition of the board itself.

The first command compiles the sketch, and the second only prints how it would be
built:

```
accelerapp bus-scan-build --board-id ID --work-folder FOLDER --arduino-cli PATH
accelerapp bus-scan-plan --board-id ID --work-folder FOLDER
```

`PATH` is the full path of `arduino-cli.exe`. The ESP32 core 4.0.0 must already be
installed in `core\esp32-esp32-4.0.0` in the work folder; the command installs
nothing and flashes nothing. A build for one board id deletes the last build for any
other. `FIRMWARE_BUILD_PLAN.md`, "Running a build", has the rest.

Compiled on 2026-12-22 with that command, `arduino-cli` 1.4.1 and the core
4.0.0:

| Board definition | Program | Share of its space | Global variables |
|---|---|---|---|
| `nopsram` | 389,417 bytes | 18% | 56,592 bytes (17%) |
| `n4r2` | 392,403 bytes | 13% | 56,668 bytes (17%) |
| `XIAO_ESP32S3_Plus` | 295,697 bytes | 14% | 23,424 bytes (7%) |

A program has the full path of one or more of the core's files in it, so its size can
differ between work folders: builds of the QT Py's sketch in another one, on
2026-12-21, were 16 bytes larger. An earlier build of that sketch with
`--warnings all` gave no warning about the sketch's own file. The Robot Board's own
file gave none either, compiled by itself with the flags the core uses for that
option.

Each sketch scans, waits three seconds and scans again. A scan is longer when
addresses time out: the core waits up to 50 ms for each, 5.6 seconds for all 112.
Save at least twenty seconds of the serial output to a file, without timestamps. Read
the port at 115200 baud and with its DTR line high, as for a project's program
(`READINGS_CHECK.md`). If other lines come and no scan, another program may be on the
board: upload the test sketch first. Then:

```
accelerapp bus-scan-check CAPTURE --manifest MANIFEST --preview PREVIEW [--json] [--save FILE]
```

| Input | What it is |
|---|---|
| `CAPTURE` | The saved serial output |
| `--manifest` | The project's manifest in OpenBuildCore, `data/projects/<id>.json`. It says which nets the two scanned pins are on and which parts are optional |
| `--preview` | What `python scripts/plan_build.py <id> --as-of YYYY-MM-DD --max-age-days N --json` printed in OpenBuildCore for the same project. Its `i2c` block has each part's addresses, from OpenPartsCore's records |

| Exit code | Meaning |
|---|---|
| 0 | Passed; there may be notes |
| 1 | Failed |
| 2 | Cannot be judged, a file cannot be read, the result, passed or failed, cannot be saved, or the command was interrupted |

A pass says that something answered at an address each required part can use. It
does not identify the part: another module with the same address looks the same.
It says nothing about whether the part measures correctly.

### Keeping the result

`--save FILE` keeps the result, passed or failed, in a new JSON file:

| Key | What it holds |
|---|---|
| `format` | `accelerapp-bus-scan-result/1` |
| `accelerapp_version` | The package's version. It is not raised for each change, so it does not say which commit judged the scan |
| `judged` | For the capture, the manifest and the preview: the file's name, its size in bytes and the SHA-256 of the bytes that were judged |
| `result` | What `--json` prints without `--save` |

The command then prints a reference with the kind `test_result`, the file's name
as its id, and the file's SHA-256. With `--json` it is under the key `reference`.
A reference in Oh-Ben-Claw's build record has that form; which ids the record
refuses is below. Nothing puts the reference in a record by itself, so keep
the file.

A record that was opened with `bus-scan` as a checked step opens the result
before it takes that step as done. It asks for the file in `check-results`,
under the name that the assistant's tool for this check gives it
(`FIRMWARE_MCP_SERVER.md`). It takes only the format above, and only a check
that passed. A record without that checked step does not look for the file.

`accelerapp flash-command` asks for this file before it prints the upload call for
the project's own sketch. It takes only a result that passed, and only with the
manifest it was judged with, byte for byte (`FIRMWARE_BUILD_PLAN.md`, "The upload
call"). An assistant's tool for that call takes the capture itself instead, and its
tool for this check keeps each result by itself (`FIRMWARE_MCP_SERVER.md`).

When the capture is a log that Oh-Ben-Claw's `serial_monitor` kept, the SHA-256
under `judged.capture` is the one that tool gave, unless the log was changed.

- The file's name must be at most 128 characters of ASCII letters, digits and
  `. _ @ + -`, start with a letter or digit, and end in `.json`.
- A name that begins with a Windows device name and a dot, such as `CON.json`,
  is refused on every system. The device names are `CON`, `PRN`, `AUX`, `NUL`,
  `COM1` to `COM9` and `LPT1` to `LPT9`, in any letter case. Windows 11
  (build 26300) made a plain file of `NUL.json` when it was tried, but
  `ntpath.isreserved` in Python 3.14 counts such a name as reserved, and its
  source says the rules vary across Windows versions.
- The build record refuses an id that looks like a credential's name to it: one
  with `password`, `secret` or `token` as a whole word, for example, or with
  `key` after `api`. It would refuse `token-1.json`. This command does not check
  for that. A kept file can be renamed: the id is then the new name, and the
  SHA-256 is the same.
- The folder must exist, and a file that is already there is never replaced. The
  name, the folder and the file are checked first: if one is refused, nothing is
  judged.
- A scan that cannot be judged is not kept.
- If the file cannot be made, or cannot be written and read back, the command
  ends with 2 and prints no result, whether the scan passed or failed. A file
  that the command made and could not finish is removed again by its name, if
  it can be.
- The command puts no time in the file and names the three files without their
  folders, so the same three files under the same names, judged by the same
  code, give the same bytes. A name can have a time in it, as the name of a log
  kept by `serial_monitor` has.

## What the sketch prints
The QT Py's sketch:

```
OBC-BUS-SCAN v1 begin board=adafruit-qtpy-esp32s3 sda=SDA1 scl=SCL1 scan=1
found 0x3D
found 0x77
OBC-BUS-SCAN v1 end scan=1 found=2 errors=0
```

The Robot Board's sketch prints the same with
`board=xiao-robot-board sda=D4 scl=D5` in the first line. That board's motion sensor
is at `0x6A` (`boards/xiao-robot-board` in OpenPartsCore), so a scan of the bare board
should have `found 0x6A`.

An address where the bus gave an error is `error 0x10 code=5`, with the code the
core returned. If the bus does not start, the one line between begin and end is
`bus start-failed`.

It asks each address from `0x08` to `0x77` whether something is there and sends
no data. `board` is the name of the board's record in OpenPartsCore: its id without
`boards/`. The sketch states it, and nothing reads it from the board. The compiler
can check only the module, so the Robot Board's sketch also compiles for a XIAO
ESP32-S3 Plus that is not on a Robot Board, and prints the Robot Board's name there
too.

## Outcomes

| What the last whole scan shows | Result |
|---|---|
| Every required part answered at one of its recorded addresses | Pass |
| A part answered at a recorded address that is not the default its record states | Pass, with a note that the project's firmware must use that address |
| An optional part did not answer | Pass, with a note: right if it is not fitted, a fault if it is |
| Something else answered too, at an address of no part here or at a second address of a part already found | Pass, with a note naming the address |
| A required part did not answer | Fail |
| An error at any address, or the bus did not start | Fail |
| There is no whole scan in the capture | Fail |

The three notes are Benji's choices of 2026-12-21. A build with an alternate part has
one more, which comes first ("A build with an alternate part" below).

What to try when a scan fails is in `FIRST_TEST.md`. The command prints those steps
after the notes, or gives them as `next_steps` with `--json`. An optional part that did
not answer gets them too, marked as only for a part that is fitted (Benji's choice,
2026-12-25). The kept result does not hold them.

It cannot be judged when:

- the scan's board is not in the manifest, or is there twice;
- the preview is of another project, or has another part under a `ref` than the
  manifest lists and no `swap` block that names it ("A build with an alternate part"
  below);
- the manifest does not wire both of the scanned pins;
- the preview does not show a part's clock pin on the scanned clock net;
- the preview records no I2C buses, or not exactly one on the scanned data net;
- a part on the bus has no recorded address, one outside the scanned range, a
  default that is not among its addresses, or no pin list;
- the preview could not read the pins of something on the bus other than the board;
- two parts on the bus can use the same address, or a part's quantity is not one;
- every part on the bus is optional;
- the capture is over 1,000,000 characters;
- a value the check needs from the manifest or preview is missing or is not in
  the form OpenBuildCore's schema gives it.

### A build with an alternate part

OpenBuildCore's `plan_build.py --swap REF=ALTERNATE` previews the project with one
part replaced by an alternate, when it allows that swap, and says so in the preview's
`swap` block. `bus-scan-check` judges such a preview as the build that was made:

- the part under that `ref` is the alternate, with the addresses the preview gives
  for it, and every other part is the one the manifest lists;
- the result has a first note, `Judged with ALTERNATE as REF, in place of the listed
  PART.`, and a key `swap` with `ref`, `from` and `to`. `--save` keeps both. A result
  judged without a swap has no such key and is what it was, so the format's name is
  still `accelerapp-bus-scan-result/1`;
- it cannot be judged when the block names a `ref` that is not in the manifest's bom,
  another part as the listed one than the manifest has under that `ref`, or another
  alternate than the preview's bus shows; nor when the block is of a swap that
  OpenBuildCore refused;
- a swapped board is refused: the scanned pins and the built program are the listed
  board's, so another board needs a firmware plan of its own.

Whether the alternate is one the project allows is OpenBuildCore's to say, not this
check's. The added key and the refused board are Benji's choices of 2026-12-26. No
board has run a scan with an alternate fitted.

`readings-check` takes no swap: it reads no preview and no part record, only what the
built program printed, the build's files and the ranges (`READINGS_CHECK.md`).
Oh-Ben-Claw's build record keeps the swap a build was opened with.

### A part on the board itself

**The check cannot expect a part that is soldered to the board.** What must answer
comes from the parts and wires in the manifest. The Robot Board's motion sensor is
neither: it comes with the board. The board's record gives its address only as a
sentence (`imu_as_printed`), and its pins only as printed text and net names.
Nothing here or in OpenBuildCore reads any of that.

Tried on 2026-12-22, with captures and manifests written by hand:

| In the manifest | In the capture | Result |
|---|---|---|
| The board, with nothing wired to `D4` and `D5` | The motion sensor answers | Cannot be judged: the scanned pins are not wired |
| The board and a sensor module wired to `D4` and `D5` | Both answer | Pass, with a note that something the project does not name answered on `0x6A` |
| The same | Only the module answers | **Pass, with no note** |

Until there is a rule for such a part, read the capture itself. Each whole scan of a
Robot Board should have `found 0x6A`, and its end line should have `errors=0`. For the
bare board `--save` keeps nothing, so keep the capture.

## Reading what the device printed

A device on a serial port can print anything, so its text is treated as
untrusted.

- Each line must match one fixed form in full. Inside a scan, any other line
  makes that scan damaged, and a damaged scan is not used. Outside one, other
  lines are ignored: a board prints boot text of its own. Blank lines are ignored
  everywhere.
- Addresses must rise and lie in the scanned range, and the end line must repeat
  the scan's number and both counts.
- No text from the capture is repeated in a result, a message or a refusal.
  Results hold numbers from the scan and names from the manifest and preview,
  checked against the patterns of OpenBuildCore's schema. Those patterns are
  restated in the module, so a change to them there needs the same change here.

## Decisions

Each is cheap to change until a board has run a sketch.

1. **`Wire1` on the QT Py, `Wire` on the Robot Board.** In the core's files for the
   QT Py `Wire1`'s default pins are `SDA1` (41) and `SCL1` (40), and the manifest
   wires the modules to `SDA1` and `SCL1`. `Wire` is another pair, pins 7 and 6. For
   the Robot Board's module the core's `SDA` and `SCL` are pins 5 and 6. Those are
   also `D4` and `D5`, and the sketch uses these names because the board's record
   does.
2. **The scan repeats.** `Serial` is the board's own USB port, and the core drops
   what is printed while nothing is connected to it. On the Robot Board it keeps the
   newest 256 bytes. A sketch refuses to compile with "USB CDC On Boot" off, because
   `Serial` is then a pair of pins.
3. **The last whole scan decides**, so a module plugged in during the capture
   counts. A note says when earlier scans differed.
4. **The addresses come from OpenBuildCore's preview**, not from the part records,
   so the rules for which part is on which bus stay in one place.
5. **The pull-ups are not checked.** The core turns on the chip's internal
   pull-ups, so a bus with no pull-up resistors of its own may still answer. A
   pass is not evidence that the resistors are there.
6. **The Robot Board's sketch uses no pin but `D4` and `D5`.** The module's other
   numbered pins go to motor drivers, servo ports and more (OBC Master,
   `docs/xiao-robot/HARDWARE.md`, section 3). A test fails when the sketch uses a
   `D` name other than `D4` and `D5`, or calls a function it does not call now.

## What a first run still needs

1. A way to put the built program on the board. Nothing here flashes one;
   `accelerapp flash-command` checks the last build and prints the upload call.
2. For the QT Py, which board definition to use. The core has two for it,
   `adafruit_qtpy_esp32s3_nopsram` and `adafruit_qtpy_esp32s3_n4r2`, and the
   board's OpenPartsCore record does not say which one matches. The sketch
   compiles for either.
3. For the QT Py, the board and its modules. The first run should also be made with
   the sensor unplugged, to see the check fail.
4. For the Robot Board, the bench steps before it. OBC Master,
   `docs/xiao-robot/BUILD-PLAN.md`, Stage 1, has them and the state the board must be
   in; the scan is step 11. An upload replaces the firmware the board was shipped
   with. Step 10, which is optional, keeps a copy of that first; `FLASH_COPY.md`
   has the two commands for it.

## Sources

Read on 2026-12-21, and for the Robot Board on 2026-12-22.

- `espressif/arduino-esp32` at tag `4.0.0`: `variants/adafruit_qtpy_esp32s3_nopsram`
  and `variants/adafruit_qtpy_esp32s3_n4r2` (`pins_arduino.h`),
  `libraries/Wire/src/Wire.cpp` and `Wire.h`, `cores/esp32/HardwareSerial.h`,
  `cores/esp32/USBCDC.cpp`, `cores/esp32/esp32-hal-i2c.c` and
  `esp32-hal-i2c-ng.c`, `boards.txt`, `platform.txt`.
- The same core as installed, for the Robot Board's module:
  `variants/XIAO_ESP32S3_Plus/pins_arduino.h`, its entry in `boards.txt`,
  `cores/esp32/HWCDC.cpp` and `HardwareSerial.h`, and `Wire.cpp` and `Wire.h` again.
- The core has two I2C drivers and compiles the second with ESP-IDF 5.4 or later,
  the first below that. Core 4.0.0 is built on ESP-IDF 6.1.1 (`esp_idf_version.h`
  in its `esp32s3-libs`), so it uses the second. Both turn on the internal
  pull-ups.
- OpenBuildCore at `ddf32fb3` and OpenPartsCore at `24e42ace`. For the Robot Board,
  OpenBuildCore at `81cbde47`, OpenPartsCore at `e8ba49e6`
  (`data/boards/xiao-robot-board.json` and `xiao-esp32s3-plus.json`) and OBC Master at
  `396816ca` (`docs/xiao-robot`).
