"""
Quality Analyzer for Document Images.

Computes:
1. Sharpness / Blurriness via Laplacian variance metric.
2. Contrast score via dynamic range and pixel intensity standard deviation.
3. Decision flag: triggers Superposition Enhancement Model when contrast < 120.
"""

from dataclasses import dataclass
import cv2
import numpy as np


@dataclass
class QualityMetrics:
    """Quality metrics computed for a document page image."""
    blur_score: float
    is_blurry: bool
    contrast_score: float
    contrast_std: float
    contrast_dynamic_range: float
    needs_enhancement: bool
    threshold: float = 120.0


class QualityAnalyzer:
    """
    Evaluates blurriness and contrast of document images.
    
    Standard thresholds:
    - Contrast threshold: 120.0 (dynamic range between 98th and 2nd percentiles)
    - Blur threshold: 100.0 (variance of the Laplacian)
    """

    def __init__(self, contrast_threshold: float = 120.0, blur_threshold: float = 100.0):
        self.contrast_threshold = contrast_threshold
        self.blur_threshold = blur_threshold

    def _to_grayscale(self, image: np.ndarray) -> np.ndarray:
        if len(image.shape) == 2:
            return image
        if image.shape[2] == 4:
            return cv2.cvtColor(image, cv2.COLOR_RGBA2GRAY)
        return cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)

    def calculate_blur_score(self, image: np.ndarray) -> float:
        """
        Calculates sharpness/blurriness using the variance of the Laplacian.
        Higher value = sharper image; lower value = blurry image.
        """
        gray = self._to_grayscale(image)
        laplacian = cv2.Laplacian(gray, cv2.CV_64F)
        variance = float(laplacian.var())
        return round(variance, 2)

    def calculate_contrast_score(self, image: np.ndarray) -> tuple[float, float, float]:
        """
        Calculates contrast using both dynamic range (max_val - min_val) and standard deviation.
        Returns:
            (primary_contrast_score, std_dev, dynamic_range)
        """
        gray = self._to_grayscale(image)
        min_val, max_val, _, _ = cv2.minMaxLoc(gray)
        dynamic_range = round(float(max_val - min_val), 2)
        std_dev = round(float(np.std(gray)), 2)

        # Primary contrast score evaluates the usable dynamic intensity range
        # across the document text and paper background.
        primary_contrast = dynamic_range
        return primary_contrast, std_dev, dynamic_range

    def analyze(self, image: np.ndarray) -> QualityMetrics:
        """
        Runs comprehensive quality check on an image.
        Returns QualityMetrics object containing scores and enhancement recommendation.
        """
        blur_score = self.calculate_blur_score(image)
        is_blurry = blur_score < self.blur_threshold

        contrast_score, std_dev, dynamic_range = self.calculate_contrast_score(image)
        
        # Trigger enhancement / superposition model if contrast is less than 120
        needs_enhancement = contrast_score < self.contrast_threshold

        return QualityMetrics(
            blur_score=blur_score,
            is_blurry=is_blurry,
            contrast_score=contrast_score,
            contrast_std=std_dev,
            contrast_dynamic_range=dynamic_range,
            needs_enhancement=needs_enhancement,
            threshold=self.contrast_threshold
        )
