#!/usr/bin/env python3
"""Run ``mission_command``; CMake installs this as the package's executable."""
import sys

from lhr_mission_manager.mission_command import main

if __name__ == '__main__':
    sys.exit(main())
