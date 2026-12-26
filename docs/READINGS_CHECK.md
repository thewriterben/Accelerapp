# Readings check

The project `env-monitor-modules` in OpenBuildCore measures temperature, humidity
and pressure with a BME280 breakout. Its sketch prints the readings over USB, and
`accelerapp.firmware.readings` checks what it printed. Both belong to the studio's
firmware build tool (OBC Master, `docs/electronics-design-studio/PLAN.md`, row A7).

**The sketch compiles, and no board has run it.** The tests also run it on a
computer, against a simulated sensor and a simulated clock, a whole day of tries
included. Where neither `g++` nor `clang++` is on the path, they skip that part. The
simulated sensor is this project's own model of the chip, so it shows what the sketch
does with an answer, not that a real sensor gives it.

## Using it

The sketch is
`src/accelerapp/firmware/project_sketches/env_monitor_modules`. It is for one
board, the Adafruit QT Py ESP32-S3, with the breakout on its plug-in socket. It does
not use the project's optional display.

`accelerapp firmware-build` compiles it from the project's manifest in OpenBuildCore,
and flashes nothing (`FIRMWARE_BUILD_PLAN.md`, "Running a build"). The manifest has
had this firmware block since `902f83d3`. The sketch was compiled with it by
`arduino-cli` 1.4.1 with the core 4.0.0:

```json
"firmware": {
  "source": null,
  "framework": "arduino",
  "board": "U1",
  "sketch": "env_monitor_modules",
  "core": {"name": "esp32:esp32", "version": "4.0.0"},
  "libraries": null,
  "secrets": null,
  "flash_method": "usb-serial",
  "tests": [
    {"kind": "bus-scan", "expect": "the sensor answers at 0x77 on the connector's bus"},
    {"kind": "reading", "expect": "a plausible temperature, humidity and pressure about every ten seconds"}
  ]
}
```

| Sketch | Board definition | Program | Share of its space | Global variables |
|---|---|---|---|---|
| Before it counted, 2026-12-22 | `nopsram` | 393,257 bytes | 18% | 56,672 bytes (17%) |
| Before it counted, 2026-12-22 | `n4r2` | 396,267 bytes | 13% | 56,748 bytes (17%) |
| As it is now, 2026-12-26 | `n4r2` | 397,379 bytes | 13% | 56,940 bytes (17%) |

In all three, the hash that the program carries is the SHA-256 of the build's ELF
file. An earlier compile for `nopsram`, with `--warnings all`, gave warnings about the
compiler's command line only, none about the sketch or the driver. That was before the
sketch counted, and it was not repeated since. The core's C library can print
decimals, which some small ones cannot. No other board or core was tried.

Upload the project's program first: after a bus scan the scan's test sketch is still on
the board, and it prints no readings. Save the serial output to a file, without
timestamps. The board prints only while a terminal has its port open with the DTR line
high. Oh-Ben-Claw's `serial_monitor` does that while it reads, if its entry for the port
says `lines = "both-high"`. The sketch prints at 115200 baud. It tries about every ten
seconds and prints two lines for each try, so a minute gives about six tries. Then:

```
accelerapp readings-check CAPTURE [--elf FILE] [--temperature LOW HIGH]
                          [--humidity LOW HIGH] [--pressure LOW HIGH]
                          [--hours N] [--json] [--save FILE]
```

| Input | What it is |
|---|---|
| `CAPTURE` | The saved serial output, in UTF-8, or in UTF-16 with a byte-order mark. Several captures may be joined, the oldest first. If each has a mark of its own, a mark in the middle costs the line after it |
| `--elf FILE` | The ELF file of the build that should be on the board, `env_monitor_modules.ino.elf` in its output folder. The check compares its SHA-256 with the one the board prints |
| `--temperature LOW HIGH` | The range you expect, in °C. Both ends are inside it |
| `--humidity LOW HIGH` | The same for relative humidity, in % |
| `--pressure LOW HIGH` | The same for air pressure, in hPa |
| `--hours N` | Check many hours, such as 24, by the board's own count ("A whole day" below). The board has to have run that long since its start, with every try giving a reading. A whole number from 1 to 1000 |
| `--json` | Print the result as JSON |
| `--save FILE` | Keep the result, passed or failed, in this new `.json` file ("Keeping the result" below). Needs `--elf` |

| Exit code | Meaning |
|---|---|
| 0 | The check passed |
| 1 | It failed |
| 2 | It cannot be judged, for a reason listed under "Outcomes". Also when the result, passed or failed, cannot be saved, and when the command was given wrongly or interrupted. The message says which |

A range you leave out is not guessed: the answer says which readings had none. An
assistant can ask for this check too, and its tool keeps each result by itself
(`FIRMWARE_MCP_SERVER.md`).

### A whole day

The board counts by itself, so nobody has to keep its port open for a day. With every
try the sketch prints how many tries there were since its start, how many of them gave
no reading, the longest time between two, and the lowest and the highest of each
quantity. `--hours 24` judges that count, from an ordinary capture of a minute.

1. See whether opening the port restarts the board. Take two captures a few minutes
   apart, with the port closed in between. Join them, the older one first, and check
   them without `--hours`. If a note says that the capture holds an earlier run, the
   board restarted: its count would be lost at the end of the day too, and the day
   cannot be read this way. No board has been tried yet.
2. Power the board from the computer that will read it, and keep that computer awake.
   Each start begins the count again: a reset, an upload, or a moment without power, as
   when the cable moves from a charger to a computer.
3. Plug the sensor in, then press RESET. A try without the sensor is a failed try, and
   only a new start takes it out of the count.
4. Leave the board alone for the whole time. One failed try is enough to fail.
5. Capture a minute, and check it with `--hours 24`. Give ranges that hold for the
   whole time, not only for that minute.

### Keeping the result

`--save FILE` keeps the result, passed or failed, in a new JSON file:

| Key | What it holds |
|---|---|
| `format` | `accelerapp-readings-result/1`, or `accelerapp-soak-result/1` with `--hours` |
| `accelerapp_version` | The package's version. It is not raised for each change, so it does not say which commit judged the readings |
| `judged` | For the capture, the ELF file (`elf`) and the program (`program`): the file's name, its size in bytes and the SHA-256 of its bytes |
| `result` | What `--json` prints without `--save` |

The command then prints a reference to the file for Oh-Ben-Claw's build record.
`BUS_SCAN.md` says under "Keeping the result" what a reference is, which file names
`--save` takes and which ids the record refuses. The same holds here.

The two formats keep a minute and a day apart. A build record of Oh-Ben-Claw that
was opened with these steps as checked steps opens the result before it takes the
step as done: for the step `readings` it takes only the first format, for the step
`soak` only the second. `BUS_SCAN.md` says which file it asks for.

`--save` needs `--elf`, because a kept result names the build it was judged with. It
names two files of that build. The sketch prints the SHA-256 of the ELF file, and the
reference that `flash-command` prints for a build record has the SHA-256 of the
program, the `.bin` file that is flashed. The command looks for the program beside the
ELF file, under the same name with `.bin` for `.elf`. The build writes the ELF file's
SHA-256 into the program, 176 bytes from its start with the ESP32 core 4.0.0, and the
command compares the two. If the program is not there, or has another hash in that
place, the command ends with 2 and judges nothing.

## What the sketch prints

Two lines for each try. The first says what the try gave. Here the hash is cut short:

```
OBC-READING v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=4be0… boot=1a2b3c4d n=17 up_s=160 sensor=0x77 temperature_c=21.53 humidity_pct=45.20 pressure_hpa=1013.25
OBC-READING v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=4be0… boot=1a2b3c4d n=18 up_s=170 failed at_0x77=-2 at_0x76=-4
OBC-READING v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=4be0… boot=1a2b3c4d n=19 up_s=180 failed bus=off
```

| Part | What it is |
|---|---|
| `elf` | The SHA-256 of the build's ELF file, all 64 digits. The build writes it into the program, and the sketch reads it back |
| `boot` | A number drawn at each start, so that two starts can be told apart |
| `n` | The number of the try since the start, from 1. Tries also count while no terminal is connected, and their lines are lost |
| `up_s` | Whole seconds since the start |
| `sensor` | The address the reading came from |
| `at_0x77`, `at_0x76` | Why each address gave no reading |
| `bus=off` | The board could not start the I2C bus |

| Code | Meaning |
|---|---|
| -2 | No answer, or the exchange broke off |
| -4 | Something answered that does not say it is a BME280 |
| -6 | The sensor did not finish its reset |
| -100 | The sensor made no new measurement |

The last is the sketch's own. The others are the driver's, as is any code not listed
here.

The second line is the board's own count since its start, with this try in it. The
last example is from another start:

```
OBC-SINCE-START v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=4be0… boot=1a2b3c4d n=17 up_s=160 failed=0 longest_pause_s=10 temperature_c=21.40..21.58 humidity_pct=44.90..45.31 pressure_hpa=1013.20..1013.27 crc=06b59724
OBC-SINCE-START v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=4be0… boot=1a2b3c4d n=18 up_s=170 failed=1 last_n=18 last_up_s=170 at_0x77=-2 at_0x76=-4 longest_pause_s=10 temperature_c=21.40..21.58 humidity_pct=44.90..45.31 pressure_hpa=1013.20..1013.27 crc=1f9a63f9
OBC-SINCE-START v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=4be0… boot=5e6f7a8b n=1 up_s=0 failed=1 last_n=1 last_up_s=0 bus=off longest_pause_s=0 no_reading crc=1a37ca43
```

What both lines have means the same in both. The others are:

| Part | What it is |
|---|---|
| `failed` | How many of the tries gave no reading |
| `last_n`, `last_up_s`, and the codes or `bus=off` after them | Which try failed last, when it was, and why. Left out when none failed |
| `longest_pause_s` | The longest time between two tries, in whole seconds. The time from the start to the first try counts too |
| `temperature_c`, `humidity_pct`, `pressure_hpa` | The lowest and the highest reading of each since the start. `no_reading` stands in their place until there is one |
| `crc` | The CRC-32, as zlib computes it, of the line before the space in front of it |

The count is in the board's memory only, so every start begins it again.

## Outcomes

| What the last run in the capture shows | Result |
|---|---|
| Every try gave a reading, inside what the sensor can report and inside every range given | Pass |
| A quantity had no range | Pass, with a note |
| Tries between its first line and its last have no line in the capture | Pass, with a note of how many |
| The capture holds earlier runs, or lines that are not whole lines of the sketch | Pass, with a note |
| The board counted more failed tries than the capture has, and no `--hours` was given | Pass, with a note |
| No `--elf` was given | Pass, with a note that the build was not checked |
| A try gave no reading | Fail |
| A reading is at an end of what the sensor can report, or beyond it: -40 to 85 °C, 0 to 100 %, 300 to 1100 hPa | Fail |
| A reading is outside a range given | Fail |
| `--elf` was given, and another build printed the lines | Fail |
| There is no whole line of a try in the last run, or in the capture | Fail |

With `--hours`, the last whole count of the last run is judged as well, and with it
the tries that the capture has after that count:

| What the count and those tries show | Result |
|---|---|
| The board ran at least that long since its start, and every try gave a reading, inside what the sensor can report and inside every range given | Pass |
| The count has more than one reading, all with the same three values | Pass, with a note |
| The board had run for a shorter time at that count | Fail |
| A try gave no reading, at any time since the start | Fail |
| More than 60 seconds went by between two tries, before that count or after it | Fail |
| A try after that count has no line in the capture, and a later one has | Fail |
| The lowest or the highest reading is at an end of what the sensor can report, or outside a range given | Fail |
| The last run has no whole line of the count | Fail |

One row that says "Fail" is enough, whatever other rows apply. A try that failed
during the capture, but not after that count, is then named twice, once from each
table. What to try is in `FIRST_TEST.md`: the command prints those steps after the
notes, or gives them as `next_steps` with `--json`. The kept result does not hold
them.

A run is the lines of one start of the board. The last run is the last one in the
capture, so a later start that printed nothing into it does not show.

One cut line at each end of a capture is usual, and a cut line is not used. The
exception is a failed try that still has a digit of its last code. It counts as a
failed try, and `-100` can show as `-10` or `-1`. No part of a cut count is used: its
check value is wrong or missing. The last whole count is then the one before it. A
count that contradicts itself, for example with more failed tries than tries, is not
used either.

It cannot be judged when:

- the lines of a run, an earlier one included, are not in order, as when captures of
  it are joined in the wrong order or one is in there twice;
- a range is not two numbers, does not have the lower one first, or goes beyond what
  the sensor can report;
- the hours are not a whole number from 1 to 1000;
- the capture is over 10,000,000 characters, which is about two days of lines;
- the file given as `--elf` is not an ELF file;
- a file cannot be read.

Two mistakes are not refused:

- **Captures of two runs, joined the newest first.** The older run is then the last
  one, so it is the one judged.
- **Damaged bytes, or another encoding.** In UTF-8, a byte that is not valid text
  costs its line. In UTF-16, one lost byte costs its line and every line after it.
  UTF-16 without a byte-order mark gives no whole line, so the check fails.

## What a pass does not say

- **That a reading is right.** The check has no second instrument. A sensor that
  reads three degrees too high passes when the range allows it.
- **That every digit arrived as it was printed.** The line of a try carries no
  checksum. One with a digit changed or lost can still have the right form, and the
  check then uses the wrong number. The board's count has a check value, so a damaged
  one is not used.
- **Anything about the time between two tries**, or about tries that are not in the
  capture, when no hours were asked for. The board's count has both.
- **That the board kept running.** Only tries between the run's first line and its
  last are counted as missing. A board that stopped early can pass, and so can one
  that started again and printed nothing. The answer says how many seconds the lines
  cover: compare that with how long you captured. With `--hours`, the board ran that
  long up to the last whole count in the capture, by its own clock.
- **What happened when.** The board's count has the lowest and the highest reading,
  not their times. Of the failed tries it names only the last.
- **That the air is not at an end of the range.** At a true humidity of 100 % the
  check fails, because the driver gives the same number for a sensor that reads
  nonsense.
- **What the pressure would be at sea level.** The number is the pressure at the
  sensor. A weather report usually gives the pressure reduced to sea level, so do not
  take the range from one without converting it.

## Reading what the device printed

A device on a serial port can print anything, so its text is treated as untrusted.

- Each line must match one of two fixed forms in full. Any other line is counted and
  not used: a board prints boot text of its own. Blank lines are ignored.
- No text from the capture is repeated in a result, a message or a refusal. Results
  hold numbers, and the build's hash.
- The sketch prints each line in one call. In two, a piece lost between them could join
  two tries into one line that looks whole.
- The board's count is what the device says about itself. Its check value shows damage
  on the way, not that the device told the truth.

## Decisions

Benji chose the first two on 2026-12-21, and the ninth on 2026-12-25. The others are
cheap to change until a board has run the sketch.

1. **The sketch is kept here**, beside the check that reads its lines, so a change to
   what it prints and to the check is one pull request.
2. **What counts as plausible** is what the sensor can report, without its two ends,
   and the range the caller gives. The studio plan does not say more.
3. **Bosch's own driver, unchanged.** It needs no other library, and the build step
   used here accepts none. Its licence, BSD-3-Clause, is beside it.
4. **Any failed try fails the check.** A sensor that answers most of the time has a
   fault.
5. **Only the last run is judged**, so a capture may begin before a restart. A note
   says how many earlier runs there were. A failed try, a reading out of range or
   another build in one of them does not fail the check, but lines out of order in one
   still mean that the capture cannot be judged. A device that restarts by itself
   shows only in that note, or as too short a time when hours are asked for.
6. **The driver's answer is not enough.** It does not check that a measurement ran.
   What the sensor holds after a reset would come out as a believable temperature, so
   the sketch looks at the sensor's status and at the raw values first.
7. **Each try sets the sensor up from the start.** A sensor that lost its power has
   lost its settings, and another sensor has its own calibration.
8. **0x77 first, then 0x76.** The breakout answers on 0x77 as it comes, and can be
   changed to 0x76.
9. **One failed try since the start fails the hours asked for.** The price is that a
   short dropout at night means the whole time again.
10. **The board counts, not the computer.** A day of lines needs a port that stays
    open for a day, and what a lost line said is not known. Each count covers every
    try up to its own, so one whole line is enough for them.
11. **More than 60 seconds between two tries fails**, when hours are asked for. The
    sketch waits ten, so it stood still for the rest.
12. **A cut last count does not fail the hours by itself.** The count before it and
    the lines of the tries after it say the same. Capturing again means opening the
    port again, and that may restart the board and lose the whole time.

## What a first run still needs

1. A way to put the program on the board. Nothing here flashes one;
   `accelerapp flash-command` prints the upload call once the project's bus scan has
   passed.
2. Which board definition to use. The board's OpenPartsCore record does not say which
   of the core's two matches. The sketch compiled for either before
   it counted, and as it is now for `n4r2`.
3. The board and its sensor. Also run it with the sensor unplugged, to see the check
   fail. Then unplug the sensor while the sketch runs and plug it in again, to see
   that readings come back.
4. One reading compared with a second instrument.
5. A whole day without a failed try, and before it the two captures that show whether
   opening the port restarts the board ("A whole day" above).

## Sources

Read on 2026-12-21, 2026-12-22 and 2026-12-25.

- `boschsensortec/BME280_SensorAPI` at tag `bme280_v3.5.1`, commit
  `3ba9abb813660f900365b56e15cac5b7848bb6c4`: `bme280.c`, `bme280.h`,
  `bme280_defs.h` and `LICENSE` are copied byte for byte into the sketch's
  `src/bme280`. A test compares each with its git blob id there. The example
  `examples/temperature/temperature.c` also waits while the status bit is set.
- The Linux kernel's driver for the same sensors, `drivers/iio/pressure/bmp280.h` and
  `bmp280-core.c`: the values after a reset, and what the status bit means.
- `espressif/arduino-esp32` at tag `4.0.0`: `libraries/Wire/src/Wire.cpp`,
  `cores/esp32/esp32-hal-i2c-ng.c`, `cores/esp32/esp32-hal-misc.c`,
  `cores/esp32/USBCDC.cpp`, `cores/esp32/Print.cpp`, `boards.txt`, and the two boards'
  `pins_arduino.h`. In its `esp32s3-libs` 4.0.0, `sdkconfig` has
  `CONFIG_LIBC_NEWLIB_NANO_FORMAT` off, and the linked program has the code that prints
  decimals.
- OpenBuildCore at `ddf32fb3`: the project's manifest. OpenPartsCore at `46ad237e`:
  the breakout's record.
