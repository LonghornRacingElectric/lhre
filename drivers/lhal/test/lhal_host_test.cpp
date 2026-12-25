// Tests for the LHAL host backend.

#include <array>
#include <cstdint>
#include <cstring>
#include <limits>
#include <vector>

#include <gtest/gtest.h>

#include "lhal/host/adc.hpp"
#include "lhal/host/can.hpp"
#include "lhal/host/dac.hpp"
#include "lhal/host/flash.hpp"
#include "lhal/host/gpio.hpp"
#include "lhal/host/i2c.hpp"
#include "lhal/host/pwm.hpp"
#include "lhal/host/system.hpp"
#include "lhal/host/uart.hpp"
#include "lhal/host/watchdog.hpp"
#include "lhal/reset.hpp"
#include "lhal/stm32/g4/flash_layout.hpp"

namespace {

TEST(Gpio, WriteReadToggle) {
  lhal::host::Gpio pin;
  EXPECT_FALSE(pin.Read());
  pin.Write(true);
  EXPECT_TRUE(pin.Read());
  pin.Toggle();
  EXPECT_FALSE(pin.Read());
}

TEST(Pwm, StoresAndClampsDuty) {
  lhal::host::Pwm pwm;
  EXPECT_FLOAT_EQ(pwm.duty(), 0.0f);
  pwm.SetDuty(0.25f);
  EXPECT_FLOAT_EQ(pwm.duty(), 0.25f);
  pwm.SetDuty(1.5f);
  EXPECT_FLOAT_EQ(pwm.duty(), 1.0f);
  pwm.SetDuty(-0.5f);
  EXPECT_FLOAT_EQ(pwm.duty(), 0.0f);
}

TEST(Uart, WriteAccumulatesTx) {
  lhal::host::Uart uart;
  const uint8_t msg[] = {'h', 'i'};
  EXPECT_TRUE(lhal::IsOk(uart.Write(msg, sizeof(msg), 100)));
  ASSERT_EQ(uart.tx_data().size(), 2u);
  EXPECT_EQ(uart.TakeTx()[0], 'h');
  EXPECT_TRUE(uart.tx_data().empty());
}

TEST(Uart, ReadConsumesInjectedRx) {
  lhal::host::Uart uart;
  const uint8_t rx[] = {1, 2, 3};
  uart.InjectRx(rx, sizeof(rx));

  uint8_t buf[3] = {};
  EXPECT_TRUE(lhal::IsOk(uart.Read(buf, 3, 100)));
  EXPECT_EQ(std::memcmp(buf, rx, 3), 0);

  // Nothing left: mirrors the HAL by returning kTimeout.
  EXPECT_EQ(uart.Read(buf, 1, 100), lhal::Status::kTimeout);
}

TEST(Uart, AsyncCompletesImmediately) {
  lhal::host::Uart uart;
  const uint8_t msg[] = {'h', 'i'};
  bool done = false;
  uart.WriteAsync(
      msg, sizeof(msg),
      [](void* ctx, lhal::Status s) {
        *static_cast<bool*>(ctx) = lhal::IsOk(s);
      },
      &done);
  EXPECT_TRUE(done);
}

class FakeSensor : public lhal::host::I2cDevice {
 public:
  lhal::Status OnWrite(const uint8_t* data, size_t len) override {
    if (len >= 1) {
      reg_ = data[0];
    }
    return lhal::Status::kOk;
  }
  lhal::Status OnRead(uint8_t* data, size_t len) override {
    for (size_t i = 0; i < len; ++i) {
      data[i] = static_cast<uint8_t>(reg_ + i);
    }
    return lhal::Status::kOk;
  }

 private:
  uint8_t reg_ = 0;
};

TEST(I2c, RegisterReadThroughFakeDevice) {
  lhal::host::I2c bus;
  FakeSensor sensor;
  bus.Attach(0x48, &sensor);

  const uint8_t reg = 0x10;
  uint8_t value[2] = {};
  ASSERT_TRUE(lhal::IsOk(bus.WriteRead(0x48, &reg, 1, value, 2, 100)));
  EXPECT_EQ(value[0], 0x10);
  EXPECT_EQ(value[1], 0x11);
}

TEST(I2c, MissingDeviceNacks) {
  lhal::host::I2c bus;
  const uint8_t reg = 0x10;
  EXPECT_EQ(bus.Write(0x21, &reg, 1, 100), lhal::Status::kError);
}

TEST(Can, FramesReachPeersButNotSender) {
  lhal::host::CanNetwork network;
  lhal::host::Can node_a(&network);
  lhal::host::Can node_b(&network);

  lhal::CanFrame frame;
  frame.id = 0x123;
  frame.len = 2;
  frame.data[0] = 0xAB;
  frame.data[1] = 0xCD;
  EXPECT_TRUE(lhal::IsOk(node_a.Send(frame)));
  EXPECT_EQ(node_a.sent().size(), 1u);

  lhal::CanFrame rx;
  ASSERT_TRUE(node_b.Receive(&rx));
  EXPECT_EQ(rx.id, 0x123u);
  EXPECT_EQ(rx.len, 2u);
  EXPECT_EQ(rx.data[1], 0xCD);
  EXPECT_FALSE(node_b.Receive(&rx));
  EXPECT_FALSE(node_a.Receive(&rx));
}

TEST(Can, RxCallbackConsumesFrames) {
  lhal::host::CanNetwork network;
  lhal::host::Can node_a(&network);
  lhal::host::Can node_b(&network);

  int callback_count = 0;
  node_b.SetRxCallback(
      [](void* ctx, const lhal::CanFrame&) { ++*static_cast<int*>(ctx); },
      &callback_count);

  lhal::CanFrame frame;
  frame.id = 0x123;
  node_a.Send(frame);
  EXPECT_EQ(callback_count, 1);

  lhal::CanFrame rx;
  EXPECT_FALSE(node_b.Receive(&rx));  // consumed by the callback
}

TEST(Clock, TestClockAdvances) {
  lhal::host::TestClock clock;
  EXPECT_EQ(clock.Millis(), 0u);
  clock.Advance(100);
  EXPECT_EQ(clock.Millis(), 100u);
  clock.DelayMs(50);
  EXPECT_EQ(clock.Millis(), 150u);
}

TEST(Clock, ElapsedMsIsWrapSafe) {
  EXPECT_TRUE(lhal::ElapsedMs(150, 100, 50));
  EXPECT_FALSE(lhal::ElapsedMs(149, 100, 50));
  EXPECT_TRUE(lhal::ElapsedMs(5, 0xFFFFFFF0u, 20));
}

TEST(AdcScan, SetReadAndClamp) {
  lhal::host::AdcScan adc(3);
  EXPECT_EQ(adc.channel_count(), 3u);
  EXPECT_EQ(adc.full_scale(), 4095);
  adc.Set(1, 1234);
  EXPECT_EQ(adc.Read(1), 1234);
  adc.Set(2, 9999);  // clamps to full scale
  EXPECT_EQ(adc.Read(2), 4095);
  EXPECT_EQ(adc.Read(7), 0);  // out of range reads 0
  adc.SetVolts(0, 1.65f, 3.3f);
  EXPECT_NEAR(adc.Read(0), 2048, 1);
}

TEST(WaveformDac, RecordsPlaybackAndStop) {
  lhal::host::WaveformDac dac;
  const uint16_t samples[] = {2048, 4095, 2048, 0};
  EXPECT_EQ(dac.Play(samples, 0, 1000), lhal::Status::kError);
  ASSERT_TRUE(lhal::IsOk(dac.Play(samples, 4, 32000)));
  EXPECT_TRUE(dac.playing());
  EXPECT_EQ(dac.samples().size(), 4u);
  EXPECT_EQ(dac.sample_rate_hz(), 32000u);
  dac.Stop(2048);
  EXPECT_FALSE(dac.playing());
  EXPECT_EQ(dac.idle_code(), 2048);
}

TEST(Watchdog, CountsStartAndRefresh) {
  lhal::host::Watchdog wdg;
  EXPECT_EQ(wdg.Start(0), lhal::Status::kError);
  ASSERT_TRUE(lhal::IsOk(wdg.Start(100)));
  EXPECT_TRUE(wdg.started());
  wdg.Refresh();
  wdg.Refresh();
  EXPECT_EQ(wdg.refresh_count(), 2u);
}

TEST(Can, StatsDefaultZeroAndSettable) {
  lhal::host::Can node;
  EXPECT_EQ(node.stats().bus_off_count, 0u);
  lhal::CanStats stats;
  stats.bus_off_count = 3;
  node.set_stats(stats);
  EXPECT_EQ(node.stats().bus_off_count, 3u);
}

TEST(ResetCause, Names) {
  EXPECT_STREQ(lhal::ToString(lhal::ResetCause::kIndependentWatchdog), "iwdg");
  EXPECT_STREQ(lhal::ToString(lhal::ResetCause::kUnknown), "unknown");
}

TEST(Flash, GeometryAndInitialErasedState) {
  lhal::host::Flash flash(0x08000000u, 16384u, 2048u, 8u);
  EXPECT_EQ(flash.base_address(), 0x08000000u);
  EXPECT_EQ(flash.total_size(), 16384u);
  EXPECT_EQ(flash.write_size(), 8u);
  EXPECT_EQ(flash.erased_byte(), 0xFFu);
  EXPECT_EQ(flash.PageSize(0x08000000u), 2048u);
  EXPECT_EQ(flash.PageSize(0x08003FFFu), 2048u);
  EXPECT_EQ(flash.PageSize(0x07FFFFFFu), 0u);
  EXPECT_EQ(flash.PageSize(0x08004000u), 0u);

  std::vector<uint8_t> buf(32u, 0x00u);
  ASSERT_TRUE(lhal::IsOk(flash.Read(0x08000000u, buf.data(), buf.size())));
  for (uint8_t b : buf) {
    EXPECT_EQ(b, 0xFFu);
  }
}

TEST(Flash, WriteReadAndEraseMultiPage) {
  lhal::host::Flash flash(0x08000000u, 8192u, 2048u, 8u);
  std::vector<uint8_t> pattern(2064u);
  for (size_t i = 0u; i < pattern.size(); ++i) {
    pattern[i] = static_cast<uint8_t>(i & 0xFFu);
  }

  // Write a single 8-byte double-word first.
  const std::array<uint8_t, 8> head = {1, 2, 3, 4, 5, 6, 7, 8};
  ASSERT_TRUE(lhal::IsOk(flash.Write(0x08000000u, head.data(), head.size())));
  EXPECT_EQ(flash.write_count(), 1u);

  std::array<uint8_t, 8> head_out = {};
  ASSERT_TRUE(
      lhal::IsOk(flash.Read(0x08000000u, head_out.data(), head_out.size())));
  EXPECT_EQ(head_out, head);

  // Write across page 1 and into page 2, leaving page 0 intact.
  ASSERT_TRUE(
      lhal::IsOk(flash.Write(0x08000800u, pattern.data(), pattern.size())));
  std::vector<uint8_t> readback(pattern.size(), 0u);
  ASSERT_TRUE(
      lhal::IsOk(flash.Read(0x08000800u, readback.data(), readback.size())));
  EXPECT_EQ(readback, pattern);

  // Erase only page 1; page 0 and page 2 must remain untouched.
  ASSERT_TRUE(lhal::IsOk(flash.Erase(0x08000800u, 2048u)));
  EXPECT_EQ(flash.erase_count(), 1u);

  ASSERT_TRUE(
      lhal::IsOk(flash.Read(0x08000000u, head_out.data(), head_out.size())));
  EXPECT_EQ(head_out, head);

  std::vector<uint8_t> erased(2048u, 0u);
  ASSERT_TRUE(
      lhal::IsOk(flash.Read(0x08000800u, erased.data(), erased.size())));
  for (uint8_t b : erased) {
    EXPECT_EQ(b, 0xFFu);
  }

  std::array<uint8_t, 16> tail = {};
  ASSERT_TRUE(lhal::IsOk(flash.Read(0x08001000u, tail.data(), tail.size())));
  EXPECT_EQ(std::memcmp(tail.data(), pattern.data() + 2048u, 16u), 0);
}

TEST(Flash, RejectsUnalignedOutOfBoundsOverflowAndNull) {
  lhal::host::Flash flash(0x08000000u, 8192u, 2048u, 8u);
  const std::array<uint8_t, 8> word = {0x11, 0x22, 0x33, 0x44,
                                       0x55, 0x66, 0x77, 0x88};
  std::array<uint8_t, 8> out = {};

  // Unaligned write and erase.
  EXPECT_EQ(flash.Write(0x08000004u, word.data(), 8u), lhal::Status::kError);
  EXPECT_EQ(flash.Write(0x08000000u, word.data(), 4u), lhal::Status::kError);
  EXPECT_EQ(flash.Erase(0x08000400u, 2048u), lhal::Status::kError);
  EXPECT_EQ(flash.Erase(0x08000000u, 1024u), lhal::Status::kError);
  EXPECT_EQ(flash.erase_count(), 0u);
  EXPECT_EQ(flash.write_count(), 0u);

  // Out of bounds and overflow.
  EXPECT_EQ(flash.Read(0x07FFFFF8u, out.data(), 8u), lhal::Status::kError);
  EXPECT_EQ(flash.Read(0x08001FFCu, out.data(), 8u), lhal::Status::kError);
  EXPECT_EQ(flash.Read(0xFFFFFFFFu, out.data(), 1u), lhal::Status::kError);
  EXPECT_EQ(
      flash.Read(0x08000000u, out.data(), std::numeric_limits<size_t>::max()),
      lhal::Status::kError);
  EXPECT_EQ(flash.Erase(0x08001800u, 4096u), lhal::Status::kError);
  EXPECT_EQ(flash.Erase(0xFFFFFFFFu, 2048u), lhal::Status::kError);
  EXPECT_EQ(flash.Write(0x08002000u, word.data(), 8u), lhal::Status::kError);
  EXPECT_EQ(flash.Write(0xFFFFFFFFu, word.data(), 8u), lhal::Status::kError);

  // Null buffers rejected when len > 0.
  EXPECT_EQ(flash.Read(0x08000000u, nullptr, 8u), lhal::Status::kError);
  EXPECT_EQ(flash.Write(0x08000000u, nullptr, 8u), lhal::Status::kError);

  // Zero-length boundary cases.
  EXPECT_TRUE(lhal::IsOk(flash.Read(0x08000000u, nullptr, 0u)));
  EXPECT_TRUE(lhal::IsOk(flash.Read(0x08002000u, nullptr, 0u)));
  EXPECT_EQ(flash.Read(0x08002001u, nullptr, 0u), lhal::Status::kError);
  EXPECT_TRUE(lhal::IsOk(flash.Erase(0x08000000u, 0u)));
  EXPECT_TRUE(lhal::IsOk(flash.Erase(0x08002000u, 0u)));
  EXPECT_EQ(flash.Erase(0x08000008u, 0u), lhal::Status::kError);
  EXPECT_TRUE(lhal::IsOk(flash.Write(0x08000000u, nullptr, 0u)));
  EXPECT_TRUE(lhal::IsOk(flash.Write(0x08002000u, nullptr, 0u)));
  EXPECT_EQ(flash.Write(0x08000004u, nullptr, 0u), lhal::Status::kError);
}

TEST(Flash, EnforcesSingleWritePerErasedDoubleWord) {
  lhal::host::Flash flash(0x08000000u, 4096u, 2048u, 8u);
  const std::array<uint8_t, 8> all_ff = {0xFF, 0xFF, 0xFF, 0xFF,
                                         0xFF, 0xFF, 0xFF, 0xFF};
  const std::array<uint8_t, 8> data = {1, 2, 3, 4, 5, 6, 7, 8};

  // Even writing all 0xFF marks the double-word programmed.
  ASSERT_TRUE(
      lhal::IsOk(flash.Write(0x08000000u, all_ff.data(), all_ff.size())));
  EXPECT_EQ(flash.Write(0x08000000u, data.data(), data.size()),
            lhal::Status::kError);

  // A multi-word write fails atomically if a later word is programmed.
  const std::array<uint8_t, 16> two_words = {
      0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xAA, 0xAA,
      0xBB, 0xBB, 0xBB, 0xBB, 0xBB, 0xBB, 0xBB, 0xBB,
  };
  ASSERT_TRUE(lhal::IsOk(flash.Write(0x08000010u, data.data(), data.size())));
  EXPECT_EQ(flash.Write(0x08000008u, two_words.data(), two_words.size()),
            lhal::Status::kError);
  std::array<uint8_t, 8> untouched = {};
  ASSERT_TRUE(lhal::IsOk(flash.Read(0x08000008u, untouched.data(), 8u)));
  for (uint8_t b : untouched) {
    EXPECT_EQ(b, 0xFFu);
  }

  // Erasing the page clears the programmed flags and allows writing again.
  ASSERT_TRUE(lhal::IsOk(flash.Erase(0x08000000u, 2048u)));
  ASSERT_TRUE(lhal::IsOk(flash.Write(0x08000000u, data.data(), data.size())));
  std::array<uint8_t, 8> out = {};
  ASSERT_TRUE(lhal::IsOk(flash.Read(0x08000000u, out.data(), out.size())));
  EXPECT_EQ(out, data);
}

TEST(Flash, InjectedErrorsFailOnceWithoutMutatingMemory) {
  lhal::host::Flash flash(0x08000000u, 4096u, 2048u, 8u);
  const std::array<uint8_t, 8> data = {9, 8, 7, 6, 5, 4, 3, 2};

  flash.InjectWriteError(lhal::Status::kTimeout);
  EXPECT_EQ(flash.Write(0x08000000u, data.data(), data.size()),
            lhal::Status::kTimeout);
  EXPECT_EQ(flash.write_count(), 0u);
  std::array<uint8_t, 8> out = {};
  ASSERT_TRUE(lhal::IsOk(flash.Read(0x08000000u, out.data(), out.size())));
  for (uint8_t b : out) {
    EXPECT_EQ(b, 0xFFu);
  }
  ASSERT_TRUE(lhal::IsOk(flash.Write(0x08000000u, data.data(), data.size())));

  flash.InjectEraseError(lhal::Status::kBusy);
  EXPECT_EQ(flash.Erase(0x08000000u, 2048u), lhal::Status::kBusy);
  EXPECT_EQ(flash.erase_count(), 0u);
  ASSERT_TRUE(lhal::IsOk(flash.Read(0x08000000u, out.data(), out.size())));
  EXPECT_EQ(out, data);
  ASSERT_TRUE(lhal::IsOk(flash.Erase(0x08000000u, 2048u)));
  EXPECT_EQ(flash.erase_count(), 1u);
}

TEST(Flash, LoadPrePopulatesAndMarksProgrammed) {
  lhal::host::Flash flash(0x08000000u, 4096u, 2048u, 8u);
  const std::array<uint8_t, 3> seed = {0xDE, 0xAD, 0xBE};
  EXPECT_FALSE(flash.Load(0x08000FFFu, seed.data(), seed.size()));
  EXPECT_FALSE(flash.Load(0x08000000u, nullptr, 1u));
  EXPECT_TRUE(flash.Load(0x08000000u, nullptr, 0u));
  ASSERT_TRUE(flash.Load(0x08000002u, seed.data(), seed.size()));

  std::array<uint8_t, 3> out = {};
  ASSERT_TRUE(lhal::IsOk(flash.Read(0x08000002u, out.data(), out.size())));
  EXPECT_EQ(out, seed);

  // Word 0 is marked programmed by Load, so Write must fail until erased.
  const std::array<uint8_t, 8> data = {1, 2, 3, 4, 5, 6, 7, 8};
  EXPECT_EQ(flash.Write(0x08000000u, data.data(), data.size()),
            lhal::Status::kError);
}

TEST(Flash, InvalidGeometryRejectsOperations) {
  lhal::host::Flash bad(0x08000000u, 5000u, 2048u, 8u);
  uint8_t byte = 0;
  EXPECT_EQ(bad.PageSize(0x08000000u), 0u);
  EXPECT_EQ(bad.Read(0x08000000u, &byte, 1u), lhal::Status::kError);
  EXPECT_EQ(bad.Erase(0x08000000u, 2048u), lhal::Status::kError);
  EXPECT_EQ(bad.Write(0x08000000u, &byte, 1u), lhal::Status::kError);
  EXPECT_FALSE(bad.Load(0x08000000u, &byte, 1u));
}

TEST(Stm32G4FlashLayout, PageSizeMatchesBankMode) {
  using lhal::stm32::g4::kPageSize128Bit;
  using lhal::stm32::g4::kPageSize64Bit;
  using lhal::stm32::g4::PageSizeForMode;

  EXPECT_EQ(PageSizeForMode(false, false), kPageSize64Bit);
  EXPECT_EQ(PageSizeForMode(false, true), kPageSize64Bit);
  EXPECT_EQ(PageSizeForMode(true, false), kPageSize128Bit);
  EXPECT_EQ(PageSizeForMode(true, true), kPageSize64Bit);
}

TEST(Stm32G4FlashLayout, InRangeIsOverflowSafe) {
  using lhal::stm32::g4::InRange;

  constexpr uint32_t kBase = 0x08000000u;
  constexpr size_t kSize = 512u * 1024u;
  EXPECT_TRUE(InRange(kBase, kSize, kBase, kSize));
  EXPECT_TRUE(InRange(kBase, kSize, kBase + kSize, 0u));
  EXPECT_FALSE(InRange(kBase, kSize, kBase - 1u, 1u));
  EXPECT_FALSE(InRange(kBase, kSize, kBase + kSize, 1u));
  EXPECT_FALSE(InRange(kBase, kSize, 0xFFFFFFFFu, 1u));
  EXPECT_FALSE(
      InRange(kBase, kSize, kBase, std::numeric_limits<size_t>::max()));
}

TEST(Stm32G4FlashLayout, NextEraseSpanHandlesSingleAndDualBank) {
  using lhal::stm32::g4::EraseSpan;
  using lhal::stm32::g4::NextEraseSpan;

  // Cat. 3 single-bank (512 KB, 4 KB pages, 128 pages in bank 1).
  const EraseSpan single_full =
      NextEraseSpan(0u, 512u * 1024u, 512u * 1024u, true, false);
  EXPECT_EQ(single_full.bank, 1u);
  EXPECT_EQ(single_full.first_page, 0u);
  EXPECT_EQ(single_full.page_count, 128u);
  EXPECT_EQ(single_full.bytes, 512u * 1024u);

  const EraseSpan single_part =
      NextEraseSpan(8192u, 12288u, 512u * 1024u, true, false);
  EXPECT_EQ(single_part.bank, 1u);
  EXPECT_EQ(single_part.first_page, 2u);
  EXPECT_EQ(single_part.page_count, 3u);
  EXPECT_EQ(single_part.bytes, 12288u);

  // Cat. 2 single-bank (128 KB, 2 KB pages, bank 1).
  const EraseSpan cat2 =
      NextEraseSpan(4096u, 6144u, 128u * 1024u, false, false);
  EXPECT_EQ(cat2.bank, 1u);
  EXPECT_EQ(cat2.first_page, 2u);
  EXPECT_EQ(cat2.page_count, 3u);
  EXPECT_EQ(cat2.bytes, 6144u);

  // Cat. 3 dual-bank (512 KB, 256 KB per bank, 2 KB pages).
  const EraseSpan b1_only =
      NextEraseSpan(2048u, 4096u, 512u * 1024u, true, true);
  EXPECT_EQ(b1_only.bank, 1u);
  EXPECT_EQ(b1_only.first_page, 1u);
  EXPECT_EQ(b1_only.page_count, 2u);
  EXPECT_EQ(b1_only.bytes, 4096u);

  const EraseSpan b2_only =
      NextEraseSpan(256u * 1024u + 2048u, 4096u, 512u * 1024u, true, true);
  EXPECT_EQ(b2_only.bank, 2u);
  EXPECT_EQ(b2_only.first_page, 1u);
  EXPECT_EQ(b2_only.page_count, 2u);
  EXPECT_EQ(b2_only.bytes, 4096u);

  // Span crossing the 256 KB bank boundary splits into two spans.
  const size_t cross_offset = 256u * 1024u - 4096u;
  const size_t cross_len = 10240u;
  const EraseSpan first =
      NextEraseSpan(cross_offset, cross_len, 512u * 1024u, true, true);
  EXPECT_EQ(first.bank, 1u);
  EXPECT_EQ(first.first_page, 126u);
  EXPECT_EQ(first.page_count, 2u);
  EXPECT_EQ(first.bytes, 4096u);

  const EraseSpan second =
      NextEraseSpan(cross_offset + first.bytes, cross_len - first.bytes,
                    512u * 1024u, true, true);
  EXPECT_EQ(second.bank, 2u);
  EXPECT_EQ(second.first_page, 0u);
  EXPECT_EQ(second.page_count, 3u);
  EXPECT_EQ(second.bytes, 6144u);
}

}  // namespace
