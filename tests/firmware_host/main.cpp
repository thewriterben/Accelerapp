// Runs the env-monitor-modules sketch, with Bosch's driver, against a simulated
// BME280. The simulation is this project's own model of the sensor, so it shows
// how the sketch behaves and not how the sensor does.
//
// The first argument is the random number of this start, in hexadecimal. Each
// further argument is one try, or as many tries as the number after a * in it,
// so that works*8640 is about a day. It says what the sensor is like then:
//
//   works        a sensor on 0x77
//   higher       the same, with more of each of the three quantities
//   lower        the same, with less of each
//   stands-still the same, on a board that first does nothing for 90 seconds
//   at-0x76      a sensor on 0x76
//   absent       nothing answers
//   other-part   a part on 0x77 with another chip id
//   breaks-off   a sensor whose exchange fails when the reading is fetched
//   no-start     a sensor that takes its settings and never measures
//   too-slow     a sensor that is still measuring when it is read, and has done
//                only its temperature
//   at-0x80000   a sensor whose true temperature equals its value after a reset
//   too-hot      a sensor that reads beyond its range
//   bus-off      the board cannot start the bus
#include <cstdarg>
#include <cstdlib>
#include <string>
#include <vector>

#include "host.h"

#include "env_monitor_modules.ino"

static std::string sensor;
static uint8_t registers[256];
static int64_t clockMicroseconds = 0;
static int64_t readyAt = -1;  // when the measurement that is running ends, -1 for none
static uint32_t randomNumber = 0;
static uint8_t addressed = 0;
static std::vector<uint8_t> sent;
static std::vector<uint8_t> received;
static size_t taken = 0;

HostSerial Serial;
HostWire Wire1;

static void put(uint8_t at, int value) {  // sixteen bits, the low byte first
  registers[at] = value & 0xFF;
  registers[at + 1] = (value >> 8) & 0xFF;
}

static void put(uint8_t at, uint32_t pressure, uint32_t temperature, uint32_t humidity) {
  const uint8_t raw[] = {
    uint8_t(pressure >> 12), uint8_t(pressure >> 4), uint8_t(pressure << 4), uint8_t(temperature >> 12),
    uint8_t(temperature >> 4), uint8_t(temperature << 4), uint8_t(humidity >> 8), uint8_t(humidity)
  };
  memcpy(registers + at, raw, sizeof(raw));
}

static void reset() {
  memset(registers, 0, sizeof(registers));
  readyAt = -1;
  registers[0xD0] = sensor == "other-part" ? 0x58 : 0x60;
  // Calibration for temperature and pressure, with the raw values in measured():
  // the calculation example of Bosch's data sheet for the BMP280, whose formulas
  // are the same. Its results are 25.08 C and 1006.53 hPa.
  const int calibration[] = {27504, 26435, -1000, 36477, -10685, 3024, 2855, 140, -7, 15500, -14600, 6000};
  for (int i = 0; i < 12; i++) put(uint8_t(0x88 + 2 * i), calibration[i]);
  // For humidity all but the second value are 0, which leaves raw * 128 / 65536.
  put(0xE1, 128);
  put(0xF7, 0x80000, 0x80000, 0x8000);
}

static void measured() {
  if (readyAt < 0 || clockMicroseconds < readyAt) return;
  readyAt = -1;
  registers[0xF3] = 0;
  uint32_t pressure = 415148, temperature = 519888, humidity = 23040;
  if (sensor == "at-0x80000") temperature = 0x80000;
  if (sensor == "too-hot") temperature = 0xFFFF0;
  // The raw pressure is the one that falls when its quantity rises.
  if (sensor == "higher") pressure -= 5000, temperature += 10000, humidity += 2000;
  if (sensor == "lower") pressure += 5000, temperature -= 10000, humidity -= 2000;
  // A quantity whose oversampling is not set is not measured.
  put(0xF7, registers[0xF4] & 0x1C ? pressure : 0x80000, registers[0xF4] & 0xE0 ? temperature : 0x80000,
      registers[0xF2] & 0x07 ? humidity : 0x8000);
}

static bool answers(uint8_t address) {
  return sensor != "absent" && address == (sensor == "at-0x76" ? 0x76 : 0x77);
}

bool HostWire::begin() {
  if (sensor == "stands-still") clockMicroseconds += 90000000;
  return sensor != "bus-off";
}

void HostWire::beginTransmission(uint8_t address) {
  addressed = address;
  sent.clear();
}

size_t HostWire::write(uint8_t value) {
  sent.push_back(value);
  return 1;
}

size_t HostWire::write(const uint8_t *values, size_t length) {
  sent.insert(sent.end(), values, values + length);
  return length;
}

uint8_t HostWire::endTransmission(bool stop) {
  if (!stop) return 0;  // as in the core: nothing is sent before requestFrom()
  if (!answers(addressed)) return 2;
  for (size_t i = 0; i + 1 < sent.size(); i += 2) {  // each register with its value
    registers[sent[i]] = sent[i + 1];
    if (sent[i] == 0xE0 && sent[i + 1] == 0xB6) reset();
    if (sent[i] == 0xF4 && (sent[i + 1] & 3) == 1) {  // measure once
      registers[0xF4] &= 0xFC;
      if (sensor == "no-start") continue;
      if (sensor == "too-slow") put(0xF7, 0x80000, 519888, 0x8000);
      readyAt = clockMicroseconds + (sensor == "too-slow" ? 1000000 : 9000);
      registers[0xF3] = 0x08;
    }
  }
  return 0;
}

size_t HostWire::requestFrom(uint8_t address, size_t length, bool) {
  measured();
  received.clear();
  taken = 0;
  const bool breaksOff = sensor == "breaks-off" && sent[0] == 0xF7;
  if (!answers(address) || breaksOff) return 0;
  received.assign(registers + sent[0], registers + sent[0] + length);
  return length;
}

int HostWire::read() {
  return taken < received.size() ? received[taken++] : -1;
}

size_t HostSerial::printf(const char *format, ...) {
  va_list values;
  va_start(values, format);
  const int length = vprintf(format, values);
  va_end(values);
  return length;
}

const esp_app_desc_t *esp_app_get_description() {
  static esp_app_desc_t description;
  for (uint8_t i = 0; i < 32; i++) description.app_elf_sha256[i] = i;
  return &description;
}

uint32_t esp_random() {
  return randomNumber;
}

int64_t esp_timer_get_time() {
  return clockMicroseconds;
}

void delay(uint32_t milliseconds) {
  clockMicroseconds += int64_t(milliseconds) * 1000;
}

void delayMicroseconds(uint32_t microseconds) {
  clockMicroseconds += microseconds;
}

int main(int count, char **words) {
  if (count < 3) return 2;
  randomNumber = strtoul(words[1], nullptr, 16);
  setup();
  for (int i = 2; i < count; i++) {
    const std::string word = words[i];
    const size_t star = word.find('*');
    if (sensor != word.substr(0, star)) {
      sensor = word.substr(0, star);
      reset();  // it was changed, so it starts from nothing
    }
    int left = star == std::string::npos ? 1 : atoi(word.c_str() + star + 1);
    while (left-- > 0) loop();
  }
  return 0;
}
