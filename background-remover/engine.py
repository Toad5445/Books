"""Loads the BiRefNet background-removal model and runs it on the graphics card
when one is available (otherwise on the processor)."""

from __future__ import annotations

import os
import warnings

from PIL import Image, ImageOps

MODEL = os.environ.get("BGR_MODEL", "birefnet-general")


class Engine:
    def __init__(self) -> None:
        import onnxruntime as ort

        # onnxruntime-gpu ships without CUDA itself. setup.bat installs CUDA and
        # cuDNN as pip packages, and this loads them before the model starts.
        try:
            ort.preload_dlls()
        except Exception:
            pass

        from rembg import new_session

        wanted = ["CPUExecutionProvider"]
        if "CUDAExecutionProvider" in ort.get_available_providers():
            wanted.insert(0, "CUDAExecutionProvider")
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            self.session = new_session(MODEL, providers=wanted)
        active = self.session.inner_session.get_providers()
        self.device = "graphics card" if "CUDAExecutionProvider" in active else "processor"

    def remove(self, path: str) -> Image.Image:
        from rembg import remove

        with Image.open(path) as im:
            im = ImageOps.exif_transpose(im)  # phone photos store rotation separately
            im = im.convert("RGBA")
        return remove(im, session=self.session)
