// Bus scan test firmware for the Adafruit QT Py ESP32-S3.
//
// UNCOMPILED: no Arduino tool has built this sketch and no board has run it.
// It was written from the source of the ESP32 Arduino core 4.0.0; see
// docs/BUS_SCAN.md, which also says what is still to be done.
//
// Flashed before a project's own firmware. It scans the board's plug-in
// (STEMMA QT) socket and prints what answered, over and over, so a capture
// started late still holds a whole scan. It sends no data to any module: each
// address is only asked whether something is there.
//
// The lines it prints are read by accelerapp.firmware.bus_scan, which accepts
// these forms and no others. Change them in both places.

#include <Arduino.h>
#include <Wire.h>

#if !defined(ARDUINO_ADAFRUIT_QTPY_ESP32S3_NOPSRAM) && !defined(ARDUINO_ADAFRUIT_QTPY_ESP32S3_N4R2)
#error "This sketch is for the Adafruit QT Py ESP32-S3: choose that board."
#endif

// Without this setting Serial is a pair of pins, not the board's USB port.
#if !ARDUINO_USB_CDC_ON_BOOT
#error "Set USB CDC On Boot to Enabled, which is the default for this board."
#endif

// The socket is the board's second I2C pair, SDA1 and SCL1. The core gives
// those pins to Wire1 when the board's pins_arduino.h defines this name.
#ifndef WIRE1_PIN_DEFINED
#error "This core does not give Wire1 the pins of the plug-in socket."
#endif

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
  Serial.printf("OBC-BUS-SCAN v1 begin board=adafruit-qtpy-esp32s3 sda=SDA1 scl=SCL1 scan=%lu\n", scanNumber);
  if (!Wire1.begin()) {
    Serial.printf("bus start-failed\n");
  } else {
    for (uint8_t address = FIRST_ADDRESS; address <= LAST_ADDRESS; address++) {
      Wire1.beginTransmission(address);
      const uint8_t code = Wire1.endTransmission();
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
