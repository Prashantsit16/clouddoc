"""
Unified Document Preprocessing and OCR Pipeline.

Orchestrates:
1. 356 DPI High-Resolution Rasterization from PDF.
2. Quality Assessment (Blurriness & Contrast evaluation).
3. Superposition Model Enhancement for low-contrast pages (< 120).
4. PaddleOCR / Resilient OCR Extraction.
5. Persistent storage of:
   - Page images: page_{N}.jpg
   - Page texts: page_{N}.jpg.txt
"""

import os
import time
from dataclasses import dataclass, asdict
from typing import List, Optional
import cv2
import numpy as np
import fitz  # PyMuPDF

from app.processing.quality_analyzer import QualityAnalyzer, QualityMetrics
from app.processing.superposition_model import SuperpositionModel
from app.processing.ocr_engine import OCRProcessor


@dataclass
class PageResult:
    """Detailed result for an individual processed document page."""
    page_number: int
    dpi: int
    contrast_score: float
    blur_score: float
    superposition_applied: bool
    image_path: str
    text_path: str
    text: str
    line_count: int


@dataclass
class ProcessingResult:
    """Comprehensive result of the complete document processing pipeline."""
    total_pages: int
    extracted_text: str
    pages: List[PageResult]
    output_directory: str
    duration_ms: float
    enhancement_count: int
    average_contrast: float
    average_blur_score: float
    ocr_engine: str

    def to_dict(self) -> dict:
        return asdict(self)


class DocumentPreprocessorPipeline:
    """
    Production-ready pipeline for 356 DPI rendering, quality analysis,
    superposition enhancement, and OCR extraction.
    """

    TARGET_DPI = 356
    PDF_BASE_DPI = 72.0
    CONTRAST_THRESHOLD = 120.0
    BLUR_THRESHOLD = 100.0

    def __init__(
        self,
        contrast_threshold: float = CONTRAST_THRESHOLD,
        blur_threshold: float = BLUR_THRESHOLD,
        output_base_dir: str = "storage/processed",
        enable_ocr: bool = True,
        ocr_engine: Optional[OCRProcessor] = None,
        ocr_max_side: Optional[int] = None
    ):
        self.contrast_threshold = contrast_threshold
        self.blur_threshold = blur_threshold
        self.output_base_dir = output_base_dir
        self.enable_ocr = enable_ocr
        self.ocr_max_side = ocr_max_side

        # Initialize subcomponents
        self.analyzer = QualityAnalyzer(
            contrast_threshold=self.contrast_threshold,
            blur_threshold=self.blur_threshold
        )
        self.superposition_model = SuperpositionModel()
        if ocr_engine is not None:
            self.ocr_engine = ocr_engine
        elif enable_ocr:
            self.ocr_engine = OCRProcessor()
        else:
            self.ocr_engine = None

    def _calculate_zoom_matrix(self) -> fitz.Matrix:
        """Computes scale matrix to render PDF pages at exactly 356 DPI."""
        zoom = self.TARGET_DPI / self.PDF_BASE_DPI
        return fitz.Matrix(zoom, zoom)

    def _render_page_to_numpy(self, page: fitz.Page, matrix: fitz.Matrix) -> np.ndarray:
        """Renders a PDF page to a BGR numpy array at 356 DPI."""
        pixmap = page.get_pixmap(matrix=matrix, alpha=False)
        # Pixmap samples are RGB bytes
        img = np.frombuffer(pixmap.samples, dtype=np.uint8).reshape(pixmap.height, pixmap.width, 3)
        # Convert RGB to BGR for OpenCV compatibility
        return cv2.cvtColor(img, cv2.COLOR_RGB2BGR)

    def process_pdf(
        self,
        pdf_source: bytes | str,
        document_id: str | int = "doc",
        output_subdir: Optional[str] = None,
        max_pages: Optional[int] = None
    ) -> ProcessingResult:
        """
        Processes a PDF document through the complete 356 DPI enhancement & OCR pipeline.

        Args:
            pdf_source: PDF raw bytes or file path string.
            document_id: Identifier for organizing output directories.
            output_subdir: Optional custom output directory override.
            max_pages: Optional maximum number of pages to process.

        Returns:
            ProcessingResult containing per-page metrics, paths, and aggregated text.
        """
        start_time = time.perf_counter()

        # Determine output directory
        target_dir = output_subdir or os.path.join(self.output_base_dir, str(document_id))
        os.makedirs(target_dir, exist_ok=True)

        # Open document
        if isinstance(pdf_source, bytes):
            doc = fitz.open(stream=pdf_source, filetype="pdf")
        else:
            doc = fitz.open(pdf_source)

        zoom_matrix = self._calculate_zoom_matrix()
        page_results: List[PageResult] = []
        full_text_blocks: List[str] = []
        enhancement_count = 0
        contrast_scores: List[float] = []
        blur_scores: List[float] = []
        pages_to_process = min(len(doc), max_pages) if max_pages is not None else len(doc)

        try:
            for page_index in range(pages_to_process):
                page_num = page_index + 1
                page = doc[page_index]

                # Step 1: Render page at 356 DPI
                page_bgr = self._render_page_to_numpy(page, zoom_matrix)

                # Step 2: Quality Analysis (Blurriness & Contrast)
                metrics: QualityMetrics = self.analyzer.analyze(page_bgr)
                contrast_scores.append(metrics.contrast_score)
                blur_scores.append(metrics.blur_score)

                # Step 3: Superposition Model Enhancement Check
                # If contrast < 120, apply pre-built Superposition Model
                superposition_applied = False
                processed_image = page_bgr
                if metrics.needs_enhancement:
                    processed_image = self.superposition_model.enhance(page_bgr)
                    superposition_applied = True
                    enhancement_count += 1

                # Step 4: Save 356 DPI input/processed page image as .jpg
                image_filename = f"page_{page_num}.jpg"
                image_path = os.path.join(target_dir, image_filename)
                cv2.imwrite(image_path, processed_image, [int(cv2.IMWRITE_JPEG_QUALITY), 88])

                # Step 5: OCR Extraction
                page_text = ""
                lines = []
                if self.ocr_engine:
                    page_text, lines = self.ocr_engine.extract_text(
                        processed_image,
                        page_obj=page,
                        ocr_max_side=self.ocr_max_side
                    )
                else:
                    page_text = page.get_text().strip()

                full_text_blocks.append(page_text)

                # Step 6: Save per-page result as page_{page_num}.jpg.txt
                text_filename = f"page_{page_num}.jpg.txt"
                text_path = os.path.join(target_dir, text_filename)
                with open(text_path, "w", encoding="utf-8") as tf:
                    tf.write(page_text)

                page_results.append(PageResult(
                    page_number=page_num,
                    dpi=self.TARGET_DPI,
                    contrast_score=metrics.contrast_score,
                    blur_score=metrics.blur_score,
                    superposition_applied=superposition_applied,
                    image_path=os.path.abspath(image_path),
                    text_path=os.path.abspath(text_path),
                    text=page_text,
                    line_count=len(lines) if lines else len(page_text.splitlines())
                ))

        finally:
            doc.close()

        total_duration_ms = round((time.perf_counter() - start_time) * 1000, 2)
        avg_contrast = round(sum(contrast_scores) / len(contrast_scores), 2) if contrast_scores else 0.0
        avg_blur = round(sum(blur_scores) / len(blur_scores), 2) if blur_scores else 0.0
        combined_text = "\n\n--- Page Break ---\n\n".join(full_text_blocks)
        engine_name = self.ocr_engine.engine_type if self.ocr_engine else "none"

        return ProcessingResult(
            total_pages=len(page_results),
            extracted_text=combined_text,
            pages=page_results,
            output_directory=os.path.abspath(target_dir),
            duration_ms=total_duration_ms,
            enhancement_count=enhancement_count,
            average_contrast=avg_contrast,
            average_blur_score=avg_blur,
            ocr_engine=engine_name
        )
