"""
Unit and integration tests for the Document Preprocessing, Quality Analysis,
Superposition Enhancement Model, and Page Artifacts Pipeline.
"""

import os
import cv2
import numpy as np
import pytest
import fitz

from app.processing import (
    QualityAnalyzer,
    QualityMetrics,
    SuperpositionModel,
    OCRProcessor,
    DocumentPreprocessorPipeline
)


@pytest.fixture
def sample_pdf_bytes():
    """Generates a simple 2-page in-memory PDF for testing."""
    doc = fitz.open()
    
    # Page 1: Standard high-contrast text
    p1 = doc.new_page(width=595, height=842)
    p1.insert_text((50, 72), "CloudDoc High Contrast Page 1: Verification Test", fontsize=16)
    p1.insert_text((50, 110), "This page tests standard 356 DPI rasterization and OCR.", fontsize=11)
    
    # Page 2: Second page
    p2 = doc.new_page(width=595, height=842)
    p2.insert_text((50, 72), "CloudDoc Page 2: Secondary Content Extraction", fontsize=16)
    p2.insert_text((50, 110), "Testing multi-page persistence of images and text files.", fontsize=11)
    
    pdf_bytes = doc.tobytes()
    doc.close()
    return pdf_bytes


def test_356_dpi_scale_matrix():
    """Verifies zoom factor mathematically maps 72 DPI coordinate space to 356 DPI."""
    pipeline = DocumentPreprocessorPipeline()
    matrix = pipeline._calculate_zoom_matrix()
    expected_scale = 356.0 / 72.0
    assert abs(matrix.a - expected_scale) < 1e-4
    assert abs(matrix.d - expected_scale) < 1e-4


def test_blur_score_calculation():
    """Sharp synthetic image must score significantly higher than blurred image."""
    analyzer = QualityAnalyzer()
    
    # Create sharp checkerboard pattern
    sharp = np.zeros((200, 200), dtype=np.uint8)
    sharp[::20, :] = 255
    sharp[:, ::20] = 255
    
    # Create heavily blurred counterpart
    blurry = cv2.GaussianBlur(sharp, (21, 21), 0)
    
    sharp_score = analyzer.calculate_blur_score(sharp)
    blur_score = analyzer.calculate_blur_score(blurry)
    
    assert sharp_score > blur_score
    assert sharp_score > 100.0


def test_contrast_threshold_decision():
    """Verifies that contrast < 120 triggers enhancement, while >= 120 does not."""
    analyzer = QualityAnalyzer(contrast_threshold=120.0)
    
    # Low contrast image (narrow intensity band: 140 to 180 -> dynamic range 40 < 120)
    low_contrast = np.random.randint(140, 180, (200, 200, 3), dtype=np.uint8)
    low_metrics = analyzer.analyze(low_contrast)
    assert low_metrics.contrast_score < 120.0
    assert low_metrics.needs_enhancement is True

    # High contrast image (dynamic range 0 to 255 -> 255 >= 120)
    high_contrast = np.zeros((200, 200, 3), dtype=np.uint8)
    high_contrast[:100, :] = 255
    high_metrics = analyzer.analyze(high_contrast)
    assert high_metrics.contrast_score >= 120.0
    assert high_metrics.needs_enhancement is False


def test_superposition_model_boosts_contrast():
    """Verifies the Superposition Model enhances low-contrast images to exceed the 120 threshold."""
    analyzer = QualityAnalyzer(contrast_threshold=120.0)
    model = SuperpositionModel()

    # Create faded synthetic document page
    faded_page = np.random.randint(155, 195, (250, 250, 3), dtype=np.uint8)
    initial_metrics = analyzer.analyze(faded_page)
    assert initial_metrics.contrast_score < 120.0
    assert initial_metrics.needs_enhancement is True

    enhanced = model.enhance(faded_page)
    post_metrics = analyzer.analyze(enhanced)
    
    # Enhanced output must achieve high contrast >= 120
    assert post_metrics.contrast_score >= 120.0
    assert post_metrics.contrast_score > initial_metrics.contrast_score


def test_pipeline_end_to_end(sample_pdf_bytes, tmp_path):
    """Processes PDF and verifies 356 DPI rasterization, persistence of page images and txt files."""
    output_dir = str(tmp_path / "processed_test")
    pipeline = DocumentPreprocessorPipeline(output_base_dir=output_dir, ocr_max_side=960)
    
    result = pipeline.process_pdf(
        pdf_source=sample_pdf_bytes,
        document_id="unit_test_doc"
    )

    assert result.total_pages == 2
    assert "Verification Test" in result.extracted_text
    assert "Secondary Content Extraction" in result.extracted_text
    assert len(result.pages) == 2

    # Check that each page generated page_{i}.jpg and page_{i}.jpg.txt
    for page in result.pages:
        assert page.dpi == 356
        assert os.path.exists(page.image_path)
        assert os.path.exists(page.text_path)
        assert page.image_path.endswith(f"page_{page.page_number}.jpg")
        assert page.text_path.endswith(f"page_{page.page_number}.jpg.txt")
        
        # Verify text file content matches extracted text
        with open(page.text_path, "r", encoding="utf-8") as tf:
            saved_content = tf.read()
        assert page.text == saved_content


def test_get_document_pages_api(client, test_user_token, sample_pdf_bytes, tmp_path):
    """Tests the GET /documents/{id}/pages REST endpoint."""
    headers = {"Authorization": f"Bearer {test_user_token}"}
    
    # 1. Create document
    create_res = client.post(
        "/documents",
        json={"filename": "test_preprocessed.pdf"},
        headers=headers
    )
    assert create_res.status_code == 201
    doc_id = create_res.json()["id"]

    # 2. Simulate pipeline storing pages in storage/processed/{doc_id}
    storage_dir = os.path.join("storage", "processed", str(doc_id))
    os.makedirs(storage_dir, exist_ok=True)
    try:
        pipeline = DocumentPreprocessorPipeline(output_base_dir="storage/processed", ocr_max_side=960)
        pipeline.process_pdf(sample_pdf_bytes, document_id=doc_id)

        # 3. Request pages through API
        pages_res = client.get(f"/documents/{doc_id}/pages", headers=headers)
        assert pages_res.status_code == 200
        data = pages_res.json()
        assert data["document_id"] == doc_id
        assert data["total_pages"] == 2
        assert len(data["pages"]) == 2
        assert data["pages"][0]["image_filename"] == "page_1.jpg"
        assert data["pages"][0]["text_filename"] == "page_1.jpg.txt"
        assert "Verification Test" in data["pages"][0]["text_content"]

    finally:
        # Cleanup test artifacts
        import shutil
        if os.path.exists(storage_dir):
            shutil.rmtree(storage_dir)
