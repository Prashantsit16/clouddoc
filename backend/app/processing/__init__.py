"""
Document Preprocessing and Quality Enhancement Pipeline Package.

Includes:
- 356 DPI page rasterization
- Blur metric calculation (Laplacian variance)
- Contrast metric calculation & threshold evaluation (threshold: 120)
- Superposition enhancement model for low-contrast documents (< 120)
- PaddleOCR and fallback extraction engine
- Page image (.jpg) and page text (.jpg.txt) persistent storage
"""

from app.processing.quality_analyzer import QualityAnalyzer, QualityMetrics
from app.processing.superposition_model import SuperpositionModel
from app.processing.ocr_engine import OCRProcessor
from app.processing.pipeline import DocumentPreprocessorPipeline, ProcessingResult, PageResult

__all__ = [
    "QualityAnalyzer",
    "QualityMetrics",
    "SuperpositionModel",
    "OCRProcessor",
    "DocumentPreprocessorPipeline",
    "ProcessingResult",
    "PageResult",
]

