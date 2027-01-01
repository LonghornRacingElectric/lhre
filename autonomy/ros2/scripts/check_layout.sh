#!/usr/bin/env bash
# Check the master Foxglove layout against a recorded bag.
#
# A layout references topics and frames by name, and nothing rebuilds it
# when one is renamed: it just comes up with empty panels, which reads
# as "the sim is broken" rather than "the layout is stale". This answers
# which it is before anyone opens the app.
#
#   ./scripts/check_layout.sh data/bags/<run_id> [tab ...]
#
# The master layout serves every stack and the Mid-360 bench, so no one
# bag feeds all of it. Name the tabs your run feeds. With no tab named,
# it checks every tab. Exit 0 only when every checked panel has at least
# one of its topics in the bag. A MISS in a panel that has data is a topic
# this run did not publish or record, or a renamed one.
set -e
cd "$(dirname "$0")/.."

source "$(dirname "$0")/_ros_env.sh"
source install/setup.bash || true

BAG="${1:-}"
LAYOUT="${LAYOUT:-foxglove/lhr_master.json}"

if [ -z "$BAG" ]; then
    echo "usage: $0 <bag directory> [tab ...]" >&2
    echo "  record one with: ros2 launch lhr_demo mvs_demo.launch.py \\" >&2
    echo "                     record:=true lidar:=true" >&2
    exit 2
fi
shift

python3 - "$BAG" "$LAYOUT" "$@" <<'PY'
import glob
import json
import os
import re
import sys

from rclpy.serialization import deserialize_message
from rosbag2_py import ConverterOptions, SequentialReader, StorageOptions
from rosidl_runtime_py.utilities import get_message

bag_arg, layout_path, wanted = sys.argv[1], sys.argv[2], sys.argv[3:]

# Accept the bag directory, or anything inside it, since tab completion
# lands on the .mcap file about as often as on its parent.
if os.path.isdir(bag_arg):
    found = glob.glob(os.path.join(bag_arg, '**', '*.mcap'), recursive=True)
else:
    found = [bag_arg]
if not found:
    print(f'FAIL: no .mcap under {bag_arg}', file=sys.stderr)
    sys.exit(1)
bag_dir = os.path.dirname(found[0])

layout = json.load(open(layout_path))
configs = layout['configById']


def leaves(node):
    if isinstance(node, str):
        yield node
    elif node:
        yield from leaves(node.get('first'))
        yield from leaves(node.get('second'))


root = layout['layout']
if isinstance(root, str) and root.startswith('Tab!'):
    tabs = {tab['title']: list(leaves(tab['layout']))
            for tab in configs[root]['tabs']}
else:
    tabs = {os.path.basename(layout_path): list(leaves(root))}
unknown = [name for name in wanted if name not in tabs]
if unknown:
    print(f'FAIL: no tab named {", ".join(unknown)}. The tabs are: '
          f'{", ".join(tabs)}', file=sys.stderr)
    sys.exit(2)

# The scripts in the layout make topics inside Foxglove. It runs a script only when
# each of its input topics is there.
scripts = {}
for script in layout.get('userNodes', {}).values():
    inputs, output = (re.search(rf'export const {name} = (.*?);', script['sourceCode'], re.S)[1]
                      for name in ('inputs', 'output'))
    scripts[json.loads(output)] = re.findall(r'"(.*?)"', inputs)

reader = SequentialReader()
reader.open(StorageOptions(uri=bag_dir, storage_id='mcap'),
            ConverterOptions('', ''))
types = {t.name: t.type for t in reader.get_all_topics_and_types()}

# Frames have to be read out of the messages: a bag lists topics, and
# the tf tree only exists inside them.
frames = set()
while reader.has_next():
    topic, data, _ = reader.read_next()
    if topic in ('/tf', '/tf_static'):
        msg = deserialize_message(data, get_message(types[topic]))
        for tf in msg.transforms:
            frames.add(tf.header.frame_id)
            frames.add(tf.child_frame_id)


def names(panel):
    """Yield (kind, name) for each topic and frame a panel reads."""
    for topic in panel.get('topics', {}):
        yield 'topic', topic
    for key, config in panel.get('transforms', {}).items():
        # Hidden frames only hide axes, so a missing one blanks nothing.
        # Keys are written 'frame:<name>' in an exported layout.
        if config.get('visible', True):
            yield 'frame', key.split(':', 1)[-1]
    if panel.get('followTf'):
        yield 'frame', panel['followTf']
    paths = [series['value'] for series in panel.get('paths', [])]
    paths += [panel[key] for key in ('topicPath', 'path', 'topicToRender')
              if panel.get(key)]
    paths.append(panel.get('imageMode', {}).get('imageTopic'))
    for path in filter(None, paths):
        yield 'topic', re.split(r'[.{\[]', path, maxsplit=1)[0]


print(f'{os.path.basename(bag_dir)}: {len(types)} topics, '
      f'{len(frames)} frames')
blank = []
missing = 0
for tab, panel_ids in tabs.items():
    if wanted and tab not in wanted:
        continue
    print(f'\n{tab}')
    for panel_id in panel_ids:
        panel = configs[panel_id]
        title = panel.get('foxglovePanelTitle') or panel.get('title') or panel_id
        print(f'  {title}')
        has_data = checked = False
        for kind, name in dict.fromkeys(names(panel)):
            there = types if kind == 'topic' else frames
            needs = scripts.get(name, [name])
            for need in needs:
                print(f'    {"ok  " if need in there else "MISS"}  {kind:<6} {need}'
                      + (f' for {name}' if name in scripts else ''))
            lost = [need for need in needs if need not in there]
            missing += len(lost)
            if kind == 'topic':
                checked = True
                has_data = has_data or not lost
        if checked and not has_data:
            blank.append(f'{tab}: {title}')

if blank:
    # Keep the verdict after the listing when both streams share a log.
    sys.stdout.flush()
    print(f'\nFAIL: {len(blank)} panel(s) have no topic in this bag:',
          file=sys.stderr)
    for item in blank:
        print(f'  {item}', file=sys.stderr)
    sys.exit(1)
print(f'\nPASS: every checked panel has data in this bag '
      f'({missing} name(s) marked MISS)')
PY
