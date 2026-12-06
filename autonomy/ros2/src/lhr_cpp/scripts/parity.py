#!/usr/bin/env python3
"""Run ``parity``; CMake installs this as lhr_cpp's ``parity`` executable."""
import sys

from lhr_cpp.parity import main

if __name__ == '__main__':
    sys.exit(main())
