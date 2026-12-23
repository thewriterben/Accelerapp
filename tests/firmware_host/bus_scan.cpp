// Runs a bus scan test sketch against a simulated I2C bus. The simulation is this
// project's own, so it shows what the sketch prints and not what a board does.
//
// Each argument is one scan, and says what is on the bus during it:
//
//   -            nothing answers
//   bus-off      the board cannot start the bus
//   6A=0,3C=4    what endTransmission() returns at these addresses, which are in
//                hexadecimal. It is 0 for a device that answers. At every other
//                address it returns 2, as it does when nothing answers.
#include <cstdarg>
#include <cstdint>
#include <cstdio>
#include <map>
#include <sstream>
#include <string>

#define ARDUINO_USB_CDC_ON_BOOT 1

static bool starts = true;
static std::map<int, int> codes;

struct HostSerial {
  bool begun;
  void begin(unsigned long) { begun = true; }
  void printf(const char *format, ...) {
    if (!begun) return;
    va_list values;
    va_start(values, format);
    vprintf(format, values);
    va_end(values);
  }
};

struct HostWire {
  int data, clock;  // the pins begin() must be given, -1 for none
  int address;
  bool begin(int sda = -1, int scl = -1) { return starts && sda == data && scl == clock; }
  void beginTransmission(int to) { address = to; }
  uint8_t endTransmission() {
    const auto found = codes.find(address);
    return found == codes.end() ? 2 : uint8_t(found->second);
  }
};

static HostSerial Serial = {false};
static void delay(uint32_t) {}

#if defined(SKETCH_bus_scan_xiao_robot_board)
#define ARDUINO_XIAO_ESP32S3_PLUS
static const uint8_t D4 = 5;
static const uint8_t D5 = 6;
static HostWire Wire = {5, 6, 0};
#include "bus_scan_xiao_robot_board.ino"
#elif defined(SKETCH_bus_scan_qtpy_esp32s3)
#define ARDUINO_ADAFRUIT_QTPY_ESP32S3_NOPSRAM
#define WIRE1_PIN_DEFINED 1
static HostWire Wire1 = {-1, -1, 0};
#include "bus_scan_qtpy_esp32s3.ino"
#endif

int main(int count, char **scans) {
  setup();
  for (int i = 1; i < count; i++) {
    const std::string scan = scans[i];
    starts = scan != "bus-off";
    codes.clear();
    std::stringstream answers(scan);
    for (std::string answer; std::getline(answers, answer, ',');) {
      const size_t equals = answer.find('=');
      if (equals != std::string::npos) {
        codes[std::stoi(answer.substr(0, equals), nullptr, 16)] = std::stoi(answer.substr(equals + 1));
      }
    }
    loop();
  }
  return 0;
}
