#!/usr/bin/env python3
"""Run ``ekf_node``; CMake installs this as the package's ``ekf_node`` executable."""
import sys

from lhr_state_estimation.ekf_node import main

if __name__ == '__main__':
    sys.exit(main())
