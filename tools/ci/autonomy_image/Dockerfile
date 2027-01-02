# The image that every autonomy job in ci.yml runs in, pinned there by
# digest: the pinned ros:jazzy-ros-base with every rosdep dependency of the
# packages under autonomy/ros2/src installed, and ccache.
# .github/workflows/autonomy-image.yml builds it and pushes it to
# ghcr.io/longhornracingelectric/autonomy-ci. README.md next to this file
# says how to rebuild it and move the pin.
#
# Build it from the repo root:
#   docker build -f tools/ci/autonomy_image/Dockerfile .
# Dockerfile.dockerignore cuts the context to the install script and the
# workspace's package.xml files, so no other file changes the image.
FROM ros:jazzy-ros-base@sha256:00b8d47a6e6384a2834e3d01fa87ae767876543baa574f2d64a75c04ea33c698

# rosdep keeps its cache in $ROS_HOME/rosdep, or ~/.ros/rosdep. GitHub sets
# HOME to /github/home in a job container. Without this line, a job's rosdep
# cannot find the cache that this build leaves, and the job's install step
# downloads everything again.
ENV ROS_HOME=/root/.ros

COPY tools/ci/autonomy_image/install_deps.sh /usr/local/bin/lhr-install-deps
COPY autonomy/ros2/src /tmp/src
# The jobs' install step runs the same script on the same package.xml files.
# Each job compiles through ccache (tools/ci/README.md). colcon needs
# pytest-rerunfailures to run a failed pytest test again. It has no rosdep key.
RUN lhr-install-deps /tmp/src \
    && apt-get install -y --no-install-recommends ccache python3-pytest-rerunfailures \
    && lhr-install-deps --check /tmp/src \
    && rm -rf /tmp/src /var/lib/apt/lists/*

# The commit that the image was built from.
ARG REVISION=unknown
LABEL org.opencontainers.image.source=https://github.com/LonghornRacingElectric/lhre \
      org.opencontainers.image.revision=$REVISION \
      org.opencontainers.image.description="The autonomy CI jobs' dependencies (tools/ci/autonomy_image)"
