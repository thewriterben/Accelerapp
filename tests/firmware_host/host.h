// Stands in for the ESP32 Arduino core, so that the env-monitor-modules sketch
// can be compiled and run on a PC. tests/test_firmware_readings.py gives the
// headers the sketch asks for (Arduino.h, Wire.h, ...) this file's content.
#pragma once

#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstring>

#define ARDUINO_ADAFRUIT_QTPY_ESP32S3_NOPSRAM
#define ARDUINO_USB_CDC_ON_BOOT 1
#define WIRE1_PIN_DEFINED

typedef struct {
  uint8_t app_elf_sha256[32];
} esp_app_desc_t;

const esp_app_desc_t *esp_app_get_description();
uint32_t esp_random();
int64_t esp_timer_get_time();
void delay(uint32_t milliseconds);
void delayMicroseconds(uint32_t microseconds);

struct HostSerial {
  void begin(unsigned long) {}
  size_t printf(const char *format, ...);
};
extern HostSerial Serial;

struct HostWire {
  bool begin();
  void beginTransmission(uint8_t address);
  size_t write(uint8_t value);
  size_t write(const uint8_t *values, size_t length);
  uint8_t endTransmission(bool stop);
  size_t requestFrom(uint8_t address, size_t length, bool stop);
  int read();
};
extern HostWire Wire1;
