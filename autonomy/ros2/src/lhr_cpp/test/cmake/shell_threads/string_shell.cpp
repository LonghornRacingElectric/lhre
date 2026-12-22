// Must fail at line 12: neither the "/*" in a string nor the quote in a
// character literal hides the thread after them.
#include "core.hpp"

namespace fixture
{

void on_message()
{
  const char * glob = "/lhr/*";
  const char quote = '"';
  std::thread worker([glob, quote] {});
  worker.join();
}

}  // namespace fixture
