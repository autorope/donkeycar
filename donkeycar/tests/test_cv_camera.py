"""CvCam, and the template's choice of camera for CVCAM and WEBCAM."""
import types

import numpy as np

from donkeycar.parts import camera as camera_parts
from donkeycar.parts import cv as cv_parts
from donkeycar.templates import complete


def test_cvcam_uses_the_configured_camera_index(monkeypatch):
    made = {}
    monkeypatch.setattr(cv_parts, "CvCam", lambda **kw: made.update(kw) or "camera")
    cfg = types.SimpleNamespace(DONKEY_GYM=False, CAMERA_TYPE="CVCAM", CAMERA_INDEX=2,
                                IMAGE_W=160, IMAGE_H=120, IMAGE_DEPTH=3)
    assert complete.get_camera(cfg) == "camera"
    assert made["iCam"] == 2


def test_webcam_uses_the_configured_camera_index(monkeypatch):
    made = {}
    monkeypatch.setattr(camera_parts, "Webcam", lambda **kw: made.update(kw) or "camera")
    cfg = types.SimpleNamespace(DONKEY_GYM=False, CAMERA_TYPE="WEBCAM", CAMERA_INDEX=2,
                                IMAGE_W=160, IMAGE_H=120, IMAGE_DEPTH=3)
    assert complete.get_camera(cfg) == "camera"
    assert made["camera_index"] == 2


class FakeCapture:
    """A cv2.VideoCapture that delivers frames of one shape."""
    def __init__(self, shape):
        self.shape = shape

    def isOpened(self):
        return True

    def set(self, prop, value):
        return True

    def read(self):
        return True, np.zeros(self.shape, dtype=np.uint8)

    def release(self):
        pass


def make_cvcam(monkeypatch, shape):
    monkeypatch.setattr(cv_parts.cv2, "VideoCapture", lambda index: FakeCapture(shape))
    return cv_parts.CvCam(image_w=160, image_h=120)


def test_cvcam_never_exposes_a_frame_before_resizing_it(monkeypatch):
    """The drive loop reads the frame while the camera thread is polling."""
    cam = make_cvcam(monkeypatch, (240, 320, 3))
    seen = []
    resize = cv_parts.cv2.resize

    def resize_while_drive_loop_reads(*args):
        seen.append(cam.run_threaded().shape)
        return resize(*args)

    monkeypatch.setattr(cv_parts.cv2, "resize", resize_while_drive_loop_reads)
    cam.poll()
    assert seen == [(120, 160, 3)]
    assert cam.run_threaded().shape == (120, 160, 3)


def test_cvcam_resizes_a_frame_with_width_and_height_swapped(monkeypatch):
    cam = make_cvcam(monkeypatch, (160, 120, 3))
    assert cam.run_threaded().shape == (120, 160, 3)
