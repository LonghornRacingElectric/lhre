#!/usr/bin/env python3
"""Run ``range_count``; CMake installs this as the package's ``range_count`` executable."""
import sys

from lhr_cpp_example.range_count_node import main

if __name__ == '__main__':
    sys.exit(main())
