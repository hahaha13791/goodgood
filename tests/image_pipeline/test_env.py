"""C 작업에 필요한 라이브러리가 설치됐는지 확인한다."""

import importlib

import pytest


@pytest.mark.parametrize("module", ["cv2", "rembg", "PIL", "numpy", "PySide6.QtSvg"])
def test_import(module: str) -> None:
    assert importlib.import_module(module) is not None
