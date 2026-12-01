"""OpenCV preprocessing for OCR: render, deskew, denoise, binarise."""

from __future__ import annotations

from typing import Any

import cv2
import numpy as np


def to_grayscale(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Return a single-channel grayscale image."""
    if image.ndim == 2:
        return image
    if image.shape[2] == 4:
        return cv2.cvtColor(image, cv2.COLOR_BGRA2GRAY)
    return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)


def denoise(gray: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Reduce scanner/JPEG noise without destroying glyph edges."""
    return cv2.fastNlMeansDenoising(gray, None, h=10, templateWindowSize=7, searchWindowSize=21)


def binarise(gray: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Otsu binarisation makes the text layer high-contrast for Tesseract."""
    _, binary = cv2.threshold(gray, 0, 255, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    return binary


def _projection_skew_angle(binary: np.ndarray[Any, Any]) -> float:
    """Estimate page skew from the horizontal ink projection.

    ``minAreaRect`` over all foreground pixels is unreliable for full pages:
    the page rectangle itself dominates and produces a large false angle. A
    projection-profile search over a bounded range is slower per page but only
    rotates when the text rows genuinely align better at a non-zero angle.
    """
    # Work on a quarter-size image; the winning angle is applied to the full
    # resolution page once.
    small = cv2.resize(binary, None, fx=0.25, fy=0.25, interpolation=cv2.INTER_AREA)
    height, width = small.shape[:2]
    ink = (small < 128).astype(np.float32)
    best_angle = 0.0
    best_score = -1.0
    for angle in np.arange(-10.0, 10.0 + 0.25, 0.5):
        rotated: np.ndarray[Any, Any]
        if abs(angle) < 1e-6:
            rotated = ink
        else:
            matrix = cv2.getRotationMatrix2D((width / 2, height / 2), float(angle), 1.0)
            rotated = cv2.warpAffine(
                ink,
                matrix,
                (width, height),
                flags=cv2.INTER_NEAREST,
                borderValue=0,
            )
        score = float(np.var(rotated.sum(axis=1)))
        if score > best_score:
            best_score = score
            best_angle = float(angle)
    return best_angle


def deskew(binary: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Rotate a binarised page so text baselines are horizontal."""
    angle = _projection_skew_angle(binary)
    if abs(angle) < 0.5 or abs(angle) > 10:
        return binary

    height, width = binary.shape[:2]
    matrix = cv2.getRotationMatrix2D((width / 2, height / 2), angle, 1.0)
    return cv2.warpAffine(
        binary,
        matrix,
        (width, height),
        flags=cv2.INTER_CUBIC,
        borderMode=cv2.BORDER_REPLICATE,
    )


def preprocess(image: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Run the full preprocessing chain on a rendered page image."""
    gray = to_grayscale(image)
    denoised = denoise(gray)
    binary = binarise(denoised)
    return deskew(binary)


__all__ = ["binarise", "denoise", "deskew", "preprocess", "to_grayscale"]
