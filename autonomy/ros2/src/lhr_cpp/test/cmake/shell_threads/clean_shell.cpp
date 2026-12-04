#include "clean_shell.hpp"

namespace fixture
{

// Calls the core, which may use std::async or std::thread itself.
void CleanShell::on_message() { core_.start(); }

}  // namespace fixture
