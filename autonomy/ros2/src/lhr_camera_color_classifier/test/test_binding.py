"""The binding refuses image data that the C++ core cannot read."""

import lhr_camera_color_classifier_core as core
import numpy as np
import pytest


def test_debug_image_refuses_data_with_gaps():
    # Every second column of a larger array. The core would read the columns between them.
    data = np.zeros((4, 24), dtype=np.uint8)[:, ::2]
    with pytest.raises(ValueError, match='contiguous'):
        core.debug_image(data, 4, 4, 12, 'rgb8', core.ClassifierConfig())
    assert core.debug_image(data.copy(), 4, 4, 12, 'rgb8', core.ClassifierConfig()).nbytes == 48


@pytest.mark.parametrize('reverse', [np.s_[::-1], np.s_[:, ::-1]])
def test_debug_image_refuses_a_reversed_array(reverse):
    # Such a view starts at its last row or byte. The core would read past the end of the array.
    data = np.zeros((4, 12), dtype=np.uint8)[reverse]
    with pytest.raises(ValueError, match='contiguous'):
        core.debug_image(data, 4, 4, 12, 'rgb8', core.ClassifierConfig())
