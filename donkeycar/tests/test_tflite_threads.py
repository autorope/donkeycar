"""TFLITE_NUM_THREADS reaches the .tflite interpreter, and only when set."""
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from donkeycar.parts import interpreter as interpreter_module
from donkeycar.parts.interpreter import TfLite
from donkeycar.utils import get_model_by_type


def _cfg(**settings: Any) -> SimpleNamespace:
    return SimpleNamespace(IMAGE_H=120, IMAGE_W=160, IMAGE_DEPTH=3, **settings)


@pytest.fixture
def created_with(monkeypatch: pytest.MonkeyPatch) -> list[dict[str, Any]]:
    """ Replace the real interpreter, and record what each is created with. """
    calls: list[dict[str, Any]] = []

    class FakeInterpreter:
        def __init__(self, **kwargs: Any) -> None:
            calls.append(kwargs)

        def get_signature_list(self) -> dict[str, dict[str, list[str]]]:
            return {'serving_default': {'inputs': ['img_in'],
                                        'outputs': ['0', '1']}}

        def get_signature_runner(self) -> None:
            return None

    monkeypatch.setattr(interpreter_module, 'get_tflite_interpreter',
                        lambda: FakeInterpreter)
    return calls


@pytest.mark.parametrize('settings', [{}, {'TFLITE_NUM_THREADS': None}])
def test_unset_creates_the_interpreter_as_before(
        created_with: list[dict[str, Any]], settings: dict[str, Any]) -> None:
    get_model_by_type('tflite_linear', _cfg(**settings)).load('m.tflite')
    assert created_with == [{'model_path': 'm.tflite'}]


def test_set_reaches_the_interpreter(
        created_with: list[dict[str, Any]]) -> None:
    pilot = get_model_by_type('tflite_linear', _cfg(TFLITE_NUM_THREADS=4))
    pilot.load('m.tflite')
    pilot.load('m.tflite')  # the template reloads a model that has changed
    assert created_with == [{'model_path': 'm.tflite', 'num_threads': 4}] * 2


@pytest.mark.parametrize('value', [0, -1, 2.0, '4', True])
def test_bad_value_names_the_setting(value: Any) -> None:
    with pytest.raises(ValueError, match='TFLITE_NUM_THREADS'):
        TfLite(num_threads=value)


def test_threads_do_not_change_the_prediction(tmp_path: Path) -> None:
    pytest.importorskip('tensorflow', reason='needed to create a model')
    from donkeycar.parts.interpreter import keras_to_tflite
    model_path = str(tmp_path / 'model.tflite')
    keras_to_tflite(get_model_by_type('linear', _cfg()).interpreter.model,
                    model_path)
    image = np.random.default_rng(0).integers(
        0, 255, (120, 160, 3), dtype=np.uint8)
    results = []
    for threads in (None, 4):
        pilot = get_model_by_type('tflite_linear',
                                  _cfg(TFLITE_NUM_THREADS=threads))
        pilot.load(model_path)
        results.append([float(value) for value in pilot.run(image)])
    assert results[1] == pytest.approx(results[0], abs=1e-5)
