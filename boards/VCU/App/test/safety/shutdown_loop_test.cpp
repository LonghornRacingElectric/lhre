#include <gtest/gtest.h>

#include "config/params.hpp"
#include "safety/shutdown_loop.hpp"

namespace {

using lhre::can::ShutdownLoopState;

const vcu::Params& P() { return vcu::ParamsFor(vcu::kDefaultEventMode); }

// `mid_loop_v` defaults to a healthy loop: as live as the in tap.
ShutdownLoopState Loop(float in_loop_v, float out_loop_v,
                       float mid_loop_v = -1.0f) {
  vcu::ShutdownLoop loop;
  const float r = P().analog.shutdown_divider_ratio;
  const float mid = mid_loop_v < 0 ? in_loop_v : mid_loop_v;
  ShutdownLoopState s = ShutdownLoopState::kUnknown;
  for (uint32_t t = 0; t <= 30; t += 3) {
    s = loop.Update(in_loop_v * r, out_loop_v * r, mid * r, t, P().shutdown);
  }
  return s;
}

TEST(ShutdownLoop, TruthTable) {
  EXPECT_EQ(Loop(24, 24), ShutdownLoopState::kClosed);
  EXPECT_EQ(Loop(24, 0), ShutdownLoopState::kBspdRelayOpen);
  EXPECT_EQ(Loop(0, 0), ShutdownLoopState::kUpstreamOpen);
  EXPECT_EQ(Loop(0, 24), ShutdownLoopState::kImplausible);
  // 19.2 V (2.31 V at the pin) is the "high" threshold.
  EXPECT_EQ(Loop(19.0f, 19.0f), ShutdownLoopState::kUpstreamOpen);
  EXPECT_EQ(Loop(19.5f, 19.5f), ShutdownLoopState::kClosed);
}

TEST(ShutdownLoop, MidTapNamesWhereTheLoopIsOpen) {
  // 24 V -> e-stop -> mid -> inertia -> in -> K2 -> out
  EXPECT_EQ(Loop(24, 24, 24), ShutdownLoopState::kClosed);
  EXPECT_EQ(Loop(24, 0, 24), ShutdownLoopState::kBspdRelayOpen);
  EXPECT_EQ(Loop(0, 0, 24), ShutdownLoopState::kInertiaOpen);
  EXPECT_EQ(Loop(0, 0, 0), ShutdownLoopState::kUpstreamOpen);
  // A downstream tap live with in dead is still IMPLAUSIBLE, whatever mid says.
  EXPECT_EQ(Loop(0, 24, 24), ShutdownLoopState::kImplausible);
  EXPECT_EQ(Loop(0, 24, 0), ShutdownLoopState::kImplausible);
}

TEST(ShutdownLoop, MidTapNeverChangesWhetherTheLoopIsClosed) {
  // A Rev A board has nothing on PB0, so mid can read anything. closed() must
  // follow in and out alone.
  const float r = P().analog.shutdown_divider_ratio;
  for (float mid : {0.0f, 3.0f, 12.0f, 24.0f}) {
    vcu::ShutdownLoop closed, open;
    for (uint32_t t = 0; t <= 30; t += 3) {
      closed.Update(24.0f * r, 24.0f * r, mid * r, t, P().shutdown);
      open.Update(0.0f, 0.0f, mid * r, t, P().shutdown);
    }
    EXPECT_TRUE(closed.closed()) << mid;
    EXPECT_FALSE(open.closed()) << mid;
  }
}

TEST(ShutdownLoop, MidDeadWhileInIsLiveIsImplausibleButNotAState) {
  vcu::ShutdownLoop loop;
  const float r = P().analog.shutdown_divider_ratio;
  ShutdownLoopState s = ShutdownLoopState::kUnknown;
  for (uint32_t t = 0; t <= 30; t += 3) {
    s = loop.Update(24.0f * r, 24.0f * r, 0.0f, t, P().shutdown);
  }
  EXPECT_EQ(s, ShutdownLoopState::kClosed);
  EXPECT_TRUE(loop.mid_implausible());
  EXPECT_FALSE(loop.mid_high());
  for (uint32_t t = 33; t <= 60; t += 3) {
    loop.Update(24.0f * r, 24.0f * r, 24.0f * r, t, P().shutdown);
  }
  EXPECT_FALSE(loop.mid_implausible());
  EXPECT_TRUE(loop.mid_high());
}

TEST(ShutdownLoop, UnknownUntilDebounced) {
  vcu::ShutdownLoop loop;
  const float v = 24.0f * P().analog.shutdown_divider_ratio;
  EXPECT_EQ(loop.Update(v, v, v, 0, P().shutdown), ShutdownLoopState::kUnknown);
  EXPECT_FALSE(loop.closed());
}

TEST(ShutdownLoop, HysteresisHoldsNearThreshold) {
  vcu::ShutdownLoop loop;
  const float r = P().analog.shutdown_divider_ratio;
  uint32_t t = 0;
  for (; t <= 30; t += 3) loop.Update(24 * r, 24 * r, 24 * r, t, P().shutdown);
  // 18 V is between the low (16.6 V) and high (19.2 V) thresholds.
  for (; t <= 90; t += 3) loop.Update(18 * r, 18 * r, 18 * r, t, P().shutdown);
  EXPECT_TRUE(loop.closed());
  for (; t <= 150; t += 3) loop.Update(15 * r, 15 * r, 15 * r, t, P().shutdown);
  EXPECT_FALSE(loop.closed());
}

}  // namespace
