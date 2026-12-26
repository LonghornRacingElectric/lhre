"""
Read and write ROS 2 bags (rosbag2 folder, MCAP storage, CDR) with only NumPy.

The recorder runs on a Windows PC with no ROS, and the test containers have
no MCAP library and no network, so this file holds the small part of both
formats that a drive needs. ``ros2 bag play`` and rosbag2_py read the result.
zstd chunks need ``zstandard`` or Python 3.14.
"""
import io
from pathlib import Path
import re
import struct
import zlib

import numpy as np

MAGIC = b'\x89MCAP0\r\n'
OP = {'header': 1, 'footer': 2, 'schema': 3, 'channel': 4, 'message': 5, 'chunk': 6, 'message_index': 7,
      'chunk_index': 8, 'statistics': 11, 'summary_offset': 14, 'data_end': 15}
PRIMITIVES = {
    'bool': '?', 'byte': 'B', 'char': 'B', 'uint8': 'B', 'int8': 'b', 'uint16': 'H', 'int16': 'h', 'uint32': 'I',
    'int32': 'i', 'uint64': 'Q', 'int64': 'q', 'float32': 'f', 'float64': 'd'}
NUMPY = {'byte': 'u1', 'char': 'u1', 'uint8': 'u1', 'int8': 'i1', 'bool': '?', 'uint16': '<u2', 'int16': '<i2',
         'uint32': '<u4', 'int32': '<i4', 'uint64': '<u8', 'int64': '<i8', 'float32': '<f4', 'float64': '<f8'}

SEPARATOR = '\n' + '=' * 80 + '\n'
PARTS = {
    'builtin_interfaces/Time': 'int32 sec\nuint32 nanosec',
    'std_msgs/Header': 'builtin_interfaces/Time stamp\nstring frame_id',
    'geometry_msgs/Vector3': 'float64 x\nfloat64 y\nfloat64 z',
    'geometry_msgs/Point': 'float64 x\nfloat64 y\nfloat64 z',
    'geometry_msgs/Quaternion': 'float64 x 0\nfloat64 y 0\nfloat64 z 0\nfloat64 w 1',
    'geometry_msgs/Pose': 'geometry_msgs/Point position\ngeometry_msgs/Quaternion orientation',
    'geometry_msgs/PoseWithCovariance': 'geometry_msgs/Pose pose\nfloat64[36] covariance',
    'geometry_msgs/Twist': 'geometry_msgs/Vector3 linear\ngeometry_msgs/Vector3 angular',
    'geometry_msgs/TwistWithCovariance': 'geometry_msgs/Twist twist\nfloat64[36] covariance',
    'geometry_msgs/Transform': 'geometry_msgs/Vector3 translation\ngeometry_msgs/Quaternion rotation',
    'geometry_msgs/TransformStamped':
        'std_msgs/Header header\nstring child_frame_id\ngeometry_msgs/Transform transform',
    'sensor_msgs/PointField':
        'uint8 INT8=1\nuint8 UINT8=2\nuint8 INT16=3\nuint8 UINT16=4\nuint8 INT32=5\nuint8 UINT32=6\n'
        'uint8 FLOAT32=7\nuint8 FLOAT64=8\nstring name\nuint32 offset\nuint8 datatype\nuint32 count',
    'sensor_msgs/RegionOfInterest':
        'uint32 x_offset\nuint32 y_offset\nuint32 height\nuint32 width\nbool do_rectify',
    'sensor_msgs/Image':
        'std_msgs/Header header\nuint32 height\nuint32 width\nstring encoding\nuint8 is_bigendian\n'
        'uint32 step\nuint8[] data',
    'sensor_msgs/CameraInfo':
        'std_msgs/Header header\nuint32 height\nuint32 width\nstring distortion_model\nfloat64[] d\n'
        'float64[9] k\nfloat64[9] r\nfloat64[12] p\nuint32 binning_x\nuint32 binning_y\n'
        'sensor_msgs/RegionOfInterest roi',
    'sensor_msgs/PointCloud2':
        'std_msgs/Header header\nuint32 height\nuint32 width\nsensor_msgs/PointField[] fields\n'
        'bool is_bigendian\nuint32 point_step\nuint32 row_step\nuint8[] data\nbool is_dense',
    'sensor_msgs/Imu':
        'std_msgs/Header header\ngeometry_msgs/Quaternion orientation\nfloat64[9] orientation_covariance\n'
        'geometry_msgs/Vector3 angular_velocity\nfloat64[9] angular_velocity_covariance\n'
        'geometry_msgs/Vector3 linear_acceleration\nfloat64[9] linear_acceleration_covariance',
    'sensor_msgs/JointState':
        'std_msgs/Header header\nstring[] name\nfloat64[] position\nfloat64[] velocity\nfloat64[] effort',
    'nav_msgs/Odometry':
        'std_msgs/Header header\nstring child_frame_id\ngeometry_msgs/PoseWithCovariance pose\n'
        'geometry_msgs/TwistWithCovariance twist',
    'tf2_msgs/TFMessage': 'geometry_msgs/TransformStamped[] transforms',
}


def short_name(ros_type):
    """Turn ``pkg/msg/Name`` into the ``pkg/Name`` that message definitions use."""
    return ros_type.replace('/msg/', '/')


def definition(ros_type):
    """Return the full text of one of the types in PARTS, with the types that it uses."""
    root = short_name(ros_type)
    order = [root]
    for name in order:
        for _, base, _ in _fields(PARTS[name], name):
            if base in PARTS and base not in order:
                order.append(base)
    return SEPARATOR.join([PARTS[root]] + [f'MSG: {name}\n{PARTS[name]}' for name in order[1:]])


def _fields(text, owner):
    package, out = owner.split('/')[0], []
    for line in text.splitlines():
        line = line.split('#', 1)[0].strip()
        match = re.match(r'([\w/]+)(?:<=\d+)?(\[[^\]]*\])?\s+(\w+)\s*(.*)$', line)
        if not match or match[4].startswith('='):
            continue
        base, array, name, _ = match.groups()
        base = short_name(base)
        if base not in PRIMITIVES and base not in ('string', 'wstring') and '/' not in base:
            base = 'std_msgs/Header' if base == 'Header' else f'{package}/{base}'
        out.append((name, base, None if array is None else array[1:-1]))
    return out


class Codec:
    """Encode dicts to CDR and decode CDR to dicts, from a message definition."""

    def __init__(self, ros_type, text):
        """Parse the definition and the definitions of the types that it uses."""
        self.root, self.types = short_name(ros_type), {}
        blocks = re.split(r'\n=+\n', text)
        self.types[self.root] = _fields(blocks[0], self.root)
        for block in blocks[1:]:
            head, _, body = block.partition('\n')
            name = short_name(head.replace('MSG:', '').strip())
            self.types[name] = _fields(body, name)

    def encode(self, message):
        """Return the CDR bytes of a dict with every field of the type."""
        out = bytearray(b'\x00\x01\x00\x00')
        self._put(out, self.root, message)
        return bytes(out)

    @staticmethod
    def _align(out, size):
        out.extend(b'\x00' * (-(len(out) - 4) % size))

    def _put(self, out, name, message):
        for field, base, array in self.types[name]:
            self._put_field(out, base, array, message[field])

    def _put_field(self, out, base, array, value):
        if array is None:
            self._put_one(out, base, value)
            return
        fixed = int(array) if array.isdigit() else None
        if fixed is None:
            self._align(out, 4)
            out.extend(struct.pack('<I', len(value)))
        elif len(value) != fixed:
            raise ValueError(f'expected {fixed} values of {base}, got {len(value)}')
        if base in NUMPY and not isinstance(value, (bytes, bytearray, memoryview)):
            value = np.asarray(value, NUMPY[base]).tobytes()
        if base in NUMPY:
            if len(value):
                self._align(out, struct.calcsize(PRIMITIVES[base]))
            out.extend(value)
        else:
            for item in value:
                self._put_one(out, base, item)

    def _put_one(self, out, base, value):
        if base in PRIMITIVES:
            code = PRIMITIVES[base]
            self._align(out, struct.calcsize(code))
            out.extend(struct.pack('<' + code, value))
        elif base == 'string':
            raw = value.encode('utf-8') + b'\x00'
            self._align(out, 4)
            out.extend(struct.pack('<I', len(raw)) + raw)
        else:
            self._put(out, base, value)

    def decode(self, raw):
        """Return a dict. Number arrays become NumPy arrays."""
        if raw[1] != 1:
            raise ValueError('only little-endian CDR is supported')
        return self._get(memoryview(raw)[4:], 0, self.root)[0]

    def _get(self, raw, at, name):
        out = {}
        for field, base, array in self.types[name]:
            if array is None:
                out[field], at = self._get_one(raw, at, base)
                continue
            if array.isdigit():
                count = int(array)
            else:
                at += -at % 4
                count = struct.unpack_from('<I', raw, at)[0]
                at += 4
            if base in NUMPY:
                size = struct.calcsize(PRIMITIVES[base])
                if count:
                    at += -at % size
                out[field] = np.frombuffer(raw, NUMPY[base], count, at)
                at += count * size
                continue
            items = []
            for _ in range(count):
                item, at = self._get_one(raw, at, base)
                items.append(item)
            out[field] = items
        return out, at

    def _get_one(self, raw, at, base):
        if base in PRIMITIVES:
            code = PRIMITIVES[base]
            at += -at % struct.calcsize(code)
            return struct.unpack_from('<' + code, raw, at)[0], at + struct.calcsize(code)
        if base == 'string':
            at += -at % 4
            size = struct.unpack_from('<I', raw, at)[0]
            return bytes(raw[at + 4:at + 3 + size]).decode('utf-8'), at + 4 + size
        return self._get(raw, at, base)


def _zstd():
    try:
        import zstandard
        return (zstandard.ZstdCompressor(level=1).compress,
                lambda data, size: zstandard.ZstdDecompressor().decompress(data, size))
    except ImportError:
        try:
            from compression import zstd
        except ImportError as err:
            raise RuntimeError('zstd chunks need the zstandard package') from err
        return (lambda data: zstd.compress(data, 1), lambda data, _: zstd.decompress(data))


def _text(value):
    raw = value.encode('utf-8')
    return struct.pack('<I', len(raw)) + raw


def _map(pairs, pack):
    body = b''.join(pack(k, v) for k, v in pairs.items())
    return struct.pack('<I', len(body)) + body


FOREVER = '{sec: 9223372036, nsec: 854775807}'


def qos_yaml(depth=10, latched=False):
    """Return the offered QoS of a reliable publisher, as rosbag2 stores it."""
    return (f'- history: keep_last\n  depth: {depth}\n  reliability: reliable\n'
            f'  durability: {"transient_local" if latched else "volatile"}\n'
            f'  deadline: {FOREVER}\n  lifespan: {FOREVER}\n  liveliness: automatic\n'
            f'  liveliness_lease_duration: {FOREVER}\n  avoid_ros_namespace_conventions: false')


class BagWriter:
    """Write one rosbag2 folder. Give the messages of all topics in time order."""

    CHUNK_BYTES = 4 << 20

    def __init__(self, folder, compression=''):
        """Create the folder. ``compression`` is '' or 'zstd'."""
        self.folder = Path(folder)
        self.folder.mkdir(parents=True)
        self.path = self.folder / f'{self.folder.name}_0.mcap'
        self.compression = compression
        self._compress = _zstd()[0] if compression == 'zstd' else None
        self._file = self.path.open('wb')
        self._topics, self._chunks = {}, []
        self._first, self._last, self._chunk = None, 0, []
        self._chunk_size = 0
        self._file.write(MAGIC)
        self._record(self._file, 'header', _text('ros2') + _text('lhr drives'))

    @staticmethod
    def _record(out, name, *parts):
        out.write(struct.pack('<BQ', OP[name], sum(len(p) for p in parts)))
        for part in parts:
            out.write(part)

    def topic(self, name, ros_type, depth=10, latched=False):
        """Declare a topic and its QoS."""
        ident = len(self._topics) + 1
        self._topics[name] = {
            'id': ident, 'type': ros_type, 'codec': Codec(ros_type, definition(ros_type)),
            'qos': qos_yaml(depth, latched), 'count': 0, 'written': False}

    def _schema_and_channel(self, out, name):
        topic = self._topics[name]
        text = definition(topic['type']).encode('utf-8')
        self._record(out, 'schema', struct.pack('<H', topic['id']) + _text(topic['type']) + _text('ros2msg')
                     + struct.pack('<I', len(text)) + text)
        self._record(out, 'channel', struct.pack('<HH', topic['id'], topic['id']) + _text(name) + _text('cdr')
                     + _map({'offered_qos_profiles': topic['qos']}, lambda k, v: _text(k) + _text(v)))

    def write(self, name, message, log_ns):
        """Add one message, given as a dict. ``log_ns`` is its receive time."""
        if log_ns < self._last:
            raise ValueError(f'{name} at {log_ns} ns is older than the message before it')
        topic = self._topics[name]
        raw = topic['codec'].encode(message)
        self._first = log_ns if self._first is None else self._first
        self._last = log_ns
        self._chunk.append((name, topic['count'], log_ns, raw))
        topic['count'] += 1
        self._chunk_size += len(raw)
        if self._chunk_size >= self.CHUNK_BYTES:
            self._flush()

    def _flush(self):
        if not self._chunk:
            return
        body, index = io.BytesIO(), {}
        for name, sequence, log_ns, raw in self._chunk:
            topic = self._topics[name]
            if not topic['written']:
                self._schema_and_channel(body, name)
                topic['written'] = True
            index.setdefault(topic['id'], []).append((log_ns, body.tell()))
            self._record(body, 'message', struct.pack('<HIQQ', topic['id'], sequence, log_ns, log_ns), raw)
        plain = body.getvalue()
        data = self._compress(plain) if self._compress else plain
        start, end = self._chunk[0][2], self._chunk[-1][2]
        at = self._file.tell()
        head = (struct.pack('<QQQI', start, end, len(plain), zlib.crc32(plain)) + _text(self.compression)
                + struct.pack('<Q', len(data)))
        self._record(self._file, 'chunk', head, data)
        length, offsets = self._file.tell() - at, {}
        for ident, entries in index.items():
            offsets[ident] = self._file.tell()
            packed = b''.join(struct.pack('<QQ', *entry) for entry in entries)
            self._record(self._file, 'message_index', struct.pack('<HI', ident, len(packed)) + packed)
        self._chunks.append((start, end, at, length, offsets, self._file.tell() - at - length, len(data),
                             len(plain)))
        self._chunk, self._chunk_size = [], 0

    def close(self):
        """Write the index and metadata.yaml."""
        self._flush()
        out = self._file
        self._record(out, 'data_end', struct.pack('<I', 0))
        summary, groups = out.tell(), []
        used = {name: t for name, t in self._topics.items() if t['written']}
        for name in used:
            self._schema_and_channel(out, name)
        for chunk in self._chunks:
            groups.append(('chunk_index', out.tell()))
            start, end, offset, length, offsets, index_length, packed, plain = chunk
            self._record(out, 'chunk_index', struct.pack('<QQQQ', start, end, offset, length)
                         + _map(offsets, lambda k, v: struct.pack('<HQ', k, v))
                         + struct.pack('<Q', index_length) + _text(self.compression)
                         + struct.pack('<QQ', packed, plain))
        statistics_at = out.tell()
        count = sum(t['count'] for t in used.values())
        self._record(out, 'statistics',
                     struct.pack('<QHIIIIQQ', count, len(used), len(used), 0, 0, len(self._chunks),
                                 self._first or 0, self._last)
                     + _map({t['id']: t['count'] for t in used.values()},
                            lambda k, v: struct.pack('<HQ', k, v)))
        offsets_at = out.tell()
        if self._chunks:
            self._record(out, 'summary_offset', struct.pack(
                '<BQQ', OP['chunk_index'], groups[0][1], statistics_at - groups[0][1]))
        self._record(out, 'summary_offset', struct.pack(
            '<BQQ', OP['statistics'], statistics_at, offsets_at - statistics_at))
        self._record(out, 'footer', struct.pack('<QQI', summary, offsets_at, 0))
        out.write(MAGIC)
        out.close()
        (self.folder / 'metadata.yaml').write_text(self._metadata(count), encoding='utf-8', newline='\n')

    def _metadata(self, count):
        first, span = self._first or 0, self._last - (self._first or 0)
        topics = ''.join(
            f'    - topic_metadata:\n        name: {name}\n        type: {t["type"]}\n'
            '        serialization_format: cdr\n        offered_qos_profiles:\n'
            + ''.join(f'          {line}\n' for line in t['qos'].splitlines())
            + f'        type_description_hash: ""\n      message_count: {t["count"]}\n'
            for name, t in self._topics.items() if t['written'])
        return ('rosbag2_bagfile_information:\n  version: 9\n  storage_identifier: mcap\n'
                f'  duration:\n    nanoseconds: {span}\n'
                f'  starting_time:\n    nanoseconds_since_epoch: {first}\n'
                f'  message_count: {count}\n  topics_with_message_count:\n{topics}'
                '  compression_format: ""\n  compression_mode: ""\n'
                f'  relative_file_paths:\n    - {self.path.name}\n'
                f'  files:\n    - path: {self.path.name}\n'
                f'      starting_time:\n        nanoseconds_since_epoch: {first}\n'
                f'      duration:\n        nanoseconds: {span}\n      message_count: {count}\n'
                '  custom_data: ~\n  ros_distro: jazzy\n')


class _Cursor:
    def __init__(self, raw):
        self.raw, self.at = raw, 0

    def unpack(self, code):
        values = struct.unpack_from('<' + code, self.raw, self.at)
        self.at += struct.calcsize('<' + code)
        return values if len(values) > 1 else values[0]

    def block(self, code='I'):
        size = self.unpack(code)
        self.at += size
        return self.raw[self.at - size:self.at]

    def text(self):
        return bytes(self.block()).decode('utf-8')


def _records(raw, at=0):
    while at + 9 <= len(raw):
        op, size = struct.unpack_from('<BQ', raw, at)
        yield op, at, raw[at + 9:at + 9 + size]
        at += 9 + size


class BagReader:
    """Read a rosbag2 folder with MCAP files, or one MCAP file."""

    def __init__(self, path):
        """Open the index of each file."""
        path = Path(path)
        self.files = sorted(path.glob('*.mcap')) if path.is_dir() else [path]
        if not self.files:
            raise FileNotFoundError(f'{path} has no MCAP file')
        self.topics, self._codecs = {}, {}

    def _learn(self, op, body, schemas, channels):
        cursor = _Cursor(body)
        if op == OP['schema']:
            ident, name, _ = cursor.unpack('H'), cursor.text(), cursor.text()
            schemas[ident] = (name, bytes(cursor.block()).decode('utf-8'))
        elif op == OP['channel']:
            ident, schema = cursor.unpack('HH')
            topic = cursor.text()
            channels[ident] = topic
            self.topics[topic] = schemas[schema][0]
            if topic not in self._codecs:
                self._codecs[topic] = Codec(*schemas[schema])

    def messages(self, topics=None):
        """Yield (topic, receive time in ns, message) in the order of the file."""
        for path in self.files:
            with path.open('rb') as stream:
                yield from self._file_messages(stream, topics)

    def _file_messages(self, stream, topics):
        if stream.read(8) != MAGIC:
            raise ValueError('not an MCAP file')
        schemas, channels = {}, {}
        while head := stream.read(9):
            op, size = struct.unpack('<BQ', head)
            if op == OP['data_end']:
                return
            body = memoryview(stream.read(size))
            records = [(op, body)] if op != OP['chunk'] else (
                (o, b) for o, _, b in _records(self._chunk(body)))
            for inner, data in records:
                if inner != OP['message']:
                    self._learn(inner, data, schemas, channels)
                    continue
                ident, _, log_ns, _ = struct.unpack_from('<HIQQ', data)
                topic = channels[ident]
                if topics is None or topic in topics:
                    yield topic, log_ns, self._codecs[topic].decode(data[22:])

    @staticmethod
    def _chunk(body):
        cursor = _Cursor(body)
        _, _, size, _ = cursor.unpack('QQQI')
        compression, data = cursor.text(), cursor.block('Q')
        if compression == '':
            return data
        if compression != 'zstd':
            raise ValueError(f'cannot read {compression} chunks')
        return memoryview(_zstd()[1](bytes(data), size))


def stamp(ns):
    """Return a builtin_interfaces/Time dict."""
    return {'sec': int(ns // 1_000_000_000), 'nanosec': int(ns % 1_000_000_000)}


def stamp_ns(message):
    """Return the header stamp of a message in ns."""
    time = message['header']['stamp']
    return time['sec'] * 1_000_000_000 + time['nanosec']


def header(ns, frame_id):
    """Return a std_msgs/Header dict."""
    return {'stamp': stamp(ns), 'frame_id': frame_id}
