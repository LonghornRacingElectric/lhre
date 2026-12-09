#!/usr/bin/env python3
"""Run ``vehicle_scene``; CMake installs this as the package's ``vehicle_scene`` executable."""
import sys

from lhr_vehicle.vehicle_scene_node import main

if __name__ == '__main__':
    sys.exit(main())
