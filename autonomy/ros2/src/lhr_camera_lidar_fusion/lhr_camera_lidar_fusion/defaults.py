"""The fusion parameters' defaults, read from the C++ FusionConfig for launch files and tools."""

import lhr_camera_lidar_fusion_core as core

# Each parameter name and its default, in the order of FusionConfig. The color parameters
# (min_region_area and the *_hsv bounds) come from lhr_perception_common_core.
FUSION_DEFAULTS = dict(core.FUSION_DEFAULTS)
