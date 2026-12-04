#!/usr/bin/env python3
"""Run ``skidpad_planner``; CMake installs this as the package's ``skidpad_planner`` executable."""
import sys

from lhr_track_builder.skidpad_planner import main

if __name__ == '__main__':
    sys.exit(main())
