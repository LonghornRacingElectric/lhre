#include "clean_shell.hpp"

namespace fixture
{

// Calls the core, which may use std::async or std::thread itself.
void CleanShell::on_message() { core_.start(); }

// Text in a string isn't code, even when it names a thread or holds a "//".
const char * const kNote = "std::thread and create_callback_group live in the core: http://x";

}  // namespace fixture
