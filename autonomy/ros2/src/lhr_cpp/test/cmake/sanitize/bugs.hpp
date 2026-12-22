// Planted bugs for the sanitizer tests. Each takes its trigger as an argument
// so the compiler can't see the bug and fold it away.
#pragma once

namespace sanitize_case
{

// Reads values[index] from a 4-element heap array; index 4 overflows it.
int read_element(int index);

// Returns value + 1; INT_MAX overflows a signed int.
int add_one(int value);

// Counts to 2 * per_thread from two threads, sharing one counter without a
// lock when racy is true.
int count_from_two_threads(int per_thread, bool racy);

}  // namespace sanitize_case