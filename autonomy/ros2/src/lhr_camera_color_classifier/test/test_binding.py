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
