// The fixture core. A core may start threads, so this member must not count
// against a shell that includes the header.
#pragma once

#include <thread>

namespace fixture
{

class Core
{
public:
  void start();

private:
  std::thread worker_;
};

}  // namespace fixture
