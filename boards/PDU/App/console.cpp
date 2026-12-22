#include "console.hpp"

namespace pdu {
namespace {

constexpr char kDfuCommand[] = "update.";
constexpr size_t kDfuCommandLen = sizeof(kDfuCommand) - 1;

}  // namespace

TeeUart::TeeUart(lhal::Uart* first, lhal::Uart* second)
    : streams_{first, second} {}

lhal::Status TeeUart::Write(const uint8_t* data, size_t len,
                            uint32_t timeout_ms) {
  lhal::Status result = lhal::Status::kOk;
  for (lhal::Uart* stream : streams_) {
    if (stream != nullptr && stream->connected()) {
      const lhal::Status s = stream->Write(data, len, timeout_ms);
      if (!lhal::IsOk(s)) {
        result = s;
      }
    }
  }
  return result;
}

lhal::Status TeeUart::Read(uint8_t* data, size_t len, uint32_t /*timeout_ms*/) {
  size_t got = 0;
  while (got < len) {
    bool any = false;
    for (lhal::Uart* stream : streams_) {
      if (got < len && stream != nullptr &&
          lhal::IsOk(stream->Read(data + got, 1, 0))) {
        ++got;
        any = true;
      }
    }
    if (!any) {
      break;
    }
  }
  return got == len ? lhal::Status::kOk : lhal::Status::kTimeout;
}

lhal::Status TeeUart::WriteAsync(const uint8_t*, size_t,
                                 lhal::CompletionCallback, void*) {
  return lhal::Status::kError;
}

lhal::Status TeeUart::ReadAsync(uint8_t*, size_t, lhal::CompletionCallback,
                                void*) {
  return lhal::Status::kError;
}

bool TeeUart::connected() const {
  for (const lhal::Uart* stream : streams_) {
    if (stream != nullptr && stream->connected()) {
      return true;
    }
  }
  return false;
}

lhal::Status DfuCommandWatcher::Write(const uint8_t* data, size_t len,
                                      uint32_t timeout_ms) {
  return stream_ != nullptr ? stream_->Write(data, len, timeout_ms)
                            : lhal::Status::kError;
}

lhal::Status DfuCommandWatcher::Read(uint8_t* data, size_t len,
                                     uint32_t timeout_ms) {
  if (stream_ == nullptr) {
    return lhal::Status::kError;
  }
  const lhal::Status s = stream_->Read(data, len, timeout_ms);
  if (lhal::IsOk(s)) {
    Scan(data, len);
  }
  return s;
}

lhal::Status DfuCommandWatcher::WriteAsync(const uint8_t* data, size_t len,
                                           lhal::CompletionCallback done,
                                           void* context) {
  return stream_ != nullptr ? stream_->WriteAsync(data, len, done, context)
                            : lhal::Status::kError;
}

lhal::Status DfuCommandWatcher::ReadAsync(uint8_t*, size_t,
                                          lhal::CompletionCallback, void*) {
  // Async reads would bypass the scan.
  return lhal::Status::kError;
}

bool DfuCommandWatcher::connected() const {
  return stream_ != nullptr && stream_->connected();
}

void DfuCommandWatcher::Scan(const uint8_t* data, size_t len) {
  for (size_t i = 0; i < len; ++i) {
    const char c = static_cast<char>(data[i]);
    if (c == kDfuCommand[matched_]) {
      ++matched_;
    } else {
      matched_ = (c == kDfuCommand[0]) ? 1 : 0;
    }
    if (matched_ == kDfuCommandLen) {
      triggered_.store(true);
      matched_ = 0;
    }
  }
}

}  // namespace pdu
