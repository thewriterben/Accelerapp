# What to try when a first test fails

A first test can fail for a small reason: a cable that only charges, or a lead that is
not fully in. This page has a list of what to try, in order, for each problem that can
come up between the upload of a test sketch and the first readings of a project. Take
one step, test again, and go on to the next one only if the problem is still there.

**No step was tried on a real board yet.** The steps are put together from what the
makers of the boards, of the sensor's library, of the core and of the upload tool
write, and from this repository's own documents. The numbers in brackets are the
sources at the end of this page. The steps are for the two board families that have a
test sketch (`BUS_SCAN.md`), and for Windows, as the upload call is.

## Where the steps come up

| Where | When |
|---|---|
| The server's `bus_scan_flash_command` and `project_flash_command` | In every answer, as `if_it_fails`: the three lists under "The upload" |
| The server's `bus_scan_check` and `readings_check` | As `next_steps`: a list for each kind of problem that the check found |
| `accelerapp bus-scan-check` and `accelerapp readings-check` | After the notes, or as `next_steps` with `--json` |

`accelerapp flash-command` does not print them: nothing has failed yet, and its last
line stays the reference for the build record. The files that the two checks keep do not
hold them either. They hold what the check found.

## The upload

### The board's port is not in the list

1. Try another USB cable, one that is known to carry data. Some cables only charge. (7,
   6)
2. Plug the cable into another USB port, on the computer itself and not on a hub. (7)
3. Find out which port is the board's: open Device Manager and unfold Ports (COM & LPT),
   unplug the board, plug it in again, and see which entry is new. It may be called only
   USB Serial Device. (5)
4. Put the board into its boot loader by hand, and look for the port again, perhaps
   under another name: hold BOOT, press and let go of RESET (RST on a XIAO), then let go
   of BOOT. (2, 6, 8)

### The upload stops with an error

1. Check that the upload command names the port that the board has now. (10)
2. Close every other program that has the port open, such as a serial monitor, and
   upload again. (10)
3. Put the board into its boot loader by hand and upload again: hold BOOT, press and let
   go of RESET (RST on a XIAO), then let go of BOOT. If the port has another name now,
   ask for the upload command again with that name. (2, 6, 8)
4. If it still stops, hold BOOT down before the upload starts, and keep it down until
   the upload has connected to the board. (11, 7)
5. Try another USB cable, a short one, and another USB port on the computer itself, not
   on a hub. (10, 7)

### The upload ends, and the board prints nothing

1. Press RESET (RST on a XIAO) once: after an upload the program may start only then.
   (3, 6)
2. Look for the board's port again and read from that one. It may not have the name that
   it had during the upload. (8, 2)
3. Read the port at 115200 baud and with its DTR line high. In Oh-Ben-Claw that is lines
   = "both-high" in the port's entry. (19, 6)
4. If you have a multimeter, measure the voltage between the board's 3.3 V pin and GND
   while it is plugged in. Let no probe touch two pins at once. It should be close to
   3.3 V. Well below that, the board does not get enough power: try another cable and
   another USB port. (1, 10, 7)

## The bus scan

`BUS_SCAN.md` says when a scan fails.

### No whole scan

1. Press RESET (RST on a XIAO) once. Then capture at least twenty seconds of what the
   board prints, without timestamps, and check again. (18, 3, 6)
2. Look for the board's port again and read from that one. It may not have the name that
   it had during the upload. (8, 2)
3. Read the port at 115200 baud and with its DTR line high. In Oh-Ben-Claw that is lines
   = "both-high" in the port's entry. (19, 6)
4. If the board prints other lines and no scan, another program may be on it: upload the
   test sketch again. (18)

### The bus did not start

1. Press RESET (RST on a XIAO) once, then capture and check again. (1, 6)
2. If it says so again, upload the same program once more: the test sketch for a bus
   scan, the project's own program for a reading. The fault is most likely in the board
   or in its program and not in a lead: the board starts its bus before it speaks to any
   module. (9, 18, 19)

### Errors on the bus

1. Unplug the board from USB, and from its battery if it has one. Check the lead between
   the board and the module, and press it fully in at both ends. Then plug the board in
   and test again. (13, 14)
2. Unplug the board from USB, and from its battery if it has one. Put another lead
   between the board and the module, then plug the board in and test again. (13, 14)
3. Is the part a bare chip, or a module without pull-up resistors? Then unplug the board
   from USB, and from its battery if it has one, connect SDA and SCL to 3.3 V through a
   resistor each, of 2.2 to 10 kilohms, plug the board in and test again. A bus without
   them can give such errors. (4, 12)

### A part did not answer

An optional part that did not answer gets the same steps, marked as only for a part that
is fitted. The scan passes without it.

1. Look where the module is plugged in. On the QT Py it has to be the plug-in socket:
   the pins SDA and SCL are another bus. On the XIAO Robot Board it has to be one of the
   two Grove I2C ports. If it is not, unplug the board from USB, and from its battery if
   it has one, move the lead, plug the board in and test again. (1, 6, 13, 14, 18)
2. Unplug the board from USB, and from its battery if it has one. Check the lead between
   the board and the module, and press it fully in at both ends. Then plug the board in
   and test again. (13, 14)
3. Look at the module's power light, if it has one. It should be lit while the board is
   plugged in. If it is dark, the module probably gets no power. (4)
4. Read the name printed on the module. Is it the one that the project names? If the bus
   scan found something at an address that the project does not name, it may be this
   module. (13)
5. Unplug the board from USB, and from its battery if it has one. Put another lead
   between the board and the module, then plug the board in and test again. (13, 14)
6. If you have a multimeter, measure the voltage between the module's power pin (VIN or
   3V3, as printed on the module) and its GND pin while the board is plugged in. Let no
   probe touch two pins at once. On the QT Py's plug-in socket it should be close to
   3.3 V. With none, the lead or the socket brings no power. (1, 16)

## The readings

`READINGS_CHECK.md` says when the readings fail. When tries gave no reading, the steps
are those for the last of them: the bus did not start, a part did not answer, another
sensor answered, or the sensor did not get ready. The last three headings are only for
a check that asks for hours, such as a day.

### No whole line

1. Press RESET (RST on a XIAO) once. Then capture at least a minute of what the board
   prints, without timestamps, and check again: the sketch prints about every ten
   seconds. (19, 3, 6)
2. Look for the board's port again and read from that one. It may not have the name that
   it had during the upload. (8, 2)
3. Read the port at 115200 baud and with its DTR line high. In Oh-Ben-Claw that is lines
   = "both-high" in the port's entry. (19, 6)
4. Upload the project's program again: the bus scan's test sketch may still be on the
   board. (19)

### Another build printed the lines

1. The board runs another build than the one this check looks at. Upload the project's
   last build again, then capture and check again. (19)

### Another sensor answered

1. Read the name printed on the module. The project needs a BME280. A BMP280 or a BME680
   can answer at the same address and is another sensor. (17, 15)
2. Unplug the board from USB, and from its battery if it has one. Check the lead between
   the board and the module, and press it fully in at both ends. Then plug the board in
   and test again. (13, 14)
3. Unplug the board from USB, and from its battery if it has one. Put another lead
   between the board and the module, then plug the board in and test again. (13, 14)

### The sensor did not get ready

1. Unplug the board from USB, and from its battery if it has one. Check the lead between
   the board and the module, and press it fully in at both ends. Then plug the board in
   and test again. (13, 14)
2. Unplug the board from USB, and from its battery if it has one. Put another lead
   between the board and the module, then plug the board in and test again. (13, 14)

### A reading at an end of what the sensor can report

1. Test in ordinary room air. At a true humidity of 100 % this check fails too. (19)
2. Unplug the board from USB, and from its battery if it has one. Check the lead between
   the board and the module, and press it fully in at both ends. Then plug the board in
   and test again. (13, 14)
3. Unplug the board from USB, and from its battery if it has one. Put another lead
   between the board and the module, then plug the board in and test again. (13, 14)

### A reading outside the range given

1. Check the range that was given: its unit, and where the numbers came from. A weather
   report usually gives the pressure for sea level, and the sensor measures it where it
   stands. (19)
2. Compare with a second instrument beside the sensor. If the two agree, the range was
   wrong. Do not widen it only to pass. (19)

### No count since the start

1. Capture at least a minute of what the board prints again, without timestamps, and
   check again: after each reading the board prints its count in a line of its own. (19)
2. If no line begins with `OBC-SINCE-START`, the program on the board is older than the
   count. Build the project's program again and upload it. The hours then begin again.
   (19)

### The board did not run long enough

1. Leave the board running until the hours are over, and check again. Do not press RESET
   and do not unplug it: each start begins the count again. (19)
2. If it should have run longer, see whether opening the port starts the board again:
   take two captures a few minutes apart. If `boot=` differs between them, the hours
   cannot be read this way. (19)
3. Leave the board on one USB supply for all the hours. Moving its cable, for example
   from a charger to the computer, starts it again. (19)

### Too long between two tries

1. Press RESET and let the hours run again. If it happens again, keep both results: the
   sketch does not wait that long by itself, and nothing here explains it yet. (19)

## How the steps are kept

- The table is in `src/accelerapp/firmware/first_test.py`. A test compares this page
  with it, the sources too, so change both together.
- A check can report a problem only with its kind, and a kind without steps is an error.
  So no problem is left without a step.
- The notes of a check have no steps, except the one about an optional part that did not
  answer. A check that is refused has none either: its message says why.
- A step with a multimeter is the last of its list and starts with "If you have a
  multimeter" (Benji's choice, 2026-12-25).
- An optional part that did not answer has steps too, marked as only for a part that is
  fitted (Benji's choice, 2026-12-25).
- Before a hand touches the wiring, the step has the board unplugged from USB, and from
  its battery if it has one. I2C is not made for plugging and unplugging while the power
  is on.
- Where a page says to check the wiring, the steps say what that means for a lead that
  plugs in: see that it is in the right socket, press it fully in at both ends, and try
  another one.
- That the board's port may have another name after an upload is our own conclusion. The
  core's page on flashing over USB says that a board in its boot loader shows up as a new
  device among the ports.
- That a module with a dark power light probably gets no power is our own conclusion too.
  The board maker's page only says to check that the light is on.
- That a bus which does not start most likely points to the board or its program is our own
  conclusion too. In the core's source, the start of the bus never looks at the two lines.
- When an upload stops, another cable comes last. The port was in the list, so the cable
  carries data: that is our own conclusion as well.
- "Let no probe touch two pins at once" is a precaution of our own, without a source.
- The module's power pin has two names in its step, VIN and 3V3. VIN is the name on
  Adafruit's BME280 breakout, as its page of pins shows it (16). 3V3 is the name on
  SparkFun's BME280 breakout, the alternate that OpenBuildCore's project
  `env-monitor-modules` lists for the module (a scan can be judged with it: `BUS_SCAN.md`,
  "A build with an alternate part"). That name comes from the part's record in
  OpenPartsCore, not from a page in the sources. Adafruit's breakout has a pin 3Vo as well, which that part's
  record lists as a power output: the step means VIN there.
- Left out: scanning once more, because the sketch scans again every few seconds and the
  check uses the last whole scan. Left out too: every step for which no source was found,
  such as testing one module at a time.

## Sources

Read on 2026-12-25.

1. <https://learn.adafruit.com/adafruit-qt-py-esp32-s3/pinouts>
2. <https://learn.adafruit.com/adafruit-qt-py-esp32-s3/factory-reset>
3. <https://learn.adafruit.com/adafruit-qt-py-esp32-s3/arduino-ide-setup-4mb-2mb-psram>
4. <https://learn.adafruit.com/adafruit-qt-py-esp32-s3/i2c-scan-test>
5. <https://learn.adafruit.com/adafruit-qt-py-esp32-s3/advanced-serial-console-on-windows>
6. <https://wiki.seeedstudio.com/xiao_robot_kit_getting_started/>
7. <https://github.com/espressif/arduino-esp32/blob/4.0.0/docs/en/troubleshooting.rst>
8. <https://github.com/espressif/arduino-esp32/blob/4.0.0/docs/en/tutorials/cdc_dfu_flash.rst>
9. <https://github.com/espressif/arduino-esp32/blob/4.0.0/cores/esp32/esp32-hal-i2c-ng.c>
10. <https://github.com/espressif/esptool/blob/v5.3.1/docs/en/troubleshooting.rst>
11. <https://github.com/espressif/esptool/blob/v5.3.1/docs/en/advanced-topics/boot-mode-selection.rst>
12. <https://github.com/espressif/esp-idf/blob/v6.1.1/components/esp_driver_i2c/include/driver/i2c_master.h>
13. <https://learn.adafruit.com/scanning-i2c-addresses/troubleshooting>
14. <https://learn.adafruit.com/working-with-i2c-devices/hot-swapping>
15. <https://learn.adafruit.com/i2c-addresses/the-list>
16. <https://learn.adafruit.com/adafruit-bme280-humidity-barometric-pressure-temperature-sensor-breakout/pinouts>
17. <https://github.com/adafruit/Adafruit_BME280_Library/blob/2.3.0/examples/bme280test/bme280test.ino>
18. <https://github.com/thewriterben/Accelerapp/blob/main/docs/BUS_SCAN.md>
19. <https://github.com/thewriterben/Accelerapp/blob/main/docs/READINGS_CHECK.md>
