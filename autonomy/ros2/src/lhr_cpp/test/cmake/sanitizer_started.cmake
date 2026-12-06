# Whether a sanitized run got past the sanitizer runtime's own start, judged
# from its result and output (run_sanitizer_case.cmake retries the runs that
# didn't). execute_process gives a number for an exit code and a name for a
# signal. test_sanitizer_started.cmake pins every case.
function(lhr_sanitizer_started rc out result)
  if(out MATCHES "unexpected memory mapping")
    # The runtime refused this address layout before main().
    set(started FALSE)
  elseif(rc MATCHES "^[0-9]+$")
    # It exited: cleanly, or after a report.
    set(started TRUE)
  elseif(out MATCHES "(ERROR|WARNING): [A-Za-z]+Sanitizer: |runtime error: ")
    # Killed by a signal, but only after a real report.
    set(started TRUE)
  else()
    # Killed by a signal with no report: a silent segfault, or a runtime that
    # crashed while starting and printed only "<Name>Sanitizer:DEADLYSIGNAL".
    set(started FALSE)
  endif()
  set(${result} ${started} PARENT_SCOPE)
endfunction()
