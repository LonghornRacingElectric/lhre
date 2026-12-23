#include "tools/sil/protocol.hpp"

#include <cmath>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <limits>
#include <unordered_map>

namespace lhre::sil {
namespace {

constexpr char kHexDigits[] = "0123456789abcdef";

void AppendEscapedString(std::string* out, const std::string& value) {
  out->push_back('"');
  for (unsigned char ch : value) {
    switch (ch) {
      case '"':
        out->append("\\\"");
        break;
      case '\\':
        out->append("\\\\");
        break;
      case '\b':
        out->append("\\b");
        break;
      case '\f':
        out->append("\\f");
        break;
      case '\n':
        out->append("\\n");
        break;
      case '\r':
        out->append("\\r");
        break;
      case '\t':
        out->append("\\t");
        break;
      default:
        if (ch < 0x20u) {
          char buf[7];
          std::snprintf(buf, sizeof(buf), "\\u%04x", ch);
          out->append(buf);
        } else {
          out->push_back(static_cast<char>(ch));
        }
        break;
    }
  }
  out->push_back('"');
}

int HexNibble(char ch) {
  if (ch >= '0' && ch <= '9') return ch - '0';
  if (ch >= 'a' && ch <= 'f') return ch - 'a' + 10;
  if (ch >= 'A' && ch <= 'F') return ch - 'A' + 10;
  return -1;
}

enum class ValueKind { kString, kBool, kNumber };

struct JsonValue {
  ValueKind kind = ValueKind::kBool;
  std::string str;
  bool boolean = false;
  bool is_integer = false;
  bool is_negative = false;
  uint64_t uint_val = 0;
  double double_val = 0.0;
};

class JsonObjectParser {
 public:
  explicit JsonObjectParser(const std::string& input) : input_(input) {}

  bool Parse(std::unordered_map<std::string, JsonValue>* out,
             std::string* error) {
    SkipWs();
    if (!Consume('{')) {
      return Fail(error, "expected '{'");
    }
    SkipWs();
    if (Peek() == '}') {
      ++pos_;
      SkipWs();
      if (pos_ != input_.size()) {
        return Fail(error, "trailing characters after object");
      }
      return true;
    }
    for (;;) {
      SkipWs();
      std::string key;
      if (!ParseString(&key, error)) {
        return false;
      }
      SkipWs();
      if (!Consume(':')) {
        return Fail(error, "expected ':' after key");
      }
      SkipWs();
      JsonValue val;
      if (!ParseValue(&val, error)) {
        return false;
      }
      auto [it, inserted] = out->emplace(std::move(key), std::move(val));
      if (!inserted) {
        return Fail(error, "duplicate key '" + it->first + "'");
      }
      SkipWs();
      if (Consume(',')) {
        continue;
      }
      if (Consume('}')) {
        break;
      }
      return Fail(error, "expected ',' or '}' in object");
    }
    SkipWs();
    if (pos_ != input_.size()) {
      return Fail(error, "trailing characters after object");
    }
    return true;
  }

 private:
  static bool Fail(std::string* error, const std::string& msg) {
    if (error != nullptr) *error = msg;
    return false;
  }

  char Peek() const { return pos_ < input_.size() ? input_[pos_] : '\0'; }

  bool Consume(char ch) {
    if (pos_ < input_.size() && input_[pos_] == ch) {
      ++pos_;
      return true;
    }
    return false;
  }

  void SkipWs() {
    while (pos_ < input_.size()) {
      const char ch = input_[pos_];
      if (ch == ' ' || ch == '\t' || ch == '\r' || ch == '\n') {
        ++pos_;
      } else {
        break;
      }
    }
  }

  bool ParseHex4(uint32_t* out, std::string* error) {
    if (pos_ + 4 > input_.size()) {
      return Fail(error, "truncated unicode escape");
    }
    uint32_t val = 0;
    for (int i = 0; i < 4; ++i) {
      const int n = HexNibble(input_[pos_ + static_cast<size_t>(i)]);
      if (n < 0) {
        return Fail(error, "invalid unicode escape");
      }
      val = (val << 4u) | static_cast<uint32_t>(n);
    }
    pos_ += 4;
    *out = val;
    return true;
  }

  static void AppendUtf8(std::string* out, uint32_t cp) {
    if (cp <= 0x7Fu) {
      out->push_back(static_cast<char>(cp));
    } else if (cp <= 0x7FFu) {
      out->push_back(static_cast<char>(0xC0u | (cp >> 6u)));
      out->push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else if (cp <= 0xFFFFu) {
      out->push_back(static_cast<char>(0xE0u | (cp >> 12u)));
      out->push_back(static_cast<char>(0x80u | ((cp >> 6u) & 0x3Fu)));
      out->push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    } else {
      out->push_back(static_cast<char>(0xF0u | (cp >> 18u)));
      out->push_back(static_cast<char>(0x80u | ((cp >> 12u) & 0x3Fu)));
      out->push_back(static_cast<char>(0x80u | ((cp >> 6u) & 0x3Fu)));
      out->push_back(static_cast<char>(0x80u | (cp & 0x3Fu)));
    }
  }

  bool ParseString(std::string* out, std::string* error) {
    if (!Consume('"')) {
      return Fail(error, "expected string");
    }
    out->clear();
    while (pos_ < input_.size()) {
      const unsigned char ch = static_cast<unsigned char>(input_[pos_++]);
      if (ch == '"') {
        return true;
      }
      if (ch < 0x20u) {
        return Fail(error, "unescaped control character in string");
      }
      if (ch != '\\') {
        out->push_back(static_cast<char>(ch));
        continue;
      }
      if (pos_ >= input_.size()) {
        return Fail(error, "unterminated escape sequence");
      }
      const char esc = input_[pos_++];
      switch (esc) {
        case '"':
        case '\\':
        case '/':
          out->push_back(esc);
          break;
        case 'b':
          out->push_back('\b');
          break;
        case 'f':
          out->push_back('\f');
          break;
        case 'n':
          out->push_back('\n');
          break;
        case 'r':
          out->push_back('\r');
          break;
        case 't':
          out->push_back('\t');
          break;
        case 'u': {
          uint32_t cp = 0;
          if (!ParseHex4(&cp, error)) {
            return false;
          }
          if (cp >= 0xD800u && cp <= 0xDBFFu) {
            if (!Consume('\\') || !Consume('u')) {
              return Fail(error, "missing low surrogate");
            }
            uint32_t low = 0;
            if (!ParseHex4(&low, error) || low < 0xDC00u || low > 0xDFFFu) {
              return Fail(error, "invalid low surrogate");
            }
            cp = 0x10000u + (((cp - 0xD800u) << 10u) | (low - 0xDC00u));
          } else if (cp >= 0xDC00u && cp <= 0xDFFFu) {
            return Fail(error, "unexpected low surrogate");
          }
          AppendUtf8(out, cp);
          break;
        }
        default:
          return Fail(error, "invalid escape sequence");
      }
    }
    return Fail(error, "unterminated string");
  }

  bool MatchLiteral(const char* lit) {
    const size_t len = std::strlen(lit);
    if (input_.compare(pos_, len, lit) == 0) {
      pos_ += len;
      return true;
    }
    return false;
  }

  bool ParseNumber(JsonValue* out, std::string* error) {
    const size_t start = pos_;
    out->kind = ValueKind::kNumber;
    out->is_negative = Consume('-');
    if (pos_ >= input_.size()) {
      return Fail(error, "invalid number");
    }
    if (Peek() == '0') {
      ++pos_;
    } else if (Peek() >= '1' && Peek() <= '9') {
      while (pos_ < input_.size() && input_[pos_] >= '0' &&
             input_[pos_] <= '9') {
        ++pos_;
      }
    } else {
      return Fail(error, "invalid number");
    }
    bool is_float = false;
    if (Consume('.')) {
      is_float = true;
      if (pos_ >= input_.size() || input_[pos_] < '0' || input_[pos_] > '9') {
        return Fail(error, "invalid fraction in number");
      }
      while (pos_ < input_.size() && input_[pos_] >= '0' &&
             input_[pos_] <= '9') {
        ++pos_;
      }
    }
    if (Peek() == 'e' || Peek() == 'E') {
      is_float = true;
      ++pos_;
      if (Peek() == '+' || Peek() == '-') {
        ++pos_;
      }
      if (pos_ >= input_.size() || input_[pos_] < '0' || input_[pos_] > '9') {
        return Fail(error, "invalid exponent in number");
      }
      while (pos_ < input_.size() && input_[pos_] >= '0' &&
             input_[pos_] <= '9') {
        ++pos_;
      }
    }
    const std::string token = input_.substr(start, pos_ - start);
    if (!is_float && !out->is_negative) {
      uint64_t val = 0;
      for (char ch : token) {
        const uint64_t digit = static_cast<uint64_t>(ch - '0');
        if (val > (std::numeric_limits<uint64_t>::max() - digit) / 10u) {
          return Fail(error, "integer overflow");
        }
        val = val * 10u + digit;
      }
      out->is_integer = true;
      out->uint_val = val;
      out->double_val = static_cast<double>(val);
      return true;
    }
    char* end = nullptr;
    const double d = std::strtod(token.c_str(), &end);
    if (end != token.c_str() + token.size() || !std::isfinite(d)) {
      return Fail(error, "invalid floating-point number");
    }
    out->is_integer = false;
    out->double_val = d;
    return true;
  }

  bool ParseValue(JsonValue* out, std::string* error) {
    const char ch = Peek();
    if (ch == '"') {
      out->kind = ValueKind::kString;
      return ParseString(&out->str, error);
    }
    if (MatchLiteral("true")) {
      out->kind = ValueKind::kBool;
      out->boolean = true;
      return true;
    }
    if (MatchLiteral("false")) {
      out->kind = ValueKind::kBool;
      out->boolean = false;
      return true;
    }
    if (ch == '-' || (ch >= '0' && ch <= '9')) {
      return ParseNumber(out, error);
    }
    return Fail(error, "unsupported JSON value");
  }

  const std::string& input_;
  size_t pos_ = 0;
};

using Fields = std::unordered_map<std::string, JsonValue>;

bool FailMsg(std::string* error, const std::string& msg) {
  if (error != nullptr) *error = msg;
  return false;
}

bool RequireString(const Fields& fields, const char* key, std::string* out,
                   std::string* error) {
  const auto it = fields.find(key);
  if (it == fields.end() || it->second.kind != ValueKind::kString) {
    return FailMsg(error,
                   std::string("missing or non-string field '") + key + "'");
  }
  *out = it->second.str;
  return true;
}

bool OptionalBool(const Fields& fields, const char* key, bool fallback,
                  bool* out, std::string* error) {
  const auto it = fields.find(key);
  if (it == fields.end()) {
    *out = fallback;
    return true;
  }
  if (it->second.kind != ValueKind::kBool) {
    return FailMsg(error, std::string("non-bool field '") + key + "'");
  }
  *out = it->second.boolean;
  return true;
}

bool RequireBool(const Fields& fields, const char* key, bool* out,
                 std::string* error) {
  const auto it = fields.find(key);
  if (it == fields.end() || it->second.kind != ValueKind::kBool) {
    return FailMsg(error,
                   std::string("missing or non-bool field '") + key + "'");
  }
  *out = it->second.boolean;
  return true;
}

bool RequireUInt(const Fields& fields, const char* key, uint64_t max_val,
                 uint64_t* out, std::string* error) {
  const auto it = fields.find(key);
  if (it == fields.end() || it->second.kind != ValueKind::kNumber ||
      !it->second.is_integer || it->second.is_negative) {
    return FailMsg(error,
                   std::string("missing or non-integer field '") + key + "'");
  }
  if (it->second.uint_val > max_val) {
    return FailMsg(error, std::string("field '") + key + "' out of range");
  }
  *out = it->second.uint_val;
  return true;
}

bool RequireFloat(const Fields& fields, const char* key, float* out,
                  std::string* error) {
  const auto it = fields.find(key);
  if (it == fields.end() || it->second.kind != ValueKind::kNumber) {
    return FailMsg(error,
                   std::string("missing or non-numeric field '") + key + "'");
  }
  const double d = it->second.double_val;
  if (!std::isfinite(d) ||
      d < -static_cast<double>(std::numeric_limits<float>::max()) ||
      d > static_cast<double>(std::numeric_limits<float>::max())) {
    return FailMsg(error,
                   std::string("field '") + key + "' out of float range");
  }
  *out = static_cast<float>(d);
  return true;
}

}  // namespace

std::string BytesToHex(const uint8_t* data, size_t len) {
  std::string out;
  out.reserve(len * 2u);
  for (size_t i = 0; i < len; ++i) {
    out.push_back(kHexDigits[(data[i] >> 4u) & 0x0Fu]);
    out.push_back(kHexDigits[data[i] & 0x0Fu]);
  }
  return out;
}

bool HexToBytes(const std::string& hex, uint8_t* out, size_t max_len,
                uint8_t* out_len) {
  if ((hex.size() % 2u) != 0u) {
    return false;
  }
  const size_t bytes = hex.size() / 2u;
  if (bytes > max_len || bytes > std::numeric_limits<uint8_t>::max()) {
    return false;
  }
  for (size_t i = 0; i < bytes; ++i) {
    const int hi = HexNibble(hex[i * 2u]);
    const int lo = HexNibble(hex[i * 2u + 1u]);
    if (hi < 0 || lo < 0) {
      return false;
    }
    out[i] = static_cast<uint8_t>((hi << 4) | lo);
  }
  *out_len = static_cast<uint8_t>(bytes);
  return true;
}

std::string EncodeHello(const NodeDescriptor& desc) {
  std::string out = "{\"type\":\"hello\",\"name\":";
  AppendEscapedString(&out, desc.name);

  out.append(",\"buses\":[");
  for (size_t i = 0; i < desc.buses.size(); ++i) {
    if (i > 0) out.push_back(',');
    AppendEscapedString(&out, desc.buses[i]);
  }
  out.push_back(']');

  out.append(",\"gpio_inputs\":{");
  for (size_t i = 0; i < desc.gpio_inputs.size(); ++i) {
    if (i > 0) out.push_back(',');
    AppendEscapedString(&out, desc.gpio_inputs[i].first);
    out.append(desc.gpio_inputs[i].second ? ":true" : ":false");
  }
  out.push_back('}');

  out.append(",\"gpio_outputs\":{");
  for (size_t i = 0; i < desc.gpio_outputs.size(); ++i) {
    if (i > 0) out.push_back(',');
    AppendEscapedString(&out, desc.gpio_outputs[i].first);
    out.append(desc.gpio_outputs[i].second ? ":true" : ":false");
  }
  out.push_back('}');

  out.append(",\"adcs\":{");
  for (size_t i = 0; i < desc.adcs.size(); ++i) {
    if (i > 0) out.push_back(',');
    AppendEscapedString(&out, desc.adcs[i].name);
    out.append(":{\"channels\":");
    out.append(std::to_string(desc.adcs[i].channels));
    out.append(",\"full_scale\":");
    out.append(std::to_string(desc.adcs[i].full_scale));
    out.push_back('}');
  }
  out.append("}}\n");
  return out;
}

std::string EncodeCanTx(const std::string& bus, const lhal::CanFrame& frame) {
  std::string out = "{\"type\":\"can_tx\",\"bus\":";
  AppendEscapedString(&out, bus);
  out.append(",\"id\":");
  out.append(std::to_string(frame.id));
  out.append(",\"ext\":");
  out.append(frame.extended_id ? "true" : "false");
  out.append(",\"fd\":");
  out.append(frame.fd ? "true" : "false");
  out.append(",\"brs\":");
  out.append(frame.bitrate_switch ? "true" : "false");
  out.append(",\"data\":\"");
  const size_t safe_len = frame.len <= lhal::CanFrame::kMaxData
                              ? frame.len
                              : lhal::CanFrame::kMaxData;
  out.append(BytesToHex(frame.data, safe_len));
  out.append("\"}\n");
  return out;
}

std::string EncodeGpio(const std::string& pin, bool level) {
  std::string out = "{\"type\":\"gpio\",\"pin\":";
  AppendEscapedString(&out, pin);
  out.append(",\"level\":");
  out.append(level ? "true" : "false");
  out.append("}\n");
  return out;
}

std::string EncodeStepDone(uint32_t time_ms) {
  return "{\"type\":\"step_done\",\"time_ms\":" + std::to_string(time_ms) +
         "}\n";
}

std::string EncodeError(const std::string& message) {
  std::string out = "{\"type\":\"error\",\"message\":";
  AppendEscapedString(&out, message);
  out.append("}\n");
  return out;
}

bool ParseCommand(const std::string& line, Command* out, std::string* error) {
  if (out == nullptr) {
    return FailMsg(error, "null output command");
  }
  if (line.size() > kMaxLineBytes) {
    return FailMsg(error, "command line exceeds max size");
  }
  Fields fields;
  JsonObjectParser parser(line);
  if (!parser.Parse(&fields, error)) {
    return false;
  }

  std::string type;
  if (!RequireString(fields, "type", &type, error)) {
    return false;
  }

  Command cmd;
  if (type == "welcome") {
    cmd.kind = CommandKind::kWelcome;
  } else if (type == "shutdown") {
    cmd.kind = CommandKind::kShutdown;
  } else if (type == "can_rx") {
    cmd.kind = CommandKind::kCanRx;
    uint64_t id = 0;
    std::string hex;
    if (!RequireString(fields, "bus", &cmd.bus, error) ||
        !RequireUInt(fields, "id", 0x1FFFFFFFu, &id, error) ||
        !OptionalBool(fields, "ext", false, &cmd.frame.extended_id, error) ||
        !OptionalBool(fields, "fd", false, &cmd.frame.fd, error) ||
        !OptionalBool(fields, "brs", false, &cmd.frame.bitrate_switch, error) ||
        !RequireString(fields, "data", &hex, error)) {
      return false;
    }
    if (!cmd.frame.extended_id && id > 0x7FFu) {
      return FailMsg(error, "standard CAN ID out of 11-bit range");
    }
    cmd.frame.id = static_cast<uint32_t>(id);
    const size_t max_len = cmd.frame.fd ? lhal::CanFrame::kMaxData : 8u;
    if (!HexToBytes(hex, cmd.frame.data, max_len, &cmd.frame.len)) {
      return FailMsg(error, "invalid CAN hex payload");
    }
  } else if (type == "set_gpio") {
    cmd.kind = CommandKind::kSetGpio;
    if (!RequireString(fields, "pin", &cmd.pin, error) ||
        !RequireBool(fields, "level", &cmd.level, error)) {
      return false;
    }
  } else if (type == "set_adc") {
    cmd.kind = CommandKind::kSetAdc;
    uint64_t channel = 0;
    if (!RequireString(fields, "adc", &cmd.adc, error) ||
        !RequireUInt(fields, "channel", std::numeric_limits<uint32_t>::max(),
                     &channel, error)) {
      return false;
    }
    cmd.channel = static_cast<size_t>(channel);
    const bool has_counts = fields.find("counts") != fields.end();
    const bool has_volts = fields.find("volts") != fields.end();
    if (has_counts == has_volts) {
      return FailMsg(error, "set_adc requires exactly one of counts or volts");
    }
    if (has_volts) {
      cmd.has_volts = true;
      if (!RequireFloat(fields, "volts", &cmd.volts, error)) {
        return false;
      }
      if (fields.find("vref") != fields.end()) {
        if (!RequireFloat(fields, "vref", &cmd.vref, error)) {
          return false;
        }
      } else {
        cmd.vref = 3.3f;
      }
      if (!(cmd.vref > 0.0f)) {
        return FailMsg(error, "vref must be positive");
      }
    } else {
      uint64_t counts = 0;
      if (!RequireUInt(fields, "counts", std::numeric_limits<uint16_t>::max(),
                       &counts, error)) {
        return false;
      }
      cmd.counts = static_cast<uint16_t>(counts);
    }
  } else if (type == "set_adc_alive") {
    cmd.kind = CommandKind::kSetAdcAlive;
    if (!RequireString(fields, "adc", &cmd.adc, error) ||
        !RequireBool(fields, "alive", &cmd.alive, error)) {
      return false;
    }
  } else if (type == "step") {
    cmd.kind = CommandKind::kStep;
    uint64_t dt_ms = 1;
    if (fields.find("dt_ms") != fields.end()) {
      if (!RequireUInt(fields, "dt_ms", std::numeric_limits<uint32_t>::max(),
                       &dt_ms, error)) {
        return false;
      }
    }
    cmd.dt_ms = static_cast<uint32_t>(dt_ms);
  } else {
    return FailMsg(error, "unknown command type '" + type + "'");
  }

  *out = std::move(cmd);
  return true;
}

}  // namespace lhre::sil
