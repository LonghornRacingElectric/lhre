#pragma once

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <cstring>

#include "lhal/can.hpp"

namespace pdu {

// Classic-CAN frames from one producer to one consumer without locks: the
// FDCAN RX interrupt pushes (FDCAN's hardware RX FIFO is only 3 deep, so it
// must be drained immediately), the control task pops. FD frames are
// dropped — nothing the PDU listens to uses them.
template <size_t N>
class FrameRing {
  static_assert(N > 0 && (N & (N - 1)) == 0, "N must be a power of two");

 public:
  // Producer side. False (and counted) when full or not classic CAN.
  bool Push(const lhal::CanFrame& frame) {
    if (frame.len > 8) {
      dropped_.fetch_add(1, std::memory_order_relaxed);
      return false;
    }
    const uint32_t head = head_.load(std::memory_order_relaxed);
    const uint32_t tail = tail_.load(std::memory_order_acquire);
    if (head - tail >= N) {
      dropped_.fetch_add(1, std::memory_order_relaxed);
      return false;
    }
    Slot& slot = slots_[head % N];
    slot.id = frame.id;
    slot.extended = frame.extended_id;
    slot.len = frame.len;
    std::memcpy(slot.data, frame.data, frame.len);
    head_.store(head + 1, std::memory_order_release);
    return true;
  }

  // Consumer side. False when empty.
  bool Pop(lhal::CanFrame* out) {
    const uint32_t tail = tail_.load(std::memory_order_relaxed);
    const uint32_t head = head_.load(std::memory_order_acquire);
    if (head == tail) {
      return false;
    }
    const Slot& slot = slots_[tail % N];
    *out = lhal::CanFrame{};
    out->id = slot.id;
    out->extended_id = slot.extended;
    out->len = slot.len;
    std::memcpy(out->data, slot.data, slot.len);
    tail_.store(tail + 1, std::memory_order_release);
    return true;
  }

  uint32_t dropped() const { return dropped_.load(std::memory_order_relaxed); }

 private:
  struct Slot {
    uint32_t id;
    bool extended;
    uint8_t len;
    uint8_t data[8];
  };

  Slot slots_[N] = {};
  std::atomic<uint32_t> head_{0};
  std::atomic<uint32_t> tail_{0};
  std::atomic<uint32_t> dropped_{0};
};

// Outgoing frames waiting for room in the controller. FDCAN's TX FIFO holds
// 3 frames, fewer than one 10 Hz burst, so Send() failures are expected and
// retried next tick rather than lost. Single task only.
template <size_t N>
class TxQueue {
 public:
  // False (and counted) when full: the bus is down or saturated.
  bool Enqueue(const lhal::CanFrame& frame) {
    if (count_ == N) {
      ++dropped_;
      return false;
    }
    frames_[(head_ + count_) % N] = frame;
    ++count_;
    return true;
  }

  // Sends in order until the controller pushes back.
  void Flush(lhal::CanBus* bus) {
    while (count_ > 0) {
      if (!lhal::IsOk(bus->Send(frames_[head_]))) {
        return;
      }
      head_ = (head_ + 1) % N;
      --count_;
      ++sent_;
    }
  }

  size_t size() const { return count_; }
  uint32_t sent() const { return sent_; }
  uint32_t dropped() const { return dropped_; }

 private:
  lhal::CanFrame frames_[N];
  size_t head_ = 0;
  size_t count_ = 0;
  uint32_t sent_ = 0;
  uint32_t dropped_ = 0;
};

}  // namespace pdu
