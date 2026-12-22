#include "tools/sil/protocol.hpp"

#include <gtest/gtest.h>

#include <cstdint>
#include <string>

namespace lhre::sil {
namespace {

TEST(SilProtocol, BytesToHexAndBack) {
  const uint8_t empty[] = {0};
  EXPECT_EQ(BytesToHex(empty, 0), "");

  uint8_t out[lhal::CanFrame::kMaxData] = {};
  uint8_t len = 0;
  ASSERT_TRUE(HexToBytes("", out, sizeof(out), &len));
  EXPECT_EQ(len, 0u);

  const uint8_t sample[8] = {0x00, 0x0f, 0x10, 0x7a, 0x80, 0xbe, 0xef, 0xff};
  const std::string hex = BytesToHex(sample, sizeof(sample));
  EXPECT_EQ(hex, "000f107a80beefff");
  ASSERT_TRUE(HexToBytes(hex, out, sizeof(out), &len));
  EXPECT_EQ(len, 8u);
  for (size_t i = 0; i < 8; ++i) {
    EXPECT_EQ(out[i], sample[i]);
  }
  ASSERT_TRUE(HexToBytes("DEADBEEF", out, sizeof(out), &len));
  EXPECT_EQ(len, 4u);
  EXPECT_EQ(out[0], 0xDE);
  EXPECT_EQ(out[3], 0xEF);
}

TEST(SilProtocol, HexToBytesCanFdAndRejectsInvalid) {
  uint8_t src[lhal::CanFrame::kMaxData];
  for (size_t i = 0; i < sizeof(src); ++i) {
    src[i] = static_cast<uint8_t>(i * 3u + 1u);
  }
  const std::string hex64 = BytesToHex(src, sizeof(src));
  uint8_t out[lhal::CanFrame::kMaxData] = {};
  uint8_t len = 0;
  ASSERT_TRUE(HexToBytes(hex64, out, sizeof(out), &len));
  EXPECT_EQ(len, 64u);
  EXPECT_EQ(out[63], src[63]);

  EXPECT_FALSE(HexToBytes("abc", out, sizeof(out), &len));
  EXPECT_FALSE(HexToBytes("zz", out, sizeof(out), &len));
  EXPECT_FALSE(HexToBytes("001122334455667788", out, 8, &len));
  EXPECT_FALSE(HexToBytes(hex64 + "00", out, sizeof(out), &len));
}

TEST(SilProtocol, EncodersEscapeStringsAndFormatFrames) {
  NodeDescriptor desc;
  desc.name = "vcu\"1\n";
  desc.buses = {"Critical", "Data Acq"};
  desc.gpio_inputs = {{"rtd_switch", true}};
  desc.gpio_outputs = {{"bms_error_led", false}};
  desc.adcs = {{"adc1", 6, 4095}};
  const std::string hello = EncodeHello(desc);
  EXPECT_NE(hello.find("\"name\":\"vcu\\\"1\\n\""), std::string::npos);
  EXPECT_NE(hello.find("\"buses\":[\"Critical\",\"Data Acq\"]"),
            std::string::npos);
  EXPECT_NE(hello.find("\"rtd_switch\":true"), std::string::npos);
  EXPECT_NE(hello.find("\"bms_error_led\":false"), std::string::npos);
  EXPECT_NE(hello.find("\"adc1\":{\"channels\":6,\"full_scale\":4095}"),
            std::string::npos);
  EXPECT_EQ(hello.back(), '\n');

  lhal::CanFrame f;
  f.id = 0x123;
  f.len = 3;
  f.data[0] = 0x01;
  f.data[1] = 0xAB;
  f.data[2] = 0xCD;
  EXPECT_EQ(EncodeCanTx("Critical", f),
            "{\"type\":\"can_tx\",\"bus\":\"Critical\",\"id\":291,"
            "\"ext\":false,\"fd\":false,\"brs\":false,\"data\":\"01abcd\"}\n");
  EXPECT_EQ(EncodeGpio("amp_shutdown", true),
            "{\"type\":\"gpio\",\"pin\":\"amp_shutdown\",\"level\":true}\n");
  EXPECT_EQ(EncodeStepDone(42), "{\"type\":\"step_done\",\"time_ms\":42}\n");
  EXPECT_EQ(EncodeError("bad\\msg\t!"),
            "{\"type\":\"error\",\"message\":\"bad\\\\msg\\t!\"}\n");
}

TEST(SilProtocol, ParseAllCommands) {
  Command cmd;
  std::string err;

  ASSERT_TRUE(ParseCommand("{\"type\":\"welcome\"}", &cmd, &err)) << err;
  EXPECT_EQ(cmd.kind, CommandKind::kWelcome);

  ASSERT_TRUE(ParseCommand("{\"type\":\"shutdown\"}", &cmd, &err)) << err;
  EXPECT_EQ(cmd.kind, CommandKind::kShutdown);

  ASSERT_TRUE(
      ParseCommand("{\"type\":\"can_rx\",\"bus\":\"Critical\",\"id\":308,"
                   "\"ext\":false,\"fd\":false,\"brs\":false,"
                   "\"data\":\"010203\"}",
                   &cmd, &err))
      << err;
  EXPECT_EQ(cmd.kind, CommandKind::kCanRx);
  EXPECT_EQ(cmd.bus, "Critical");
  EXPECT_EQ(cmd.frame.id, 308u);
  EXPECT_FALSE(cmd.frame.extended_id);
  EXPECT_EQ(cmd.frame.len, 3u);
  EXPECT_EQ(cmd.frame.data[2], 0x03u);

  ASSERT_TRUE(
      ParseCommand("{\"type\":\"can_rx\",\"bus\":\"Data Acq\","
                   "\"id\":536870911,\"ext\":true,\"fd\":true,\"brs\":true,"
                   "\"data\":\"00112233445566778899\"}",
                   &cmd, &err))
      << err;
  EXPECT_TRUE(cmd.frame.extended_id);
  EXPECT_TRUE(cmd.frame.fd);
  EXPECT_TRUE(cmd.frame.bitrate_switch);
  EXPECT_EQ(cmd.frame.len, 10u);

  ASSERT_TRUE(ParseCommand(
      "{\"type\":\"set_gpio\",\"pin\":\"rtd\",\"level\":false}", &cmd, &err))
      << err;
  EXPECT_EQ(cmd.kind, CommandKind::kSetGpio);
  EXPECT_EQ(cmd.pin, "rtd");
  EXPECT_FALSE(cmd.level);

  ASSERT_TRUE(
      ParseCommand("{\"type\":\"set_adc\",\"adc\":\"adc1\",\"channel\":2,"
                   "\"counts\":1500}",
                   &cmd, &err))
      << err;
  EXPECT_EQ(cmd.kind, CommandKind::kSetAdc);
  EXPECT_FALSE(cmd.has_volts);
  EXPECT_EQ(cmd.channel, 2u);
  EXPECT_EQ(cmd.counts, 1500u);

  ASSERT_TRUE(
      ParseCommand("{\"type\":\"set_adc\",\"adc\":\"adc1\",\"channel\":3,"
                   "\"volts\":1.65,\"vref\":3.3}",
                   &cmd, &err))
      << err;
  EXPECT_TRUE(cmd.has_volts);
  EXPECT_NEAR(cmd.volts, 1.65f, 1e-5f);
  EXPECT_NEAR(cmd.vref, 3.3f, 1e-5f);

  ASSERT_TRUE(ParseCommand(
      "{\"type\":\"set_adc_alive\",\"adc\":\"adc2\",\"alive\":false}", &cmd,
      &err))
      << err;
  EXPECT_EQ(cmd.kind, CommandKind::kSetAdcAlive);
  EXPECT_EQ(cmd.adc, "adc2");
  EXPECT_FALSE(cmd.alive);

  ASSERT_TRUE(ParseCommand("{\"type\":\"step\",\"dt_ms\":5}", &cmd, &err))
      << err;
  EXPECT_EQ(cmd.kind, CommandKind::kStep);
  EXPECT_EQ(cmd.dt_ms, 5u);

  ASSERT_TRUE(ParseCommand("{\"type\":\"step\"}", &cmd, &err)) << err;
  EXPECT_EQ(cmd.dt_ms, 1u);
}

TEST(SilProtocol, ParseRejectsInvalidInputs) {
  Command cmd;
  std::string err;
  const char* bad[] = {
      "",
      "[]",
      "{\"type\":\"welcome\"} extra",
      "{\"type\":\"welcome\",\"type\":\"shutdown\"}",
      "{\"type\":\"unknown\"}",
      "{\"type\":\"can_rx\",\"bus\":\"Critical\",\"id\":2048,\"data\":\"\"}",
      "{\"type\":\"can_rx\",\"bus\":\"Critical\",\"id\":536870912,\"ext\":true,"
      "\"data\":\"\"}",
      "{\"type\":\"can_rx\",\"bus\":\"Critical\",\"id\":-1,\"data\":\"\"}",
      "{\"type\":\"can_rx\",\"bus\":\"Critical\",\"id\":1,\"data\":"
      "\"001122334455667788\"}",
      "{\"type\":\"can_rx\",\"bus\":\"Critical\",\"id\":1,\"data\":\"0g\"}",
      "{\"type\":\"can_rx\",\"bus\":\"Critical\",\"id\":1}",
      "{\"type\":\"set_gpio\",\"pin\":\"a\",\"level\":1}",
      "{\"type\":\"set_adc\",\"adc\":\"a\",\"channel\":0}",
      "{\"type\":\"set_adc\",\"adc\":\"a\",\"channel\":0,\"counts\":1,"
      "\"volts\":1.0}",
      "{\"type\":\"set_adc\",\"adc\":\"a\",\"channel\":0,\"counts\":70000}",
      "{\"type\":\"set_adc\",\"adc\":\"a\",\"channel\":0,\"volts\":1.0,"
      "\"vref\":0.0}",
      "{\"type\":\"set_adc\",\"adc\":\"a\",\"channel\":-1,\"counts\":1}",
      "{\"type\":\"set_adc_alive\",\"adc\":\"a\"}",
      "{\"type\":\"step\",\"dt_ms\":-2}",
      "{\"type\":\"step\",\"dt_ms\":1.5}",
      "{\"type\":\"step\",\"dt_ms\":99999999999999999999999999}",
      "{\"type\":\"hello\\u00",
  };
  for (const char* line : bad) {
    EXPECT_FALSE(ParseCommand(line, &cmd, &err)) << "unexpected pass: " << line;
    EXPECT_FALSE(err.empty()) << "missing error message for: " << line;
    err.clear();
  }
}

}  // namespace
}  // namespace lhre::sil
