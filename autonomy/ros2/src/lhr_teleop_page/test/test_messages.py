"""Only a message with good numbers may become a command."""

from lhr_teleop_page.messages import MAX_TIME_MS, Message, parse
import pytest


def test_a_command_and_a_sign_of_life():
    assert parse('{"t": 1.5, "speed": 1, "steer": -0.2}') == Message(1.5, 1.0, -0.2)
    assert parse('{"t": 0}') == Message(0)
    # The limits belong to teleop_bridge.
    assert parse('{"t": 1, "speed": 99, "steer": 9}').speed == 99


@pytest.mark.parametrize('text', [
    '', 'x', '[]', '1', 'null', '{}', b'\xff\xfe', '[' * 100000,
    '{"t": "1"}', '{"t": null}', '{"t": true}', '{"t": NaN}', '{"t": -1}',
    f'{{"t": {MAX_TIME_MS}}}',
    '{"t": 1, "speed": 1}', '{"t": 1, "steer": 0}',
    '{"t": 1, "speed": NaN, "steer": 0}', '{"t": 1, "speed": 1, "steer": Infinity}',
    '{"t": 1, "speed": null, "steer": null}', '{"t": 1, "speed": true, "steer": 0}',
    '{"t": 1, "speed": "1", "steer": 0}', '{"t": 1, "speed": [1], "steer": 0}',
])
def test_everything_else_is_no_message(text):
    assert parse(text) is None
