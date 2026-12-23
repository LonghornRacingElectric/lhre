#pragma once

// Wire protocol for the multi-process host integration harness (SIL).
// Messages are single-line UTF-8 JSON objects (NDJSON) exchanged over a
// loopback TCP socket so stdout and stderr stay free for logs and sanitizers.

#include <cstddef>
#include <cstdint>
#include <string>
#include <utility>
#include <vector>

#include "lhal/can.hpp"

namespace lhre::sil {

inline constexpr size_t kMaxLineBytes = 64u * 1024u;

struct AdcDescriptor {
  std::string name;
  size_t channels = 0;
  uint16_t full_scale = 4095;
};

struct NodeDescriptor {
  std::string name;
  std::vector<std::string> buses;
  std::vector<std::pair<std::string, bool>> gpio_inputs;
  std::vector<std::pair<std::string, bool>> gpio_outputs;
  std::vector<AdcDescriptor> adcs;
};

enum class CommandKind {
  kWelcome,
  kCanRx,
  kSetGpio,
  kSetAdc,
  kSetAdcAlive,
  kStep,
  kShutdown,
};

struct Command {
  CommandKind kind = CommandKind::kShutdown;
  std::string bus;
  lhal::CanFrame frame;
  std::string pin;
  bool level = false;
  std::string adc;
  size_t channel = 0;
  bool has_volts = false;
  uint16_t counts = 0;
  float volts = 0.0f;
  float vref = 3.3f;
  bool alive = true;
  uint32_t dt_ms = 1;
};

std::string BytesToHex(const uint8_t* data, size_t len);
bool HexToBytes(const std::string& hex, uint8_t* out, size_t max_len,
                uint8_t* out_len);

std::string EncodeHello(const NodeDescriptor& desc);
std::string EncodeCanTx(const std::string& bus, const lhal::CanFrame& frame);
std::string EncodeGpio(const std::string& pin, bool level);
std::string EncodeStepDone(uint32_t time_ms);
std::string EncodeError(const std::string& message);

bool ParseCommand(const std::string& line, Command* out, std::string* error);

}  // namespace lhre::sil
