"""Check the rigid transforms that LiDAR registration and camera fusion share."""

import math
from pathlib import Path
from types import SimpleNamespace as NS

from lhr_cpp import parity
from lhr_perception_common_core import rigid_transform_matrix, rpy_quaternion
import numpy as np
import pytest

# What the Python core gave on these transforms before its removal (#382).
GOLDEN = Path(__file__).with_name('parity_golden.json')


def _transform(quaternion, translation):
    return NS(rotation=NS(**dict(zip('xyzw', quaternion, strict=True))),
              translation=NS(**dict(zip('xyz', translation, strict=True))))


def test_rigid_transform_matrix_handles_rotation_translation_and_bad_quaternions():
    """Use TF's full rotation, not yaw alone, and reject invalid transforms."""
    transform = NS(rotation=NS(x=0., y=0., z=1., w=1.),
                   translation=NS(x=1., y=2., z=3.))
    matrix = np.asarray(rigid_transform_matrix(transform))
    assert matrix @ [2., 0., 0., 1.] == pytest.approx([1., 4., 3., 1.])
    transform.rotation.z = transform.rotation.w = 0.
    with pytest.raises(ValueError):
        rigid_transform_matrix(transform)


def test_random_transforms_give_the_recorded_matrices():
    """Keep the rotations on seeded transforms and the translations exactly."""
    rng = np.random.default_rng(377)
    for block in range(10):
        outputs = []
        for _ in range(200):
            transform = _transform(rng.normal(size=4) * 10. ** rng.uniform(-3., 3.),
                                   rng.uniform(-5., 5., 3))
            matrix = np.asarray(rigid_transform_matrix(transform))
            rotation, offset = matrix[:3, :3], transform.translation
            np.testing.assert_allclose(rotation @ rotation.T, np.eye(3), rtol=0., atol=4.e-15)
            np.testing.assert_array_equal(matrix[:3, 3], [offset.x, offset.y, offset.z])
            np.testing.assert_array_equal(matrix[3], [0., 0., 0., 1.])
            outputs.append({'rotation': rotation, 'translation': matrix[:3, 3]})
        assert not parity.check_golden(GOLDEN, f'random_transforms_{block}', outputs)


QUATERNION = 'Transform quaternion must be finite and nonzero'
TRANSLATION = 'Transform translation must be finite'


@pytest.mark.parametrize('quaternion, translation, expected', [
    ((0., 0., 0., 0.), (0., 0., 0.), QUATERNION),
    ((np.nan, 0., 0., 1.), (0., 0., 0.), QUATERNION),
    ((0., np.inf, 0., 1.), (0., 0., 0.), QUATERNION),
    ((0., 0., 1.e200, 1.), (0., 0., 0.), QUATERNION),
    ((1.e-200, 0., 0., 0.), (0., 0., 0.), QUATERNION),
    ((0., 0., 0., 1.), (np.nan, 0., 0.), TRANSLATION),
    ((0., 0., 0., 1.), (0., -np.inf, 0.), TRANSLATION),
])
def test_transform_error_messages(quaternion, translation, expected):
    """Reject an unusable transform with a message that names the bad part."""
    with pytest.raises(ValueError) as error:
        rigid_transform_matrix(_transform(quaternion, translation))
    assert str(error.value) == expected


@pytest.mark.parametrize('rpy, expected', [
    ((0., 0., 0.), (0., 0., 0., 1.)),
    ((math.pi / 2, 0., 0.), (math.sqrt(.5), 0., 0., math.sqrt(.5))),
    ((0., math.pi / 2, 0.), (0., math.sqrt(.5), 0., math.sqrt(.5))),
    ((0., 0., math.pi / 2), (0., 0., math.sqrt(.5), math.sqrt(.5))),
    # Roll first, then yaw, both about fixed axes: base x points to y, base y to z.
    ((math.pi / 2, 0., math.pi / 2), (.5, .5, .5, .5)),
])
def test_rpy_quaternion_is_a_fixed_axis_rotation(rpy, expected):
    """Use the ROS order: fixed-axis roll, then pitch, then yaw."""
    assert rpy_quaternion(*rpy) == pytest.approx(expected)
