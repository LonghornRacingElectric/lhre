#!/usr/bin/env python3
"""Run ``mission_manager``; CMake installs this as the package's ``mission_manager`` executable."""
import sys

from lhr_mission_manager.mission_manager_node import main

if __name__ == '__main__':
    sys.exit(main())
