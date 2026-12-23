// Bus scan test firmware for the Seeed Studio XIAO Robot Board, which has a
// XIAO ESP32-S3 Plus module soldered on.
//
// NOT YET RUN: it compiles for the module's definition in the ESP32 Arduino
// core 4.0.0 (2026-12-22), and no board has run it. See docs/BUS_SCAN.md, which
// also says what is still to be done.
//
// Flashed before a project's own firmware. It scans the bus that the board's
// motion sensor and its two Grove I2C ports share, and prints what answered,
// over and over, so a capture started late still holds a whole scan. It sends
// no data to any device: each address is only asked whether something is there.
//
// It uses two of the module's pins, D4 and D5, and sets no other. On this board
// the others go to the motor drivers, the servo ports and more.
//
// The core's board definition is the module's. This also compiles for a module
// that is not on a Robot Board, and prints the Robot Board's name there too.
//
// The lines it prints are read by accelerapp.firmware.bus_scan, which accepts
// these forms and no others. Change them in both places.

#include <Arduino.h>
#include <Wire.h>

#if !defined(ARDUINO_XIAO_ESP32S3_PLUS)
#error "This sketch is for the XIAO Robot Board: choose its module, XIAO_ESP32S3_PLUS."
#endif

// Without this setting Serial is a pair of pins, not the module's USB port.
#if !ARDUINO_USB_CDC_ON_BOOT
#error "Set USB CDC On Boot to Enabled, which is the default for this board."
#endif

// The board has I2C data on D4 and the clock on D5, and Seeed's pin table gives
// those as GPIO 5 and GPIO 6. Other pins of the board go to its motor drivers.
static_assert(D4 == 5 && D5 == 6, "This core gives D4 and D5 other pins than the board has.");

// The addresses the I2C specification leaves to devices.
const uint8_t FIRST_ADDRESS = 0x08;
const uint8_t LAST_ADDRESS = 0x77;

// What endTransmission() returns when a device answers, and when none does.
const uint8_t ANSWERED = 0;
const uint8_t NO_ANSWER = 2;

const uint32_t PAUSE_MS = 3000;

unsigned long scanNumber = 0;

void setup() {
  Serial.begin(115200);
}

void loop() {
  unsigned int found = 0;
  unsigned int errors = 0;

  scanNumber++;
  Serial.printf("OBC-BUS-SCAN v1 begin board=xiao-robot-board sda=D4 scl=D5 scan=%lu\n", scanNumber);
  if (!Wire.begin(D4, D5)) {
    Serial.printf("bus start-failed\n");
  } else {
    for (uint8_t address = FIRST_ADDRESS; address <= LAST_ADDRESS; address++) {
      Wire.beginTransmission(address);
      const uint8_t code = Wire.endTransmission();
      if (code == ANSWERED) {
        Serial.printf("found 0x%02X\n", address);
        found++;
      } else if (code != NO_ANSWER) {
        Serial.printf("error 0x%02X code=%u\n", address, code);
        errors++;
      }
    }
  }
  Serial.printf("OBC-BUS-SCAN v1 end scan=%lu found=%u errors=%u\n", scanNumber, found, errors);
  delay(PAUSE_MS);
}
