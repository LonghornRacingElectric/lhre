// Must pass: includes the core's header, and only comments mention threads.
#pragma once

#include "core.hpp"

namespace fixture
{

/* A shell never makes a MultiThreadedExecutor or a callback group. */
class CleanShell
{
public:
  void on_message();  // no std::thread here

private:
  Core core_;
};

}  // namespace fixture
