# Readings check

The project `env-monitor-modules` in OpenBuildCore measures temperature, humidity
and pressure with a BME280 breakout. Its sketch prints the readings over USB, and
`accelerapp.firmware.readings` checks what it printed. Both belong to the studio's
firmware build tool (OBC Master, `docs/electronics-design-studio/PLAN.md`, row A7).

**The sketch compiles, and no board has run it.** Where there is a C++ compiler, the
tests also run it on a computer, against a simulated sensor. That sensor is this
project's own model of the chip, so it shows what the sketch does with an answer,
not that a real sensor gives it.

## Using it

The sketch is
`src/accelerapp/firmware/project_sketches/env_monitor_modules`. It is for one
board, the Adafruit QT Py ESP32-S3, with the breakout on its plug-in socket. It does
not use the project's optional display.

No command here builds it yet: `bus-scan-build` builds only the bus scan sketch, and
the project's manifest has no firmware block. Compiled on 2026-12-22 by hand with the
code behind `bus-scan-build`, `arduino-cli` 1.4.1 and the core 4.0.0:

| Board definition | Program | Share of its space | Global variables |
|---|---|---|---|
| `nopsram` | 393,257 bytes | 18% | 56,672 bytes (17%) |
| `n4r2` | 396,267 bytes | 13% | 56,748 bytes (17%) |

In both, the hash that the program carries is the SHA-256 of the build's ELF file. A
second compile for `nopsram` in the same folder, with `--warnings all`, gave the same
ELF file. Its only warnings are about the compiler's command line, none about the
sketch or the driver. The core's C library can print decimals, which some small ones
cannot. No other board or core was tried.

Save the serial output to a file, without timestamps. The board prints only while a
terminal is connected to its port, which it learns from the DTR line. In
Oh-Ben-Claw's serial monitor that is `lines = "both-high"`. The sketch prints a line
about every ten seconds, so a minute gives about six. Then:

```
accelerapp readings-check CAPTURE [--elf FILE] [--temperature LOW HIGH]
                          [--humidity LOW HIGH] [--pressure LOW HIGH] [--json]
```

| Input | What it is |
|---|---|
| `CAPTURE` | The saved serial output, in UTF-8, or in UTF-16 with a byte-order mark. Several captures may be joined, the oldest first |
| `--elf FILE` | The ELF file of the build that should be on the board, `env_monitor_modules.ino.elf` in its output folder. The check compares its SHA-256 with the one the board prints |
| `--temperature LOW HIGH` | The range you expect, in °C. Both ends are inside it |
| `--humidity LOW HIGH` | The same for relative humidity, in % |
| `--pressure LOW HIGH` | The same for air pressure, in hPa |
| `--json` | Print the result as JSON |

| Exit code | Meaning |
|---|---|
| 0 | The check passed |
| 1 | It failed |
| 2 | It cannot be judged, the command was given wrongly, or it was interrupted. The message says which |

A range you leave out is not guessed: the answer says which readings had none.

## What the sketch prints

One line for each try, here with the hash cut short:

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

## Outcomes

| What the last run in the capture shows | Result |
|---|---|
| Every try gave a reading, inside what the sensor can report and inside every range given | Pass |
| A quantity had no range | Pass, with a note |
| Tries between its first line and its last have no line in the capture | Pass, with a note of how many |
| The capture holds earlier runs, or lines that are not whole lines of the sketch | Pass, with a note |
| No `--elf` was given | Pass, with a note that the build was not checked |
| A try gave no reading | Fail |
| A reading is at an end of what the sensor can report, or beyond it: -40 to 85 °C, 0 to 100 %, 300 to 1100 hPa | Fail |
| A reading is outside a range given | Fail |
| `--elf` was given, and another build printed the lines | Fail |
| There is no whole line of the sketch in the capture | Fail |

A run is the lines since the board last started. One cut line at each end of a
capture is usual. A line about a failed try that is cut inside its last code still
counts as a failed try, and the code shown is the part that is left.

It cannot be judged when:

- the lines of one run are not in order, as when captures of it are joined in the
  wrong order or one is in there twice;
- a range is not two numbers, does not have the lower one first, or goes beyond what
  the sensor can report;
- the capture is over 4,000,000 characters, which is about two days of lines;
- the file given as `--elf` is not an ELF file;
- a file cannot be read.

Two mistakes are not refused. When captures of two different runs are joined the
newest first, the older run is the last one, so it is the one judged. Bytes that are
not valid text make their line one that is not used, like any other line that is not
the sketch's.

## What a pass does not say

- **That a reading is right.** The check has no second instrument. A sensor that
  reads three degrees too high passes when the range allows it.
- **Anything about the time between two tries**, or about tries that are not in the
  capture.
- **That the board kept running.** Tries after the last line are not counted as
  missing, so a board that stopped early can pass. The answer says how many seconds
  the lines cover: compare that with how long you captured.
- **That the air is not at an end of the range.** At a true humidity of 100 % the
  check fails, because the driver gives the same number for a sensor that reads
  nonsense.
- **What the pressure would be at sea level.** The number is the pressure at the
  sensor. A weather report usually gives the pressure reduced to sea level, so do not
  take the range from one without converting it.

## Reading what the device printed

A device on a serial port can print anything, so its text is treated as untrusted.

- Each line must match one fixed form in full. Any other line is counted and not
  used: a board prints boot text of its own. Blank lines are ignored.
- No text from the capture is repeated in a result, a message or a refusal. Results
  hold numbers, and the build's hash.
- The sketch prints a line in one call. In two, a piece lost between them could join
  two tries into one line that looks whole.

## Decisions

Benji chose the first two on 2026-12-21. The others are cheap to change until a board
has run the sketch.

1. **The sketch is kept here**, beside the check that reads its lines, so a change to
   what it prints and to the check is one pull request.
2. **What counts as plausible** is what the sensor can report, without its two ends,
   and the range the caller gives. The studio plan does not say more.
3. **Bosch's own driver, unchanged.** It needs no other library, and the build step
   used here accepts none. Its licence, BSD-3-Clause, is beside it.
4. **Any failed try fails the check.** A sensor that answers most of the time has a
   fault.
5. **Only the last run is judged**, so a capture may begin before a restart. A note
   says how many earlier runs there were, and nothing in them fails the check. A
   device that restarts by itself shows only in that note.
6. **The driver's answer is not enough.** It does not check that a measurement ran.
   What the sensor holds after a reset would come out as a believable temperature, so
   the sketch looks at the sensor's status and at the raw values first.
7. **Each try sets the sensor up from the start.** A sensor that lost its power has
   lost its settings, and another sensor has its own calibration.
8. **0x77 first, then 0x76.** The breakout answers on 0x77 as it comes, and can be
   changed to 0x76.

## What a first run still needs

1. A command that builds the sketch from the project's manifest, and a firmware block
   in that manifest.
2. A way to put the program on the board. Nothing here flashes one, and
   `accelerapp flash-command` prints the upload call only for the bus scan.
3. Which board definition to use. The board's OpenPartsCore record does not say which
   of the core's two matches. The sketch compiles for either.
4. The board and its sensor. Also run it with the sensor unplugged, to see the check
   fail. Then unplug the sensor while the sketch runs and plug it in again, to see
   that readings come back.
5. One reading compared with a second instrument.
6. A way to capture a whole day. One reading of a serial port by Oh-Ben-Claw's
   `serial_monitor` lasts at most 60 seconds.

## Sources

Read on 2026-12-21 and 2026-12-22.

- `boschsensortec/BME280_SensorAPI` at tag `bme280_v3.5.1`, commit
  `3ba9abb813660f900365b56e15cac5b7848bb6c4`: `bme280.c`, `bme280.h`,
  `bme280_defs.h` and `LICENSE` are copied byte for byte into the sketch's
  `src/bme280`. A test compares each with its git blob id there. The example
  `examples/temperature/temperature.c` also waits while the status bit is set.
- The Linux kernel's driver for the same sensors, `drivers/iio/pressure/bmp280.h` and
  `bmp280-core.c`: the values after a reset, and what the status bit means.
- `espressif/arduino-esp32` at tag `4.0.0`: `libraries/Wire/src/Wire.cpp`,
  `cores/esp32/esp32-hal-i2c-ng.c`, `cores/esp32/esp32-hal-misc.c`,
  `cores/esp32/USBCDC.cpp`, `boards.txt`, and the two boards' `pins_arduino.h`. In its
  `esp32s3-libs` 4.0.0, `sdkconfig` has `CONFIG_LIBC_NEWLIB_NANO_FORMAT` off, and the
  linked program has the code that prints decimals.
- OpenBuildCore at `ddf32fb3`: the project's manifest. OpenPartsCore at `46ad237e`:
  the breakout's record.
