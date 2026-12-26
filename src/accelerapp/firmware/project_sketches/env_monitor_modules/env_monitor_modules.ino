// Readings of the project env-monitor-modules: temperature, humidity and
// pressure from the BME280 breakout on the plug-in socket of an Adafruit
// QT Py ESP32-S3.
//
// NOT YET RUN. No board has run this sketch. docs/READINGS_CHECK.md says what
// it was compiled with.
//
// About every ten seconds it tries to read the sensor, and prints two lines over
// USB: the reading, or why there is none, and what it has counted since its start.
// accelerapp/firmware/readings.py reads these lines, so change them in both places.
//
// src/bme280 is Bosch's own driver for the sensor, version 3.5.1, unchanged.

#include <Arduino.h>
#include <Wire.h>
#include <esp_app_desc.h>
#include <esp_random.h>
#include <esp_timer.h>
#include <math.h>

#include "src/bme280/bme280.h"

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

const uint32_t PAUSE_MS = 10000;

// This sketch's own result of a try. The driver's own are -6 to 1.
const int8_t NO_NEW_MEASUREMENT = -100;

// The SHA-256 of this build's ELF file, which the build writes into the program.
char elf[2 * sizeof(esp_app_desc_t::app_elf_sha256) + 1];

// Drawn at each start. It shows a restart that falls between two captures.
uint32_t boot = 0;

// The count since the start. It is kept in RAM, so each start begins it again.
uint32_t tries = 0;
uint32_t failed = 0;
char lastFailed[136] = "";  // which try, when and why. Empty while none has failed.
uint32_t previousTry = 0;   // when it ended, in seconds since the start
uint32_t longestPause = 0;  // between two tries, or between the start and the first
struct bme280_data lowest = {};
struct bme280_data highest = {};

int8_t busRead(uint8_t reg, uint8_t *data, uint32_t length, void *context) {
  const uint8_t address = *static_cast<uint8_t *>(context);
  Wire1.beginTransmission(address);
  Wire1.write(reg);
  if (Wire1.endTransmission(false) != 0 || Wire1.requestFrom(address, (size_t)length, true) != length) {
    return BME280_E_COMM_FAIL;
  }
  for (uint32_t i = 0; i < length; i++) {
    data[i] = Wire1.read();
  }
  return BME280_OK;
}

int8_t busWrite(uint8_t reg, const uint8_t *data, uint32_t length, void *context) {
  Wire1.beginTransmission(*static_cast<uint8_t *>(context));
  Wire1.write(reg);
  Wire1.write(data, length);
  return Wire1.endTransmission(true) == 0 ? BME280_OK : BME280_E_COMM_FAIL;
}

// Not delay(), which counts whole milliseconds and can end one early.
void waitMicroseconds(uint32_t period, void *) {
  delayMicroseconds(period);
}

// One measurement, set up from the start each time: a sensor that lost its power
// has lost its settings, and another sensor has its own calibration.
int8_t measure(uint8_t address, struct bme280_data *data) {
  struct bme280_dev device = {};
  device.intf = BME280_I2C_INTF;
  device.intf_ptr = &address;
  device.read = busRead;
  device.write = busWrite;
  device.delay_us = waitMicroseconds;

  struct bme280_settings settings = {};
  settings.osr_t = BME280_OVERSAMPLING_1X;
  settings.osr_p = BME280_OVERSAMPLING_1X;
  settings.osr_h = BME280_OVERSAMPLING_1X;
  settings.filter = BME280_FILTER_COEFF_OFF;

  uint32_t period = 0;
  int8_t result = bme280_init(&device);  // this also resets the sensor
  if (result == BME280_OK) result = bme280_set_sensor_settings(BME280_SEL_ALL_SETTINGS, &settings, &device);
  if (result == BME280_OK) result = bme280_set_sensor_mode(BME280_POWERMODE_FORCED, &device);
  if (result == BME280_OK) result = bme280_cal_meas_delay(&period, &settings);
  if (result != BME280_OK) return result;
  waitMicroseconds(period, nullptr);

  // The driver does not check that the measurement ran and ended. What the
  // registers hold after a reset would come out as a believable temperature.
  // All eight bytes, because one true value can equal its value after a reset.
  // The status bit is set while the sensor measures, whatever its name says.
  const uint8_t afterReset[BME280_LEN_P_T_H_DATA] = {0x80, 0, 0, 0x80, 0, 0, 0x80, 0};
  uint8_t raw[BME280_LEN_P_T_H_DATA];
  uint8_t status = 0;
  result = bme280_get_regs(BME280_REG_STATUS, &status, 1, &device);
  if (result == BME280_OK) result = bme280_get_regs(BME280_REG_DATA, raw, sizeof(raw), &device);
  if (result != BME280_OK) return result;
  if ((status & BME280_STATUS_MEAS_DONE) != 0 || memcmp(raw, afterReset, sizeof(raw)) == 0) {
    return NO_NEW_MEASUREMENT;
  }
  return bme280_get_sensor_data(BME280_ALL, data, &device);
}

// Adds the try that just ended. `reading` is null when it gave none.
void addToCount(const struct bme280_data *reading, const char *outcome, uint32_t seconds) {
  if (seconds - previousTry > longestPause) longestPause = seconds - previousTry;
  previousTry = seconds;
  if (reading == nullptr) {
    failed++;
    snprintf(lastFailed, sizeof(lastFailed), " last_n=%lu last_up_s=%lu %s",
             (unsigned long)tries, (unsigned long)seconds, outcome + strlen("failed "));
    return;
  }
  if (tries - failed == 1) lowest = highest = *reading;
  lowest.temperature = fmin(lowest.temperature, reading->temperature);
  lowest.humidity = fmin(lowest.humidity, reading->humidity);
  lowest.pressure = fmin(lowest.pressure, reading->pressure);
  highest.temperature = fmax(highest.temperature, reading->temperature);
  highest.humidity = fmax(highest.humidity, reading->humidity);
  highest.pressure = fmax(highest.pressure, reading->pressure);
}

// The CRC-32 that zlib computes.
uint32_t checkValue(const char *text) {
  uint32_t crc = 0xFFFFFFFF;
  for (; *text != '\0'; text++) {
    crc ^= static_cast<uint8_t>(*text);
    for (int bit = 0; bit < 8; bit++) crc = (crc & 1) != 0 ? (crc >> 1) ^ 0xEDB88320 : crc >> 1;
  }
  return ~crc;
}

// One such line stands for every try since the start, so it ends in a check
// value, and a line that was damaged on its way is not used.
void printCount(uint32_t seconds) {
  char ends[128] = "no_reading";
  if (tries > failed) {
    snprintf(ends, sizeof(ends), "temperature_c=%.2f..%.2f humidity_pct=%.2f..%.2f pressure_hpa=%.2f..%.2f",
             lowest.temperature, highest.temperature, lowest.humidity, highest.humidity,
             lowest.pressure / 100.0, highest.pressure / 100.0);
  }
  char line[512];
  snprintf(line, sizeof(line),
           "OBC-SINCE-START v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=%s boot=%08lx "
           "n=%lu up_s=%lu failed=%lu%s longest_pause_s=%lu %s",
           elf, (unsigned long)boot, (unsigned long)tries, (unsigned long)seconds,
           (unsigned long)failed, lastFailed, (unsigned long)longestPause, ends);
  Serial.printf("%s crc=%08lx\n", line, (unsigned long)checkValue(line));
}

void setup() {
  Serial.begin(115200);
  const uint8_t *hash = esp_app_get_description()->app_elf_sha256;
  for (size_t i = 0; i < sizeof(esp_app_desc_t::app_elf_sha256); i++) {
    snprintf(elf + 2 * i, 3, "%02x", hash[i]);
  }
  boot = esp_random();
}

void loop() {
  struct bme280_data data = {};
  char outcome[96];
  bool reading = false;

  tries++;
  if (!Wire1.begin()) {
    snprintf(outcome, sizeof(outcome), "failed bus=off");
  } else {
    // The breakout answers on 0x77 as it comes, and can be changed to 0x76.
    uint8_t address = BME280_I2C_ADDR_SEC;
    const int8_t at77 = measure(address, &data);
    int8_t at76 = BME280_OK;
    if (at77 != BME280_OK) {
      address = BME280_I2C_ADDR_PRIM;
      at76 = measure(address, &data);
    }
    if (at76 != BME280_OK) {
      snprintf(outcome, sizeof(outcome), "failed at_0x77=%d at_0x76=%d", at77, at76);
    } else {
      reading = true;
      snprintf(outcome, sizeof(outcome), "sensor=0x%02x temperature_c=%.2f humidity_pct=%.2f pressure_hpa=%.2f",
               address, data.temperature, data.humidity, data.pressure / 100.0);
    }
  }

  // Each line in one call. In two, a lost piece could join two tries into one.
  const uint32_t seconds = esp_timer_get_time() / 1000000;
  Serial.printf("OBC-READING v1 project=env-monitor-modules board=adafruit-qtpy-esp32s3 elf=%s boot=%08lx n=%lu up_s=%lu %s\n",
                elf, (unsigned long)boot, (unsigned long)tries, (unsigned long)seconds, outcome);
  addToCount(reading ? &data : nullptr, outcome, seconds);
  printCount(seconds);
  delay(PAUSE_MS);
}
