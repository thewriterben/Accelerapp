# Bus scan check

Before a project's own firmware goes on a board, a small test sketch scans the
board's plug-in socket and `accelerapp.firmware.bus_scan` checks that the parts
the manifest names are the parts that answer. It belongs to the studio's firmware
build tool (OBC Master, `docs/electronics-design-studio/PLAN.md`, row A7).

**The sketch compiles, and no board has run it.** What is said here about how the
ESP32 Arduino core behaves on a board comes from reading its source (see
"Sources").

## Using it

The sketch is `src/accelerapp/firmware/test_sketches/bus_scan_qtpy_esp32s3`. It is
for one board, the Adafruit QT Py ESP32-S3. The first command compiles it, and the
second only prints how it would be built:

```
accelerapp bus-scan-build --board-id ID --work-folder FOLDER --arduino-cli PATH
accelerapp bus-scan-plan --board-id ID --work-folder FOLDER
```

`ID` is `esp32:esp32:adafruit_qtpy_esp32s3_nopsram` or
`esp32:esp32:adafruit_qtpy_esp32s3_n4r2`. `PATH` is the full path of
`arduino-cli.exe`. The ESP32 core 4.0.0 must already be installed in
`core\esp32-esp32-4.0.0` in the work folder; the command installs nothing and
flashes nothing. A build for one board deletes the last build for the other.
`FIRMWARE_BUILD_PLAN.md`, "Running a build", has the rest.

Compiled on 2026-12-22 with that command, `arduino-cli` 1.4.1 and the core
4.0.0:

| Board definition | Program | Share of its space | Global variables |
|---|---|---|---|
| `nopsram` | 389,417 bytes | 18% | 56,592 bytes (17%) |
| `n4r2` | 392,403 bytes | 13% | 56,668 bytes (17%) |

The program has the full paths of some of the core's files in it, so its size can
differ between work folders: builds in another one, on 2026-12-21, were 16 bytes
larger. An earlier build with `--warnings all` gave no warning about the sketch's
own file.

It scans, waits three seconds and scans again. A scan is longer when addresses
time out: the core waits up to 50 ms for each, 5.6 seconds for all 112. Save at
least twenty seconds of the serial output to a file, without timestamps, then:

```
accelerapp bus-scan-check CAPTURE --manifest MANIFEST --preview PREVIEW [--json] [--save FILE]
```

| Input | What it is |
|---|---|
| `CAPTURE` | The saved serial output |
| `--manifest` | The project's manifest in OpenBuildCore, `data/projects/<id>.json`. It says which nets the socket's pins are on and which parts are optional |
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
refuses is below. Nothing puts the reference in a record by itself, and the
record does not look for the file, so keep the file.

`accelerapp flash-command` asks for this file before it prints the upload call for
the project's own sketch. It takes only a result that passed, and only with the
manifest it was judged with, byte for byte (`FIRMWARE_BUILD_PLAN.md`, "The upload
call"). An assistant's tool for that call takes the capture itself instead
(`FIRMWARE_MCP_SERVER.md`).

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

```
OBC-BUS-SCAN v1 begin board=adafruit-qtpy-esp32s3 sda=SDA1 scl=SCL1 scan=1
found 0x3D
found 0x77
OBC-BUS-SCAN v1 end scan=1 found=2 errors=0
```

An address where the bus gave an error is `error 0x10 code=5`, with the code the
core returned. If the bus does not start, the one line between begin and end is
`bus start-failed`.

It asks each address from `0x08` to `0x77` whether something is there and sends
no data. `board` is the name of the board's record in OpenPartsCore: its id without
`boards/`.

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

The three notes are Benji's choices of 2026-12-21.

It cannot be judged when:

- the scan's board is not in the manifest, or is there twice;
- the preview is of another project, or has another part under the same `ref`
  (as after `--swap`);
- the manifest does not wire both of the socket's pins;
- the preview does not show a part's clock pin on the socket's clock net;
- the preview records no I2C buses, or not exactly one on the socket's data net;
- a part on the bus has no recorded address, one outside the scanned range, a
  default that is not among its addresses, or no pin list;
- the preview could not read the pins of something on the bus other than the board;
- two parts on the bus can use the same address, or a part's quantity is not one;
- every part on the bus is optional;
- the capture is over 1,000,000 characters;
- a value the check needs from the manifest or preview is missing or is not in
  the form OpenBuildCore's schema gives it.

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

Each is cheap to change until a board has run the sketch.

1. **`Wire1`, not `Wire`.** In the core's files for this board `Wire1`'s default
   pins are `SDA1` (41) and `SCL1` (40), and the manifest wires the modules to
   `SDA1` and `SCL1`. `Wire` is another pair, pins 7 and 6.
2. **The scan repeats.** `Serial` is the board's own USB port, and the core drops
   what is printed while nothing is connected to it. The sketch refuses to
   compile with "USB CDC On Boot" off, because `Serial` is then a pair of pins.
3. **The last whole scan decides**, so a module plugged in during the capture
   counts. A note says when earlier scans differed.
4. **The addresses come from OpenBuildCore's preview**, not from the part records,
   so the rules for which part is on which bus stay in one place.
5. **The pull-ups are not checked.** The core turns on the chip's internal
   pull-ups, so a bus with no pull-up resistors of its own may still answer. A
   pass is not evidence that the resistors are there.

## What a first run still needs

1. A way to put the built program on the board. Nothing here flashes one;
   `accelerapp flash-command` checks the last build and prints the upload call.
2. Which board definition to use. The core has two for this board,
   `adafruit_qtpy_esp32s3_nopsram` and `adafruit_qtpy_esp32s3_n4r2`, and the
   board's OpenPartsCore record does not say which one matches. The sketch
   compiles for either.
3. The board and its modules. The first run should also be made with the sensor
   unplugged, to see the check fail.

## Sources

Read on 2026-12-21.

- `espressif/arduino-esp32` at tag `4.0.0`: `variants/adafruit_qtpy_esp32s3_nopsram`
  and `variants/adafruit_qtpy_esp32s3_n4r2` (`pins_arduino.h`),
  `libraries/Wire/src/Wire.cpp` and `Wire.h`, `cores/esp32/HardwareSerial.h`,
  `cores/esp32/USBCDC.cpp`, `cores/esp32/esp32-hal-i2c.c` and
  `esp32-hal-i2c-ng.c`, `boards.txt`, `platform.txt`.
- The core has two I2C drivers and compiles the second with ESP-IDF 5.4 or later,
  the first below that. Core 4.0.0 is built on ESP-IDF 6.1.1 (`esp_idf_version.h`
  in its `esp32s3-libs`), so it uses the second. Both turn on the internal
  pull-ups.
- OpenBuildCore at `ddf32fb3` and OpenPartsCore at `24e42ace`.
