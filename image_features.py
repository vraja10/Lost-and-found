"""
Image embeddings for visual item matching.

Two interchangeable back-ends, chosen automatically (override with IMAGE_BACKEND=deep|classical):

  * deep      ResNet-18 CNN (ImageNet-pretrained, torchvision) -> 512-d embedding.
              Used when `torch` + `torchvision` are installed and weights can be downloaded.
  * classical HSV colour histogram + spatial colour grid + HOG-style edge-orientation
              histogram (pure NumPy/Pillow) -> works everywhere, no GPU, no downloads.

Both return an L2-normalised vector; similarity = calibrated cosine in 0..1.
"""
import io
import os
from functools import lru_cache

import numpy as np
from PIL import Image

_DEEP = None          # (torch, model, preprocess) when the CNN is available
_BACKEND = None


def _try_deep():
    global _DEEP
    try:
        import torch
        from torchvision import models
        w = models.ResNet18_Weights.DEFAULT
        m = models.resnet18(weights=w)
        m.fc = torch.nn.Identity()
        m.eval()
        _DEEP = (torch, m, w.transforms())
        return True
    except Exception:
        return False


def backend() -> str:
    global _BACKEND
    if _BACKEND is None:
        pref = os.environ.get("IMAGE_BACKEND", "auto").lower()
        if pref in ("auto", "deep") and _try_deep():
            _BACKEND = "deep"
        else:
            _BACKEND = "classical"
    return _BACKEND


def backend_label() -> str:
    return ("Deep learning – ResNet-18 CNN embeddings" if backend() == "deep"
            else "Computer vision – HSV colour + HOG edge features")


def _load(source) -> Image.Image:
    if isinstance(source, (bytes, bytearray)):
        source = io.BytesIO(source)
    return Image.open(source).convert("RGB")


def _classical(img: Image.Image) -> np.ndarray:
    small = img.resize((96, 96))
    hsv = np.asarray(small.convert("HSV")).reshape(-1, 3).astype(int)
    idx = (hsv[:, 0] // 32) * 9 + (hsv[:, 1] // 86) * 3 + (hsv[:, 2] // 86)
    hist = np.bincount(idx, minlength=72).astype(float)
    hist = np.sqrt(hist / hist.sum())                       # Hellinger-normalised, L2 = 1

    grid = np.asarray(img.resize((3, 3), Image.BILINEAR), dtype=float).reshape(-1) / 255.0
    grid = grid - grid.mean()
    grid /= (np.linalg.norm(grid) + 1e-9)

    gray = np.asarray(img.convert("L").resize((64, 64)), dtype=float)
    gy, gx = np.gradient(gray)
    mag = np.hypot(gx, gy)
    bins = np.minimum(((np.arctan2(gy, gx) % np.pi) / np.pi * 8).astype(int), 7)
    cells = []
    for i in range(4):
        for j in range(4):
            sl = (slice(i * 16, (i + 1) * 16), slice(j * 16, (j + 1) * 16))
            cells.append(np.bincount(bins[sl].ravel(), weights=mag[sl].ravel(), minlength=8))
    hog = np.concatenate(cells)
    hog /= (np.linalg.norm(hog) + 1e-9)

    v = np.concatenate([hist, 0.6 * grid, 0.8 * hog])
    return v / (np.linalg.norm(v) + 1e-9)


def _deep(img: Image.Image) -> np.ndarray:
    torch, model, pre = _DEEP
    with torch.no_grad():
        v = model(pre(img).unsqueeze(0))[0].numpy().astype(float)
    return v / (np.linalg.norm(v) + 1e-9)


def _compute(source):
    try:
        img = _load(source)
        return _deep(img) if backend() == "deep" else _classical(img)
    except Exception:
        return None


@lru_cache(maxsize=1024)
def _embed_path(path: str):
    return _compute(path) if os.path.exists(path) else None


def embed(source):
    """source: file path (cached) or raw image bytes."""
    if isinstance(source, str):
        return _embed_path(source)
    return _compute(source)


def calibrate(cos: float) -> float:
    """Map raw cosine to a 0..1 'visual similarity' (back-end specific baseline)."""
    lo, hi = (0.45, 1.0) if backend() == "deep" else (0.55, 1.0)
    return float(min(1.0, max(0.0, (cos - lo) / (hi - lo))))


def similarity(a, b):
    """Similarity of two sources, or None when either image is missing/unreadable."""
    if a is None or b is None:
        return None
    ea, eb = embed(a), embed(b)
    if ea is None or eb is None:
        return None
    return calibrate(float(ea @ eb))
