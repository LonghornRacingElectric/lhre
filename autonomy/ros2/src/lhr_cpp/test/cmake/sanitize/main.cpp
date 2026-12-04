// run_bug <heap_overflow|signed_overflow|data_race|none>
#include <climits>
#include <string>

#include "bugs.hpp"

int main(int argc, char ** argv)
{
  const std::string bug = argc > 1 ? argv[1] : "none";
  int sink = 0;
  sink += sanitize_case::read_element(bug == "heap_overflow" ? 4 : 0);
  sink += sanitize_case::add_one(bug == "signed_overflow" ? INT_MAX : 1);
  sink += sanitize_case::count_from_two_threads(100000, bug == "data_race");
  return sink == 0 ? 1 : 0;
}