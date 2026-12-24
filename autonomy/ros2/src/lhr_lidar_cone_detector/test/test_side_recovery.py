"""Check motion-separated side evidence through the detector."""

from lhr_lidar_cone_detector.replay import DetectorReplay
from lhr_perception_common_core import LEFT, Pose2D, RIGHT, UNKNOWN
import pytest


@pytest.fixture
def detector():
    return DetectorReplay()


def test_stationary_start_and_duplicate_stamp_do_not_confirm_sides(detector):
    """Only genuinely new travelled viewpoints can establish a side label."""
    detector.core.cone_map = [[2., 1.5, 1.], [2., -1.5, 1.]]
    for stamp in range(1, 6):
        detector.core.update_side_classification(Pose2D(stamp, 0., 0., 0.))
    assert detector.core.cone_sides == [UNKNOWN, UNKNOWN]
    assert detector.core.side_votes == [0., 0.]
    detector.core.update_side_classification(Pose2D(6, 1., 0., 0.))
    assert detector.core.cone_sides == [UNKNOWN, UNKNOWN]
    detector.core.update_side_classification(Pose2D(6, 2., 0., 0.))
    assert detector.core.cone_sides == [UNKNOWN, UNKNOWN]
    detector.core.update_side_classification(Pose2D(7, 2., 0., 0.))
    assert detector.core.cone_sides == [LEFT, RIGHT]


def test_newly_mapped_cones_behind_vehicle_cannot_confirm_old_evidence(detector):
    """Travel without a new side observation must not count as confirmation."""
    detector.core.cone_map = [[2., 1.5, 1.]]
    detector.core.update_side_classification(Pose2D(1, 0., 0., 0.))
    detector.core.update_side_classification(Pose2D(2, 1., 0., 0.))
    detector.core.update_side_classification(Pose2D(3, 3., 0., 0.))
    detector.core.update_side_classification(Pose2D(4, 4., 0., 0.))
    assert detector.core.cone_sides == [UNKNOWN]
    detector.core.update_side_classification(Pose2D(5, 1., 0., 0.))
    assert detector.core.cone_sides == [UNKNOWN]


def test_corrective_viewpoints_replace_wrong_sides(detector):
    """A bad initial corridor can recover. test_detector_shell.cpp checks its markers."""
    detector.core.cone_map = [[x, y, 1.] for y in (1.5, -1.5) for x in (4., 6., 8.)]
    for stamp, x in enumerate((0., 1., 2.), start=1):
        detector.core.update_side_classification(Pose2D(stamp, x, 3., 0.))
    assert detector.core.cone_sides[0] == RIGHT
    for stamp, x in enumerate((3., 4., 5., 6.), start=4):
        detector.core.update_side_classification(Pose2D(stamp, x, 0., 0.))
    assert detector.core.cone_sides == [LEFT] * 3 + [RIGHT] * 3


def test_unobserved_boundaries_retain_evidence_when_only_one_side_is_visible(detector):
    """A new right-side observation must not erase the mapped left boundary's votes."""
    detector.core.cone_map = [[2., 1.5, 1.], [2., -1.5, 1.]]
    for stamp, x in enumerate((0., 1., 2.), start=1):
        detector.core.update_side_classification(Pose2D(stamp, x, 0., 0.))
    before = detector.core.side_votes
    assert before[0] > 0. > before[1]
    detector.core.cone_map += [[22., -1.5, 1.]]
    detector.core.update_side_classification(Pose2D(4, 20., 0., 0.))
    assert detector.core.side_votes[:2] == before


def test_distant_fresh_observation_cannot_confirm_a_stale_fragment(detector):
    """Evidence on another disconnected boundary cannot confirm an unseen cone."""
    detector.core.cone_map = [[2., 1.5, 1.], [22., -1.5, 1.]]
    for stamp, x in enumerate((0., 1., 20.), start=1):
        detector.core.update_side_classification(Pose2D(stamp, x, 0., 0.))
    assert detector.core.cone_sides == [UNKNOWN, UNKNOWN]
    detector.core.update_side_classification(Pose2D(4, 21., 0., 0.))
    assert detector.core.cone_sides == [UNKNOWN, RIGHT]
