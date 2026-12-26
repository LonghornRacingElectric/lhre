"""Check the image messages at the edge of the camera classifier."""

from lhr_camera_color_classifier.parity import ClassifierReplay
import pytest
from sensor_msgs.msg import Image


def test_image_callback_preserves_header_and_drops_bad_frames():
    """Output must retain source timing and malformed input must not publish."""
    replay = ClassifierReplay()
    msg = Image()
    msg.header.frame_id = 'zed2i_left_camera_optical_frame'
    msg.header.stamp.sec = 123
    msg.header.stamp.nanosec = 456
    msg.width, msg.height, msg.step = 20, 20, 60
    msg.encoding = 'bgr8'
    msg.data = bytes([255, 0, 0] * 400)
    output = replay.debug_message(msg)
    assert output.header == msg.header
    assert (output.width, output.height, output.step) == (20, 20, 60)
    assert output.encoding == 'rgb8'
    assert bytes(output.data[990:993]) == bytes([0, 0, 255])
    msg.encoding = 'mono8'
    with pytest.raises(ValueError, match='Unsupported image encoding: mono8'):
        replay.debug_message(msg)
    assert replay.feed('image', msg, 0)['published'] == []
