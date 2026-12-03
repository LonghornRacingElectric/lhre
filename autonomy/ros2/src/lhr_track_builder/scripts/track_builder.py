#!/usr/bin/env python3
"""Run ``track_builder``; CMake installs this as the package's ``track_builder`` executable."""
import sys

from lhr_track_builder.track_builder_node import main

if __name__ == '__main__':
    sys.exit(main())
