// Runs the PDU's real FreeRTOS tasks under the kernel's simulator port
// against LHAL host fakes, with a car task broadcasting "drive".
//
// pdu_app_test covers behavior with exact timing through Step(); this
// checks the task wiring (StartTasks, priorities, the 2 ms tick cadence,
// CAN RX from another task). The simulator ticks in real time, so every
// assertion is a lower bound. One scheduler run per process.

#include <gtest/gtest.h>

#include "FreeRTOS.h"
#include "lhal/host/can.hpp"
#include "lhal/host/gpio.hpp"
#include "lhal/host/system.hpp"
#include "pdu_app.hpp"
#include "pdu_can.hpp"
#include "pdu_fakes.hpp"
#include "task.h"

namespace {

using namespace pdu;

constexpr uint32_t kRunMs = 600;

struct World {
  lhal::host::SystemClock clock;
  lhal::host::Gpio en[kNumChannels];
  lhal::host::Gpio fault[kNumChannels];
  fakes::Analog analog;
  lhal::host::CanNetwork bus;
  lhal::host::Can pdu_can{&bus};
  lhal::host::Can car{&bus};
  uint32_t bse3_frames = 0;
  uint32_t status_frames = 0;
};

World* g_world = nullptr;

void CarTaskEntry(void* /*unused*/) {
  for (;;) {
    can::VcuState state;
    state.prndl_state = can::VcuState::kDrive;
    g_world->car.Send(state.ToFrame());

    lhal::CanFrame frame;
    while (g_world->car.Receive(&frame)) {
      if (can::PduBse3::Matches(frame.id)) {
        ++g_world->bse3_frames;
      } else if (can::PduStatus::Matches(frame.id)) {
        ++g_world->status_frames;
      }
    }
    vTaskDelay(pdMS_TO_TICKS(10));
  }
}

void StopTaskEntry(void* /*unused*/) {
  vTaskDelay(pdMS_TO_TICKS(kRunMs));
  vTaskEndScheduler();
}

TEST(PduRtos, TasksRunUnderTheScheduler) {
  static World world;
  g_world = &world;
  for (lhal::host::Gpio& f : world.fault) {
    f.Write(true);
  }
  world.analog.SetTap(AnalogId::kBoardsVout, 24.0f);
  world.analog.SetBsePsi(0.0f);

  Peripherals p;
  p.clock = &world.clock;
  for (size_t i = 0; i < kNumChannels; ++i) {
    p.channel_enable[i] = &world.en[i];
    p.channel_fault_n[i] = &world.fault[i];
  }
  p.analog = &world.analog;
  p.critical_can = &world.pdu_can;
  static App app(p);

  app.StartTasks();

  static StaticTask_t car_tcb;
  static StackType_t car_stack[configMINIMAL_STACK_SIZE];
  xTaskCreateStatic(CarTaskEntry, "car", configMINIMAL_STACK_SIZE, nullptr,
                    tskIDLE_PRIORITY + 2, car_stack, &car_tcb);
  // Highest priority so the deadline preempts everything else.
  static StaticTask_t stop_tcb;
  static StackType_t stop_stack[configMINIMAL_STACK_SIZE];
  xTaskCreateStatic(StopTaskEntry, "stop", configMINIMAL_STACK_SIZE, nullptr,
                    configMAX_PRIORITIES - 1, stop_stack, &stop_tcb);

  vTaskStartScheduler();  // returns when StopTaskEntry ends the scheduler

  // 600 ms at 100 Hz would be 60; allow heavy scheduler-start jitter.
  EXPECT_GE(world.bse3_frames, 20u);
  EXPECT_GE(world.status_frames, 4u);
  const Snapshot s = app.snapshot();
  EXPECT_EQ(s.vehicle_mode, VehicleMode::kDrive);
  EXPECT_TRUE(world.en[Index(Channel::kBoards)].Read());
  EXPECT_TRUE(world.en[Index(Channel::kPumps)].Read());
  EXPECT_GT(s.critical_rx_frames, 0u);
}

}  // namespace
