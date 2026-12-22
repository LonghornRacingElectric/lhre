# The <shell>_threads test lhr_add_shell registers: fails if a shell's own
# code starts a thread, makes a callback group or picks a multi-threaded
# executor. ARGS names the file lhr_add_shell wrote with SHELL, ROOT (the
# package), SOURCES, CORE_SOURCES and INCLUDE_DIRS.
#
# A shell's callbacks all sit in its node's default callback group, which runs
# one at a time in any executor or container, so the shell's code never races
# itself. That is why ThreadSanitizer can skip it, which it has to: rclcpp
# and DDS aren't built with TSan. A second group would run beside the first in
# a multi-threaded container. Threads belong in the core, whose core-labeled
# gtests run under TSan.
#
# Scanned: the shell's sources and the package files they include, except
# what the core's sources include, since a core may start threads. Comments
# and what's inside string literals are skipped. A pattern check, so it
# catches the ordinary ways to do it, not every way.

cmake_minimum_required(VERSION 3.22)

include("${ARGS}")
foreach(var SHELL ROOT SOURCES)
  if("${${var}}" STREQUAL "")
    message(FATAL_ERROR "lhr_shell_threads: ${var} not set in ${ARGS}")
  endif()
endforeach()
# Includes resolve to real paths, so ROOT has to be one too.
get_filename_component(ROOT "${ROOT}" REALPATH)

set(_forbidden
  "MultiThreadedExecutor"
  "create_callback_group"
  "std::j?thread[^_A-Za-z0-9]"
  "std::async[^_A-Za-z0-9]"
  "pthread_create")

# The package files <file> includes, found next to it (quoted includes) or in
# INCLUDE_DIRS. System and ROS headers resolve outside ROOT and are left out.
function(_lhr_package_includes file out)
  file(READ "${file}" text)
  string(REGEX MATCHALL "#[ \t]*include[ \t]*[<\"][^>\"\n]+[>\"]" lines "${text}")
  get_filename_component(here "${file}" DIRECTORY)
  set(found "")
  foreach(line IN LISTS lines)
    string(REGEX REPLACE "^#[ \t]*include[ \t]*([<\"])([^>\"\n]+)[>\"]$" "\\1;\\2" parts "${line}")
    list(GET parts 0 kind)
    list(GET parts 1 name)
    set(dirs ${INCLUDE_DIRS})
    if(kind STREQUAL "\"")
      list(PREPEND dirs "${here}")
    endif()
    foreach(dir IN LISTS dirs)
      get_filename_component(candidate "${dir}/${name}" REALPATH)
      if(EXISTS "${candidate}" AND NOT IS_DIRECTORY "${candidate}")
        cmake_path(IS_PREFIX ROOT "${candidate}" NORMALIZE inside)
        if(inside)
          list(APPEND found "${candidate}")
        endif()
        break()
      endif()
    endforeach()
  endforeach()
  set(${out} "${found}" PARENT_SCOPE)
endfunction()

# Every package file reachable from <starts>, not walking into <stop>.
function(_lhr_reachable starts stop out)
  set(queue "")
  foreach(file IN LISTS starts)
    get_filename_component(file "${file}" REALPATH)
    list(APPEND queue "${file}")
  endforeach()
  set(seen "")
  while(queue)
    list(POP_FRONT queue current)
    if(current IN_LIST seen OR current IN_LIST stop)
      continue()
    endif()
    list(APPEND seen "${current}")
    _lhr_package_includes("${current}" next)
    list(APPEND queue ${next})
  endwhile()
  set(${out} "${seen}" PARENT_SCOPE)
endfunction()

# <text> with its comments blanked and its string and character literals
# emptied, keeping every newline so line numbers still count. One pass from
# the left, so a "/*" or "//" inside a string starts no comment and a quote
# inside a comment starts no string. Raw strings (R"(...)") aren't parsed.
function(_lhr_strip_comments text out)
  set(kept "")
  while(NOT text STREQUAL "")
    set(at -1)
    foreach(token IN ITEMS "//" "/*" "\"" "'")
      string(FIND "${text}" "${token}" pos)
      if(NOT pos EQUAL -1 AND (at EQUAL -1 OR pos LESS at))
        set(at ${pos})
        set(kind "${token}")
      endif()
    endforeach()
    if(at EQUAL -1)
      string(APPEND kept "${text}")
      break()
    endif()
    string(SUBSTRING "${text}" 0 ${at} before)
    string(APPEND kept "${before}")
    if(kind STREQUAL "\"" OR kind STREQUAL "'")
      math(EXPR after_open "${at} + 1")
      string(SUBSTRING "${text}" ${after_open} -1 rest)
      # The literal runs to its closing quote on the same line, past escapes.
      if(rest MATCHES "^([^${kind}\\\\\n]|\\\\.)*${kind}")
        string(LENGTH "${CMAKE_MATCH_0}" length)
        string(APPEND kept "${kind}${kind}")
        string(SUBSTRING "${rest}" ${length} -1 text)
      else()
        # No closing quote (a digit separator, say): the quote is code.
        string(APPEND kept "${kind}")
        set(text "${rest}")
      endif()
      continue()
    endif()
    if(kind STREQUAL "//")
      set(close "\n")
    else()
      set(close "*/")
    endif()
    math(EXPR after_open "${at} + 2")
    string(SUBSTRING "${text}" ${after_open} -1 rest)
    string(FIND "${rest}" "${close}" end)
    if(end EQUAL -1)
      # A last line comment ends the file. A block comment that never closes
      # doesn't compile, so keep what follows it in the scan.
      if(close STREQUAL "*/")
        string(APPEND kept "${rest}")
      endif()
      break()
    endif()
    string(SUBSTRING "${rest}" 0 ${end} comment)
    string(REGEX REPLACE "[^\n]" "" newlines "${comment}")
    string(APPEND kept "${newlines}")
    if(close STREQUAL "\n")
      string(SUBSTRING "${rest}" ${end} -1 text)
    else()
      math(EXPR after_close "${end} + 2")
      string(SUBSTRING "${rest}" ${after_close} -1 text)
    endif()
  endwhile()
  set(${out} "${kept}" PARENT_SCOPE)
endfunction()

_lhr_reachable("${CORE_SOURCES}" "" core_files)
_lhr_reachable("${SOURCES}" "${core_files}" shell_files)

set(problems "")
set(checked "")
foreach(file IN LISTS shell_files)
  file(RELATIVE_PATH shown "${ROOT}" "${file}")
  list(APPEND checked "${shown}")
  file(READ "${file}" text)
  _lhr_strip_comments("${text}" code)
  foreach(pattern IN LISTS _forbidden)
    if(code MATCHES "${pattern}")
      # Saved first: every string(REGEX ...) below resets CMAKE_MATCH_0.
      set(match "${CMAKE_MATCH_0}")
      string(FIND "${code}" "${match}" at)
      string(SUBSTRING "${code}" 0 ${at} before)
      string(REGEX REPLACE "[^\n]" "" newlines "${before}")
      string(LENGTH "${newlines}" line)
      math(EXPR line "${line} + 1")
      string(REGEX REPLACE "[^_A-Za-z0-9]$" "" what "${match}")
      string(APPEND problems "\n  ${shown}:${line}: ${what}")
    endif()
  endforeach()
endforeach()

list(JOIN checked ", " checked)
if(problems)
  message(FATAL_ERROR
    "${SHELL}: a shell runs on its node's one default callback group, with no "
    "threads of its own, but found:${problems}\n"
    "Move the work into the core, where its core gtests run under TSan; see "
    "step 3 of autonomy/docs/plans/cpp-port.md. Checked: ${checked}.")
endif()
message(STATUS "${SHELL}: no threads, callback groups or multi-threaded "
  "executor in ${checked}.")
