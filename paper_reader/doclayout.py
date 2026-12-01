"""Local PP-DocLayout-S inference and its page-coordinate boundary."""

from __future__ import annotations

from dataclasses import dataclass
from hashlib import file_digest
from math import isfinite
from pathlib import Path
from threading import Lock
from contextlib import contextmanager
import logging
import os
import subprocess

import pymupdf as mu

from .selection import Box


REVISION = "d57ac8cee45e9f07c432e5335870bd04535d2014"
MODEL_FILES = {
    "inference.json": "ac09e931895d4c442e5379ab3b7e9b583baf288e816ab7675ca519da9eb2a9d7",
    "inference.pdiparams": "491c3382d84ca04d2033afbee0c105942ed82fea392bb4a19170646adebe088a",
    "inference.yml": "6f690098c438214c67822239a568f0bc2bbe97a8f02fba93e492d4f2c47523c3",
}
LABELS = (
    "paragraph_title", "image", "text", "number", "abstract", "content", "figure_title",
    "formula", "table", "table_title", "reference", "doc_title", "footnote", "header",
    "algorithm", "footer", "seal", "chart_title", "chart", "formula_number", "header_image",
    "footer_image", "aside_text",
)
INPUT_SIZE = 480
SCORE_THRESHOLD = .5
LOGGER = logging.getLogger(__name__)
_lock = Lock()
_predictor = None
_unavailable = False


@dataclass(frozen=True, slots=True)
class Region:
    label: str
    box: Box
    score: float


def model_directory() -> Path:
    if override := os.environ.get("PAPER_PDF_READER_LAYOUT_MODEL_DIR"):
        return Path(override)
    root = Path(__file__).resolve().parents[1]
    return root / "data" / "models" / "pp-doclayout-s"


@contextmanager
def _hidden_child_windows():
    """Keep the console programs that paddle starts while it loads from flashing a window.

    Importing paddle runs `where nvcc` and `where ccache`. A build without a console of its own gives each of
    them a console window that is visible for a moment, right after a PDF is opened."""
    if os.name != "nt":
        yield
        return
    original = subprocess.Popen.__init__

    def init(self, *args, **kwargs):
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
        original(self, *args, **kwargs)

    subprocess.Popen.__init__ = init
    try:
        yield
    finally:
        subprocess.Popen.__init__ = original


def _local_predictor():
    folder = model_directory().resolve()
    for name, expected in MODEL_FILES.items():
        with (folder / name).open("rb") as file:
            digest = file_digest(file, "sha256").hexdigest()
        if digest != expected:
            raise ValueError(f"Unexpected SHA-256 for {name}")
    with _hidden_child_windows():
        from paddle.inference import Config, create_predictor

    config = Config(str(folder / "inference.json"), str(folder / "inference.pdiparams"))
    config.disable_gpu()
    config.set_cpu_math_library_num_threads(2)
    config.disable_glog_info()
    config.enable_new_ir()
    config.enable_new_executor()
    config.enable_memory_optim()
    # This export's PIR attributes are unsupported by the Windows oneDNN path.
    config.disable_mkldnn()
    with _hidden_child_windows():
        predictor = create_predictor(config)
    if (set(predictor.get_input_names()) != {"image", "scale_factor"}
            or predictor.get_output_names() != ["fetch_name_0", "fetch_name_1"]):
        raise ValueError("Unexpected PP-DocLayout-S model inputs or outputs")
    return predictor


def _page_regions(boxes, pixmap, scale, derotation):
    """Return verified boxes in the same unrotated coordinates as PyMuPDF text."""
    regions = []
    image_bounds = mu.Rect(0, 0, pixmap.width, pixmap.height)
    for raw_index, score, *coordinates in boxes:
        if not all(map(isfinite, (raw_index, score, *coordinates))):
            raise ValueError("Invalid layout detection")
        index = int(raw_index)
        if not 0 <= index < len(LABELS) or index != raw_index or not 0 <= score <= 1:
            raise ValueError("Invalid layout label or score")
        x0, y0, x1, y1 = coordinates
        if x0 > x1 or y0 > y1:
            raise ValueError("Inverted layout box")
        if score <= SCORE_THRESHOLD:
            continue
        box = mu.Rect(coordinates) & image_bounds
        if not box.is_empty:
            x0, y0, x1, y1 = box
            page_box = mu.Rect((x0 + pixmap.x) / scale, (y0 + pixmap.y) / scale,
                               (x1 + pixmap.x) / scale, (y1 + pixmap.y) / scale)
            regions.append(Region(LABELS[index], tuple(page_box * derotation), float(score)))
    return tuple(regions)


def _predict_boxes(predictor, pixmap):
    import cv2
    import numpy as np

    rgb = np.frombuffer(pixmap.samples_mv, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)
    resized = cv2.resize(rgb, (INPUT_SIZE, INPUT_SIZE), interpolation=cv2.INTER_CUBIC)
    # Match the pinned inference.yml. The static graph maps boxes back to
    # original image pixels with scale_factor and performs class-wise NMS.
    image = resized.astype(np.float32) / 255
    image -= np.array((.485, .456, .406), dtype=np.float32)
    image /= np.array((.229, .224, .225), dtype=np.float32)
    predictor.get_input_handle("image").copy_from_cpu(np.ascontiguousarray(image.transpose(2, 0, 1)[None]))
    predictor.get_input_handle("scale_factor").copy_from_cpu(
        np.array([[INPUT_SIZE / pixmap.height, INPUT_SIZE / pixmap.width]], dtype=np.float32))
    predictor.run()
    boxes = predictor.get_output_handle("fetch_name_0").copy_to_cpu()
    counts = predictor.get_output_handle("fetch_name_1").copy_to_cpu()
    if boxes.ndim != 2 or boxes.shape[1] != 6 or counts.shape != (1,) or not 0 <= counts[0] <= len(boxes):
        raise ValueError("Invalid layout output shape")
    return boxes[:int(counts[0])]


def detect_layout(page) -> tuple[Region, ...] | None:
    """Return an empty tuple on a successful empty detection, and None on failure."""
    global _predictor, _unavailable
    with _lock:
        if _unavailable:
            return None
        if _predictor is None:
            try:
                _predictor = _local_predictor()
            except Exception as error:
                LOGGER.warning("PP-DocLayout-S initialization failed (%s)", type(error).__name__)
                _unavailable = True
                return None
        try:
            # Cap the long edge before resizing the image to the model input.
            scale = min(2.0, 1600 / max(page.rect.width, page.rect.height))
            pixmap = page.get_pixmap(matrix=mu.Matrix(scale, scale), colorspace=mu.csRGB, annots=False)
            return _page_regions(_predict_boxes(_predictor, pixmap), pixmap, scale, page.derotation_matrix)
        except Exception as error:
            LOGGER.warning("PP-DocLayout-S page inference failed (%s)", type(error).__name__)
            return None
