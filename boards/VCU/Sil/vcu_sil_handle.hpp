#pragma once

// The handle behind vcu_sil.h's opaque vcu_sil_handle. Private to
// vcu_sil.cpp and :vcu_sil_handle_test, which breaks one by hand: no call
// through the ABI reaches an internal error.

#include <string>

#include "Sil/rig.hpp"  // also ControlSnapshot and EventMode

struct vcu_sil_handle {
  explicit vcu_sil_handle(lhre::can::EventMode mode) : rig(mode) {}

  vcu::sil::Rig rig;
  vcu::ControlSnapshot snapshot;  // from the last advance
  std::string console;  // taken from the rig, not yet read by the caller
  bool broken = false;  // an internal error left the rig half-advanced
};
