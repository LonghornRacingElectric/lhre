# The Autonomy (colcon) job's image on hil: the same pinned ros:jazzy-ros-base
# as the job's GitHub fallback in ci.yml (hil_test checks the digests match),
# with every rosdep dependency of autonomy/ros2/src already installed, so the
# job's install step finds nothing to do. ccache is for the job's compiles.
#
# Build and push it on hil with `sudo tools/ci/hil/setup.sh image`; the build
# context is only the workspace's package.xml files. When this file changes,
# bump the tag in setup.sh and ci.yml together.
FROM ros:jazzy-ros-base@sha256:00b8d47a6e6384a2834e3d01fa87ae767876543baa574f2d64a75c04ea33c698

COPY autonomy/ros2/src /tmp/src
# The skip keys match the job's rosdep install step (hil_test checks).
RUN apt-get update \
    && rosdep update --rosdistro jazzy \
    && rosdep install --from-paths /tmp/src --ignore-src -y --skip-keys "ros_gz_sim ros_gz_bridge" \
    && apt-get install -y --no-install-recommends ccache \
    && rm -rf /tmp/src /root/.ros/rosdep
