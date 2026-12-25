#include "tools/sil/node.hpp"

#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <string>

#include "tools/sil/protocol.hpp"

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <winsock2.h>
#include <ws2tcpip.h>
using SocketHandle = SOCKET;
constexpr SocketHandle kInvalidSocket = INVALID_SOCKET;
#else
#include <arpa/inet.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <signal.h>
#include <sys/socket.h>
#include <unistd.h>
using SocketHandle = int;
constexpr SocketHandle kInvalidSocket = -1;
#endif

namespace lhre::sil {
namespace {

struct SocketRuntime {
  SocketRuntime() {
#ifdef _WIN32
    WSADATA wsa{};
    ok = (WSAStartup(MAKEWORD(2, 2), &wsa) == 0);
#else
    signal(SIGPIPE, SIG_IGN);
    ok = true;
#endif
  }
  ~SocketRuntime() {
#ifdef _WIN32
    if (ok) WSACleanup();
#endif
  }
  bool ok = false;
};

void CloseSocket(SocketHandle sock) {
  if (sock == kInvalidSocket) return;
#ifdef _WIN32
  closesocket(sock);
#else
  close(sock);
#endif
}

bool ParseHostPort(const std::string& addr, std::string* host, uint16_t* port) {
  const size_t colon = addr.rfind(':');
  if (colon == std::string::npos || colon == 0 || colon + 1 >= addr.size()) {
    return false;
  }
  *host = addr.substr(0, colon);
  const std::string port_str = addr.substr(colon + 1);
  char* end = nullptr;
  const unsigned long p = std::strtoul(port_str.c_str(), &end, 10);
  if (end != port_str.c_str() + port_str.size() || p == 0 || p > 65535u) {
    return false;
  }
  *port = static_cast<uint16_t>(p);
  return true;
}

SocketHandle ConnectTcp(const std::string& host, uint16_t port) {
  sockaddr_in sa{};
  sa.sin_family = AF_INET;
  sa.sin_port = htons(port);
  if (inet_pton(AF_INET, host.c_str(), &sa.sin_addr) != 1) {
    return kInvalidSocket;
  }
  const SocketHandle sock = socket(AF_INET, SOCK_STREAM, 0);
  if (sock == kInvalidSocket) {
    return kInvalidSocket;
  }
  // Disable Nagle so 1 ms lockstep ticks do not wait for delayed ACKs.
  int nodelay = 1;
#ifdef _WIN32
  setsockopt(sock, IPPROTO_TCP, TCP_NODELAY,
             reinterpret_cast<const char*>(&nodelay), sizeof(nodelay));
#else
  setsockopt(sock, IPPROTO_TCP, TCP_NODELAY, &nodelay, sizeof(nodelay));
#endif
  if (connect(sock, reinterpret_cast<const sockaddr*>(&sa), sizeof(sa)) != 0) {
    CloseSocket(sock);
    return kInvalidSocket;
  }
  return sock;
}

bool SendAll(SocketHandle sock, const std::string& data) {
  size_t sent = 0;
  while (sent < data.size()) {
    const size_t remaining = data.size() - sent;
#ifdef _WIN32
    const int n =
        send(sock, data.data() + sent, static_cast<int>(remaining), 0);
#else
    const ssize_t n = send(sock, data.data() + sent, remaining, 0);
#endif
    if (n <= 0) {
      return false;
    }
    sent += static_cast<size_t>(n);
  }
  return true;
}

class LineReader {
 public:
  explicit LineReader(SocketHandle sock) : sock_(sock) {}

  // Returns false on EOF or error; sets *eof = true on clean EOF.
  bool ReadLine(std::string* out, bool* eof, std::string* error) {
    *eof = false;
    out->clear();
    for (;;) {
      const size_t nl = buf_.find('\n');
      if (nl != std::string::npos) {
        if (nl > kMaxLineBytes) {
          *error = "incoming line exceeds max size";
          return false;
        }
        *out = buf_.substr(0, nl);
        buf_.erase(0, nl + 1);
        if (!out->empty() && out->back() == '\r') {
          out->pop_back();
        }
        return true;
      }
      if (buf_.size() > kMaxLineBytes) {
        *error = "incoming line exceeds max size";
        return false;
      }
      char chunk[4096];
#ifdef _WIN32
      const int n = recv(sock_, chunk, static_cast<int>(sizeof(chunk)), 0);
#else
      const ssize_t n = recv(sock_, chunk, sizeof(chunk), 0);
#endif
      if (n == 0) {
        *eof = true;
        return false;
      }
      if (n < 0) {
        *error = "socket recv failed";
        return false;
      }
      buf_.append(chunk, static_cast<size_t>(n));
    }
  }

 private:
  SocketHandle sock_;
  std::string buf_;
};

template <typename Entry>
Entry* FindByName(std::vector<Entry>& entries, const std::string& name) {
  for (Entry& e : entries) {
    if (e.name == name) return &e;
  }
  return nullptr;
}

}  // namespace

HostNode::HostNode(std::string default_name)
    : default_name_(std::move(default_name)) {}

lhal::host::Can* HostNode::AddCan(std::string bus_name) {
  auto dev = std::make_unique<lhal::host::Can>();
  lhal::host::Can* ptr = dev.get();
  cans_.push_back({std::move(bus_name), std::move(dev)});
  return ptr;
}

lhal::host::Gpio* HostNode::AddGpioInput(std::string pin_name, bool initial) {
  auto dev = std::make_unique<lhal::host::Gpio>();
  dev->Write(initial);
  lhal::host::Gpio* ptr = dev.get();
  gpio_inputs_.push_back({std::move(pin_name), std::move(dev)});
  return ptr;
}

lhal::host::Gpio* HostNode::AddGpioOutput(std::string pin_name, bool initial) {
  auto dev = std::make_unique<lhal::host::Gpio>();
  dev->Write(initial);
  lhal::host::Gpio* ptr = dev.get();
  gpio_outputs_.push_back({std::move(pin_name), std::move(dev), initial});
  return ptr;
}

lhal::host::AdcScan* HostNode::AddAdc(std::string adc_name, size_t channels,
                                      uint16_t full_scale, bool auto_scan) {
  auto dev = std::make_unique<lhal::host::AdcScan>(channels, full_scale);
  lhal::host::AdcScan* ptr = dev.get();
  adcs_.push_back({std::move(adc_name), std::move(dev), auto_scan});
  return ptr;
}

int HostNode::Run(int argc, char** argv, const StepFn& step_fn) {
  std::string addr;
  std::string name = default_name_;
  for (int i = 1; i < argc; ++i) {
    const std::string arg = argv[i];
    if (arg.rfind("--sil-addr=", 0) == 0) {
      addr = arg.substr(11);
    } else if (arg.rfind("--sil-name=", 0) == 0) {
      name = arg.substr(11);
    } else {
      std::fprintf(stderr, "sil: unknown argument '%s'\n", arg.c_str());
      return 2;
    }
  }
  std::string host;
  uint16_t port = 0;
  if (!ParseHostPort(addr, &host, &port)) {
    std::fprintf(stderr, "usage: %s --sil-addr=HOST:PORT [--sil-name=NAME]\n",
                 argc > 0 ? argv[0] : "sil_node");
    return 2;
  }

  SocketRuntime runtime;
  if (!runtime.ok) {
    std::fprintf(stderr, "sil: failed to initialize sockets\n");
    return 1;
  }
  const SocketHandle sock = ConnectTcp(host, port);
  if (sock == kInvalidSocket) {
    std::fprintf(stderr, "sil: failed to connect to %s:%u\n", host.c_str(),
                 port);
    return 1;
  }

  // Snapshot the actual post-App-constructor GPIO levels for hello.
  NodeDescriptor desc;
  desc.name = name;
  for (const auto& c : cans_) desc.buses.push_back(c.name);
  for (const auto& p : gpio_inputs_) {
    desc.gpio_inputs.emplace_back(p.name, p.dev->Read());
  }
  for (auto& p : gpio_outputs_) {
    p.last_reported = p.dev->Read();
    desc.gpio_outputs.emplace_back(p.name, p.last_reported);
  }
  for (const auto& a : adcs_) {
    desc.adcs.push_back({a.name, a.dev->channel_count(), a.dev->full_scale()});
  }

  if (!SendAll(sock, EncodeHello(desc))) {
    CloseSocket(sock);
    return 1;
  }

  LineReader reader(sock);
  std::string line;
  std::string err;
  bool eof = false;
  if (!reader.ReadLine(&line, &eof, &err)) {
    if (!eof)
      std::fprintf(stderr, "sil: handshake read failed: %s\n", err.c_str());
    CloseSocket(sock);
    return 1;
  }
  Command welcome;
  if (!ParseCommand(line, &welcome, &err) ||
      welcome.kind != CommandKind::kWelcome) {
    std::fprintf(stderr, "sil: expected welcome: %s\n", err.c_str());
    CloseSocket(sock);
    return 1;
  }

  auto fail = [&](const std::string& msg) {
    std::fprintf(stderr, "sil[%s]: %s\n", name.c_str(), msg.c_str());
    SendAll(sock, EncodeError(msg));
    CloseSocket(sock);
    return 1;
  };

  for (;;) {
    if (!reader.ReadLine(&line, &eof, &err)) {
      if (eof) {
        CloseSocket(sock);
        return 0;
      }
      return fail(err);
    }
    Command cmd;
    if (!ParseCommand(line, &cmd, &err)) {
      return fail("protocol error: " + err);
    }
    switch (cmd.kind) {
      case CommandKind::kWelcome:
        return fail("unexpected duplicate welcome");
      case CommandKind::kShutdown:
        CloseSocket(sock);
        return 0;
      case CommandKind::kCanRx: {
        CanEntry* bus = FindByName(cans_, cmd.bus);
        if (bus == nullptr) {
          return fail("unknown CAN bus '" + cmd.bus + "'");
        }
        bus->dev->Inject(cmd.frame);
        break;
      }
      case CommandKind::kSetGpio: {
        GpioInputEntry* pin = FindByName(gpio_inputs_, cmd.pin);
        if (pin == nullptr) {
          return fail("unknown GPIO input '" + cmd.pin + "'");
        }
        pin->dev->Write(cmd.level);
        break;
      }
      case CommandKind::kSetAdc: {
        AdcEntry* adc = FindByName(adcs_, cmd.adc);
        if (adc == nullptr) {
          return fail("unknown ADC '" + cmd.adc + "'");
        }
        if (cmd.channel >= adc->dev->channel_count()) {
          return fail("ADC channel out of range for '" + cmd.adc + "'");
        }
        if (cmd.has_volts) {
          adc->dev->SetVolts(cmd.channel, cmd.volts, cmd.vref);
        } else {
          adc->dev->Set(cmd.channel, cmd.counts);
        }
        break;
      }
      case CommandKind::kSetAdcAlive: {
        AdcEntry* adc = FindByName(adcs_, cmd.adc);
        if (adc == nullptr) {
          return fail("unknown ADC '" + cmd.adc + "'");
        }
        adc->auto_scan = cmd.alive;
        break;
      }
      case CommandKind::kStep: {
        for (uint32_t i = 0; i < cmd.dt_ms; ++i) {
          for (auto& adc : adcs_) {
            if (adc.auto_scan) {
              adc.dev->CompleteScan();
            }
          }
          if (step_fn) {
            step_fn(clock_.Millis());
          }
          clock_.Advance(1);
        }
        std::string batch;
        for (auto& can : cans_) {
          for (const lhal::CanFrame& frame : can.dev->sent()) {
            batch.append(EncodeCanTx(can.name, frame));
          }
          can.dev->ClearSent();
        }
        for (auto& pin : gpio_outputs_) {
          const bool level = pin.dev->Read();
          if (level != pin.last_reported) {
            pin.last_reported = level;
            batch.append(EncodeGpio(pin.name, level));
          }
        }
        batch.append(EncodeStepDone(clock_.Millis()));
        if (!SendAll(sock, batch)) {
          CloseSocket(sock);
          return 1;
        }
        break;
      }
    }
  }
}

}  // namespace lhre::sil
