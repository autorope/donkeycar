import sys
from types import ModuleType, SimpleNamespace

import numpy as np
import pytest

from donkeycar.parts.camera import Webcam
from donkeycar.templates import complete


class FakeCamera:
    def __init__(self, device, resolution, color_space):
        self.device = device

    def start(self):
        pass

    def stop(self):
        pass

    def query_image(self):
        return True

    def get_image(self):
        return object()


@pytest.fixture
def fake_pygame(monkeypatch):
    """Stand in for pygame, which is not installed by default."""
    modules = {name: ModuleType(name) for name in (
        'pygame', 'pygame.camera', 'pygame.image', 'pygame.transform',
        'pygame.surfarray')}
    pygame = modules['pygame']
    pygame.init = lambda: None
    pygame.camera = modules['pygame.camera']
    pygame.image = modules['pygame.image']
    pygame.transform = modules['pygame.transform']
    pygame.surfarray = modules['pygame.surfarray']
    pygame.camera.init = lambda: None
    pygame.camera.list_cameras = lambda: ['/dev/video0', '/dev/video1']
    pygame.camera.Camera = FakeCamera
    pygame.transform.scale = lambda surface, size: surface
    pygame.transform.flip = lambda surface, flip_x, flip_y: surface
    pygame.transform.rotate = lambda surface, angle: surface
    pygame.surfarray.pixels3d = lambda surface: np.zeros((160, 120, 3), np.uint8)
    for name, module in modules.items():
        monkeypatch.setitem(sys.modules, name, module)


def test_stereo_webcams_open_their_own_camera(fake_pygame):
    cfg = SimpleNamespace(CAMERA_TYPE='WEBCAM', IMAGE_W=160, IMAGE_H=120,
                          IMAGE_DEPTH=3, BGR2RGB=False)
    parts = []

    class Vehicle:
        def add(self, part, **kwargs):
            parts.append(part)

    complete.add_camera(Vehicle(), cfg, 'stereo')

    webcams = [p for p in parts if isinstance(p, Webcam)]
    assert [p.cam.device for p in webcams] == ['/dev/video0', '/dev/video1']


def test_webcam_grayscale_frame(fake_pygame):
    cam = Webcam(image_w=160, image_h=120, image_d=1)

    assert cam.frame.shape == (160, 120)
    assert cam.frame.dtype == np.uint8
