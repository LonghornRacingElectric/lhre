#!/usr/bin/env python3
"""Run ``pursuit_node``; CMake installs this as the package's ``pursuit_node`` executable."""
import sys

from lhr_control.pursuit_node import main

if __name__ == '__main__':
    sys.exit(main())
