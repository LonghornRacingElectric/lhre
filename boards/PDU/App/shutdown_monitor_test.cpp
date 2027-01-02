// Shutdown-loop tap classification: where is the loop open?

#include <gtest/gtest.h>

#include "shutdown_monitor.hpp"

namespace {

using pdu::ShutdownMonitor;
using pdu::ShutdownSegment;

TEST(ShutdownMonitor, ClassifiesOpenSegment) {
  ShutdownMonitor m;
  EXPECT_EQ(m.Update(24, 24, 24).segment, ShutdownSegment::kClosed);
  EXPECT_EQ(m.Update(24, 24, 0).segment, ShutdownSegment::kOpenLeg14To15);
  EXPECT_EQ(m.Update(24, 0, 0).segment, ShutdownSegment::kOpenLeg1To14);
  EXPECT_EQ(m.Update(0, 0, 0).segment, ShutdownSegment::kOpenBeforeLeg1);
  // Downstream alive with upstream dead can't happen in a series loop.
  EXPECT_EQ(m.Update(0, 24, 24).segment, ShutdownSegment::kInconsistent);
  EXPECT_EQ(m.Update(24, 0, 24).segment, ShutdownSegment::kInconsistent);
}

TEST(ShutdownMonitor, ReportsLegVoltagesAndFlags) {
  ShutdownMonitor m;
  const ShutdownMonitor::Status& s = m.Update(23.5f, 23.0f, 0.2f);
  EXPECT_FLOAT_EQ(s.leg_v[0], 23.5f);
  EXPECT_FLOAT_EQ(s.leg_v[2], 0.2f);
  EXPECT_TRUE(s.energized[0]);
  EXPECT_TRUE(s.energized[1]);
  EXPECT_FALSE(s.energized[2]);
}

TEST(ShutdownMonitor, HysteresisRidesThroughSag) {
  ShutdownMonitor m;
  m.Update(24, 24, 24);
  // A sag into the 8–12 V band keeps the leg energized...
  EXPECT_EQ(m.Update(24, 24, 10).segment, ShutdownSegment::kClosed);
  // ...below 8 V it opens...
  EXPECT_EQ(m.Update(24, 24, 7).segment, ShutdownSegment::kOpenLeg14To15);
  // ...and it needs 12 V to count as closed again.
  EXPECT_EQ(m.Update(24, 24, 10).segment, ShutdownSegment::kOpenLeg14To15);
  EXPECT_EQ(m.Update(24, 24, 12).segment, ShutdownSegment::kClosed);
}

}  // namespace
