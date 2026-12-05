#!/usr/bin/env python3
"""Run ``timing``; CMake installs this as lhr_cpp's ``timing`` executable."""
import sys

from lhr_cpp.timing import main

if __name__ == '__main__':
    sys.exit(main())
