"""Read and write recorded topics with rosbag2, for the port tools (ADR-020)."""

import pathlib

from rclpy.serialization import deserialize_message, serialize_message
import rosbag2_py
from rosidl_runtime_py.utilities import get_message

# A bare file needs its storage named; a bag directory has metadata.yaml.
_STORAGE_BY_SUFFIX = {'.mcap': 'mcap', '.db3': 'sqlite3'}


def _storage(path):
    return rosbag2_py.StorageOptions(
        uri=str(path), storage_id=_STORAGE_BY_SUFFIX.get(pathlib.Path(path).suffix, ''))


def _open(path, topics, optional=()):
    reader = rosbag2_py.SequentialReader()
    reader.open(_storage(path), rosbag2_py.ConverterOptions('', ''))
    types = {t.name: t.type for t in reader.get_all_topics_and_types()}
    missing = sorted(set(topics) - set(types) - set(optional))
    if missing:
        raise ValueError(f'{path} has no {", ".join(missing)}; it has {", ".join(sorted(types))}')
    topics = [topic for topic in topics if topic in types]
    if not topics:
        raise ValueError(f'{path} has none of the requested topics; '
                         f'it has {", ".join(sorted(types))}')
    reader.set_filter(rosbag2_py.StorageFilter(topics=topics))
    return reader, {topic: types[topic] for topic in topics}


def read_topics(path, topics, optional=()):
    """
    Yield (name, message, stamp_ns) for each message on the named topics.

    ``topics`` maps input names to topics. Messages come in record order and
    ``stamp_ns`` is the record time. Raises ValueError if the bag lacks one of
    the topics, so a typo can't make a run that compares nothing. The bag may
    lack the topics of the input names in ``optional``.
    """
    by_topic = {}
    for name, topic in topics.items():
        if topic in by_topic:
            raise ValueError(f'inputs {by_topic[topic]} and {name} both read {topic}')
        by_topic[topic] = name
    reader, types = _open(path, by_topic, [topics[name] for name in optional])
    classes = {topic: get_message(type_name) for topic, type_name in types.items()}
    while reader.has_next():
        topic, data, stamp = reader.read_next()
        yield by_topic[topic], deserialize_message(data, classes[topic]), stamp


def read_raw(path, topics):
    """
    Return the topics' types and their messages still serialized.

    The types map topic to type name; the messages are a list of (topic,
    bytes, stamp_ns) in record order, ready to publish as recorded. Raises
    ValueError if the bag lacks one of the topics.
    """
    reader, types = _open(path, topics)
    messages = []
    while reader.has_next():
        messages.append(reader.read_next())
    return types, messages


def message_type(msg):
    """Return a message's type name, such as ``std_msgs/msg/Float64``."""
    package = type(msg).__module__.split('.')[0]
    return f'{package}/msg/{type(msg).__name__}'


def write_messages(path, messages):
    """
    Write (topic, message, stamp_ns) tuples to a new MCAP bag at ``path``.

    For tests and tools that need a small recorded input. ``path`` must not
    exist yet; rosbag2 creates it as a bag directory.
    """
    writer = rosbag2_py.SequentialWriter()
    writer.open(rosbag2_py.StorageOptions(uri=str(path), storage_id='mcap'),
                rosbag2_py.ConverterOptions('', ''))
    created = set()
    for topic, msg, _ in messages:
        if topic not in created:
            writer.create_topic(rosbag2_py.TopicMetadata(
                id=len(created), name=topic, type=message_type(msg),
                serialization_format='cdr'))
            created.add(topic)
    for topic, msg, stamp in messages:
        writer.write(topic, serialize_message(msg), stamp)
    # rosbag2 finishes the file when the writer goes away.
    del writer
