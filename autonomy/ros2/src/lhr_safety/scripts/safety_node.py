#!/usr/bin/env python3
"""Run ``safety_node``; CMake installs this as the package's ``safety_node`` executable."""
import sys

from lhr_safety.safety_node import main

if __name__ == '__main__':
    sys.exit(main())
