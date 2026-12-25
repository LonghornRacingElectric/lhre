#pragma once

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <cstring>
#include <vector>

#include "lhal/flash.hpp"

namespace lhal::host {

// In-memory flash fake for host tests and simulations.
//
// Backing storage lives on the heap so a Flash instance stays small on the
// stack. Tracks programmed write units to enforce single-write-before-erase
// rules like STM32G4 ECC flash.
class Flash final : public lhal::Flash {
 public:
  explicit Flash(uint32_t base_address = 0x08000000u,
                 size_t total_size = 512u * 1024u, size_t page_size = 2048u,
                 size_t write_size = 8u)
      : base_address_(base_address),
        total_size_(total_size),
        page_size_(page_size),
        write_size_(write_size),
        valid_(page_size > 0u && write_size > 0u &&
               (total_size % page_size) == 0u &&
               (page_size % write_size) == 0u),
        memory_(valid_ ? total_size : 0u, 0xFFu),
        programmed_(valid_ ? total_size / write_size : 0u, 0u) {}

  uint32_t base_address() const override { return base_address_; }
  size_t total_size() const override { return total_size_; }

  size_t PageSize(uint32_t address) const override {
    if (!valid_ || address < base_address_) {
      return 0u;
    }
    if (static_cast<size_t>(address - base_address_) >= total_size_) {
      return 0u;
    }
    return page_size_;
  }

  size_t write_size() const override { return write_size_; }

  Status Read(uint32_t address, uint8_t* out, size_t len) const override {
    if (!valid_ || !InRange(address, len)) {
      return Status::kError;
    }
    if (len == 0u) {
      return Status::kOk;
    }
    if (out == nullptr) {
      return Status::kError;
    }
    const size_t offset = static_cast<size_t>(address - base_address_);
    std::memcpy(out, memory_.data() + offset, len);
    return Status::kOk;
  }

  Status Erase(uint32_t address, size_t len) override {
    if (!valid_ || !InRange(address, len)) {
      return Status::kError;
    }
    const size_t offset = static_cast<size_t>(address - base_address_);
    if ((offset % page_size_) != 0u || (len % page_size_) != 0u) {
      return Status::kError;
    }
    if (len == 0u) {
      return Status::kOk;
    }
    if (!IsOk(erase_error_)) {
      const Status err = erase_error_;
      erase_error_ = Status::kOk;
      return err;
    }
    std::fill_n(memory_.data() + offset, len, erased_byte());
    const size_t first_word = offset / write_size_;
    const size_t word_count = len / write_size_;
    std::fill_n(programmed_.data() + first_word, word_count, 0u);
    erase_count_ += len / page_size_;
    return Status::kOk;
  }

  Status Write(uint32_t address, const uint8_t* data, size_t len) override {
    if (!valid_ || !InRange(address, len)) {
      return Status::kError;
    }
    const size_t offset = static_cast<size_t>(address - base_address_);
    if ((offset % write_size_) != 0u || (len % write_size_) != 0u) {
      return Status::kError;
    }
    if (len == 0u) {
      return Status::kOk;
    }
    if (data == nullptr) {
      return Status::kError;
    }
    if (!IsOk(write_error_)) {
      const Status err = write_error_;
      write_error_ = Status::kOk;
      return err;
    }
    const size_t first_word = offset / write_size_;
    const size_t word_count = len / write_size_;
    for (size_t i = 0u; i < word_count; ++i) {
      if (programmed_[first_word + i] != 0u) {
        return Status::kError;
      }
    }
    std::memcpy(memory_.data() + offset, data, len);
    std::fill_n(programmed_.data() + first_word, word_count, 1u);
    ++write_count_;
    return Status::kOk;
  }

  // Test helpers -----------------------------------------------------------
  const std::vector<uint8_t>& data() const { return memory_; }
  size_t erase_count() const { return erase_count_; }
  size_t write_count() const { return write_count_; }

  void InjectEraseError(Status s) { erase_error_ = s; }
  void InjectWriteError(Status s) { write_error_ = s; }

  // Pre-populates flash bytes for test setup and marks every touched write
  // unit as programmed. Returns false when out of range or `bytes` is null
  // with `len` greater than 0.
  bool Load(uint32_t address, const uint8_t* bytes, size_t len) {
    if (!valid_ || !InRange(address, len)) {
      return false;
    }
    if (len == 0u) {
      return true;
    }
    if (bytes == nullptr) {
      return false;
    }
    const size_t offset = static_cast<size_t>(address - base_address_);
    std::memcpy(memory_.data() + offset, bytes, len);
    const size_t first_word = offset / write_size_;
    const size_t last_word = (offset + len - 1u) / write_size_;
    std::fill_n(programmed_.data() + first_word, last_word - first_word + 1u,
                1u);
    return true;
  }

 private:
  bool InRange(uint32_t address, size_t len) const {
    if (address < base_address_) {
      return false;
    }
    const size_t offset = static_cast<size_t>(address - base_address_);
    return offset <= total_size_ && len <= total_size_ - offset;
  }

  uint32_t base_address_;
  size_t total_size_;
  size_t page_size_;
  size_t write_size_;
  bool valid_;
  std::vector<uint8_t> memory_;
  std::vector<uint8_t> programmed_;
  size_t erase_count_ = 0u;
  size_t write_count_ = 0u;
  Status erase_error_ = Status::kOk;
  Status write_error_ = Status::kOk;
};

}  // namespace lhal::host
