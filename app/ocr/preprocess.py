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


def deskew(binary: np.ndarray[Any, Any]) -> np.ndarray[Any, Any]:
    """Rotate a binarised page so text baselines are horizontal."""
    foreground = np.column_stack(np.where(binary < 128))
    if foreground.size == 0 or len(foreground) < 20:
        return binary

    angle = cv2.minAreaRect(foreground.astype(np.float32))[-1]
    if angle < -45:
        angle = -(90 + angle)
    else:
        angle = -angle

    if abs(angle) < 0.5 or abs(angle) > 45:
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
