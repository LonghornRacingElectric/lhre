// What no host call can reach: a handle that an internal error broke. This
// test links vcu_sil.cpp itself and sets the flag vcu_sil_advance() sets when
// the rig throws.

#include <gtest/gtest.h>

#include <cstring>

#include "Sil/vcu_sil.h"
#include "Sil/vcu_sil_handle.hpp"

namespace {

TEST(SilHandle, ABrokenHandleRefusesAllButTheConsole) {
  vcu_sil_config config{};
  config.struct_size = sizeof(config);
  vcu_sil_handle* handle = nullptr;
  ASSERT_EQ(vcu_sil_create(&config, &handle), VCU_SIL_OK);
  vcu_sil_inputs in{};
  in.struct_size = sizeof(in);
  vcu_sil_outputs out{};
  out.struct_size = sizeof(out);
  ASSERT_EQ(vcu_sil_advance(handle, &in, 3, &out), VCU_SIL_OK);
  vcu_sil_snapshot snap{};
  snap.struct_size = sizeof(snap);
  ASSERT_EQ(vcu_sil_read_snapshot(handle, &snap), VCU_SIL_OK);

  handle->broken = true;
  // A byte copy: a struct copy need not copy the padding.
  unsigned char before[sizeof(snap)];
  std::memcpy(before, &snap, sizeof(snap));
  EXPECT_EQ(vcu_sil_advance(handle, &in, 3, &out), VCU_SIL_ERR_INTERNAL);
  EXPECT_EQ(vcu_sil_read_snapshot(handle, &snap), VCU_SIL_ERR_INTERNAL);
  EXPECT_EQ(std::memcmp(&snap, before, sizeof(snap)), 0);
  vcu_sil_frame frame{};
  uint32_t count = 99;
  EXPECT_EQ(vcu_sil_read_frames(handle, &frame, sizeof(frame), 1, &count),
            VCU_SIL_ERR_INTERNAL);
  EXPECT_EQ(count, 99u);
  // Argument errors come first, as in vcu_sil_advance().
  EXPECT_EQ(vcu_sil_read_snapshot(handle, nullptr), VCU_SIL_ERR_NULL);
  // The console stays readable: the host saves it after a failed run.
  char text[64];
  uint32_t length = 99;
  EXPECT_EQ(vcu_sil_read_console(handle, text, sizeof(text), &length),
            VCU_SIL_OK);
  EXPECT_LE(length, sizeof(text));
  vcu_sil_destroy(handle);
}

}  // namespace
