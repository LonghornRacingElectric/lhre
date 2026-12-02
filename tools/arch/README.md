# Architecture pages (prototype)

`arch.py` writes an area's `ARCHITECTURE.md` from two inputs:

- `architecture.toml` in the area. A person writes it. It names the boxes, the
  groups, the views and which code each box owns.
- Facts read from the code by an extractor. The arrows come only from these
  facts, so an arrow on the page exists in the code.

```bash
python3 tools/arch/arch.py autonomy/ros2           # write the page
python3 tools/arch/arch.py autonomy/ros2 --check   # write nothing, exit 1 on drift
```

`--check` fails when:

- the committed page differs from what the code gives now.
- a node in the code is in no box, or in more than one box.
- a box owns no code and is not marked `external = true`.
- a topic name is built at runtime and has no `[[unresolved]]` entry.
- a node reads a topic that nothing writes (a broken wire).
- an `[[unresolved]]` entry or a view names something that no longer exists.

Extractors today: `extract_ros.py` reads rclpy nodes with Python `ast` and
reads the `ros_gz_bridge` YAML files. It needs no ROS install, so it runs on
Windows and Linux.

This is a prototype for the design review. It has no tests yet and is not
wired into CI.
