# ADR-036: Foxglove is the autonomy stack's only viewer

- **Status:** Accepted
- **Date:** 2026-12

## Context

The autonomy stack had two viewers. RViz came first: the Gazebo launch
opened it beside the simulator by default from two configs of its own (one
for driving, one adding the stereo images), and a script opened it for the
kinematic demo. Foxglove came later, for recorded runs and for the Mac
container, and it became the viewer the team uses. The master layout,
`autonomy/ros2/foxglove/lhr_master.json` (#455), has one tab per lane, and
each lane is asked to add its panels there instead of keeping a private
layout.

Keeping both had a cost. A new display went into an RViz config and a
Foxglove layout or the two drifted apart, and the stereo RViz config needed
its own test to keep its driving displays in step with the default one. The
gate and fault runners, the docs and the tests all passed `rviz:=false` to
turn off a window that only a desktop session could show. In December 2026
the autonomy lead decided to drop RViz, because nobody on the team used it.

Foxglove fits how the team works:

- Its Academic plan is free with a utexas.edu email and has no limit on
  users.
- It runs natively on a Mac and connects to the Docker container through
  one published port. RViz on a Mac meant the container's noVNC desktop
  with software OpenGL.
- It connects over the network, so the same layout works against the car's
  Orin, which has no display, and against a team machine over the tailnet.
- It opens a recorded MCAP with the same layout as a live run.
- The articulated Orion model (#459) publishes `foxglove_msgs/SceneUpdate`,
  which RViz does not draw.

## Decision

Foxglove is the only supported viewer for the autonomy stack. Nothing in
the repo launches, configures or tests RViz: the Gazebo launch has no RViz
node and no `rviz` argument, and the RViz configs and the RViz demo script
are deleted. Panels go into the master layout.

`run_gazebo_demo.sh` starts `foxglove_bridge` by default (`foxglove:=true`),
so the demo still has a viewer. The launch file itself keeps
`foxglove:=false`, so the gate and fault runners stay off the bridge. The
Gazebo GUI (`gui:=`) is separate and stays.

Viewer topics stay plain ROS messages (`MarkerArray`, `PointCloud2`,
`Image`), so `lhr_vehicle`'s `vehicle_viz` markers and every other
visualization topic are unchanged.

## Alternatives considered

- **Keep RViz as an option.** Every display would still live in two places,
  and the RViz copy would rot unnoticed, because nobody opens it.
- **RViz only.** No native Mac client, no shared layout between live and
  recorded runs, remote viewing needs DDS discovery across the network
  instead of one WebSocket, and no `SceneUpdate` for the articulated car.

## Consequences

- One layout to maintain, and `scripts/check_layout.sh` already checks it
  against a recording.
- A new member installs Foxglove desktop and signs in once, and imports the
  master layout ([how](../../autonomy/ros2/foxglove/README.md#viewing-a-run)).
- Viewing a live run needs the bridge. `run_gazebo_demo.sh` starts it; other
  launches take `foxglove:=true`.
- `ros2 launch` ignores an argument the launch does not declare, so an old
  `rviz:=false` in someone's script does nothing rather than failing.
- The viewer depends on Foxglove's Academic plan. The data stays standard
  ROS 2 messages and MCAP, so moving to another viewer would mean a new
  layout, not new topics.
- The Mac container's noVNC desktop is now only for the Gazebo GUI.
- Dated test writeups under `autonomy/testing/` and dated validation records
  in package READMEs still mention RViz. They record what was run then.
