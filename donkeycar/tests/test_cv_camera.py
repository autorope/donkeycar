"""CvCam, and the template's choice of camera for it."""
import types

import numpy as np

from donkeycar.parts import cv as cv_parts
from donkeycar.templates import complete


def test_cvcam_uses_the_configured_camera_index(monkeypatch):
    made = {}
    monkeypatch.setattr(cv_parts, "CvCam", lambda **kw: made.update(kw) or "camera")
    cfg = types.SimpleNamespace(DONKEY_GYM=False, CAMERA_TYPE="CVCAM", CAMERA_INDEX=2,
                                IMAGE_W=160, IMAGE_H=120, IMAGE_DEPTH=3)
    assert complete.get_camera(cfg) == "camera"
    assert made["iCam"] == 2
