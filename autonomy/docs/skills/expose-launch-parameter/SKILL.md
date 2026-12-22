---
name: expose-launch-parameter
description: Expose a ROS 2 node parameter through the Gazebo launch file when you add or rename a parameter that the Gazebo stack uses. Use when you add, rename or change the default of a node parameter in autonomy/ros2, or when a launch argument does not reach its node.
---

# Expose a node parameter in the Gazebo launch

A declared launch argument alone does not prove that a parameter reaches
its node. Do these steps in the same change as the parameter.

## Steps

1. In `ros2/src/lhr_gazebo/launch/gazebo_demo.launch.py`, declare the
   launch argument.
2. Forward its `LaunchConfiguration` to the node that owns the parameter,
   in every perception branch that applies (`sim` and `lidar`).
3. Give the launch argument the same default as the node.
4. Use an explicit `ParameterValue` type for strings, floats, integers and
   booleans, so a value from the command line keeps the declared ROS type.
5. Keep a default that differs on purpose for one mode. If you do not
   expose a parameter, document it and say why.
6. Update the adjacent README with the usage.
7. Verify the default and a non-default override in every branch that
   applies. Check both the launch evaluation and the node startup.

If ROS is not installed, say which of these checks you did not run.
