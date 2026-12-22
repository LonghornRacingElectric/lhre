#!/usr/bin/env python3
"""Run ``vehicle_viz``; CMake installs this as the package's ``vehicle_viz`` executable."""
import sys

from lhr_vehicle.vehicle_viz_node import main

if __name__ == '__main__':
    sys.exit(main())
