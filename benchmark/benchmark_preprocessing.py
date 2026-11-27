"""
CloudDoc Performance Benchmark: With vs. Without 356 DPI Preprocessing Pipeline.

Benchmark Scenario:
- 10 PDF documents (mix of crisp high-contrast and degraded/faded low-contrast PDFs).
- Baseline: Direct PDF stream text extraction (without 356 DPI rendering, without quality check, without enhancement).
- Preprocessed Pipeline:
  1. 356 DPI high-resolution page rendering.
  2. Blur detection (Laplacian variance) & Contrast calculation.
  3. Superposition Model enhancement when contrast < 120.
  4. OCR text extraction.
  5. Persistence of page images (page_N.jpg) and page texts (page_N.jpg.txt).
- Concurrency: Parallel processing across worker thread pool.
- Performance Goal: Complete batch processing of 10 files in < 6.0 seconds.
"""

import os
import sys
import time
import json
import statistics
from concurrent.futures import ThreadPoolExecutor
from typing import List, Dict, Any

# Ensure backend can be imported
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.abspath(os.path.join(current_dir, ".."))
backend_dir = os.path.join(project_root, "backend")
if project_root not in sys.path:
    sys.path.insert(0, project_root)
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

import fitz  # PyMuPDF
from app.processing import DocumentPreprocessorPipeline


def create_test_pdf_corpus(corpus_dir: str, count: int = 10) -> List[Dict[str, Any]]:
    """
    Generates a controlled corpus of 10 test PDFs:
    - 5 standard high-contrast documents
    - 5 low-contrast / faded documents (contrast < 120) to exercise the Superposition Model.
    """
    os.makedirs(corpus_dir, exist_ok=True)
    file_manifest = []

    for i in range(1, count + 1):
        filename = f"test_doc_{i:02d}.pdf"
        file_path = os.path.join(corpus_dir, filename)
        is_low_contrast = (i % 2 == 0)  # Evens are low-contrast, odds are high-contrast

        doc = fitz.open()
        page = doc.new_page(width=595, height=842)
        
        if is_low_contrast:
            # Low contrast: gray text on shaded background (contrast dynamic range ~ 60 < 120)
            rect = fitz.Rect(0, 0, 595, 842)
            page.draw_rect(rect, color=(0.7, 0.7, 0.7), fill=(0.75, 0.75, 0.75))
            page.insert_text((50, 60), f"Faded Document #{i}", fontsize=16, color=(0.45, 0.45, 0.45))
            page.insert_text(
                (50, 100),
                f"This is a low-contrast synthetic document simulating faint faded carbon copy.\n"
                f"Initial dynamic range is below threshold 120, requiring Superposition enhancement.",
                fontsize=12,
                color=(0.45, 0.45, 0.45)
            )
        else:
            # High contrast: crisp black text on white background (contrast dynamic range 255 >= 120)
            page.insert_text((50, 60), f"Crisp High-Contrast Document #{i}", fontsize=16, color=(0, 0, 0))
            page.insert_text(
                (50, 100),
                f"Standard high-contrast document at 356 DPI.\n"
                f"Dynamic range exceeds 120, directly routed to OCR without requiring superposition.",
                fontsize=12,
                color=(0, 0, 0)
            )

        doc.save(file_path)
        doc.close()

        file_manifest.append({
            "id": i,
            "filename": filename,
            "path": file_path,
            "is_low_contrast_target": is_low_contrast,
            "file_size_bytes": os.path.getsize(file_path)
        })

    return file_manifest


def baseline_extract_single(pdf_path: str) -> Dict[str, Any]:
    """Baseline text extraction: reads raw PDF bytes and extracts text via PyMuPDF stream."""
    t0 = time.perf_counter()
    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    text = ""
    with fitz.open(stream=pdf_bytes, filetype="pdf") as doc:
        for page in doc:
            text += page.get_text()

    dur_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "duration_ms": dur_ms,
        "text_length": len(text),
        "status": "success"
    }


def preprocessed_extract_single(pdf_path: str, output_base_dir: str, doc_id: int) -> Dict[str, Any]:
    """Preprocessed extraction: 356 DPI rendering + blur/contrast check + superposition model + page storage."""
    pipeline = DocumentPreprocessorPipeline(output_base_dir=output_base_dir)
    t0 = time.perf_counter()
    with open(pdf_path, "rb") as f:
        pdf_bytes = f.read()

    result = pipeline.process_pdf(
        pdf_source=pdf_bytes,
        document_id=f"doc_{doc_id:02d}"
    )
    dur_ms = round((time.perf_counter() - t0) * 1000, 2)
    return {
        "duration_ms": dur_ms,
        "total_pages": result.total_pages,
        "average_contrast": result.average_contrast,
        "average_blur": result.average_blur_score,
        "enhancement_applied": result.enhancement_count > 0,
        "text_length": len(result.extracted_text),
        "saved_images": [p.image_path for p in result.pages],
        "saved_texts": [p.text_path for p in result.pages],
        "status": "success"
    }


def run_benchmark(corpus: List[Dict[str, Any]], max_workers: int = 4) -> Dict[str, Any]:
    """Executes both baseline and preprocessed benchmarks over the 10 files."""
    output_storage = os.path.join(current_dir, "results", "benchmark_storage")
    os.makedirs(output_storage, exist_ok=True)

    print("=====================================================================")
    print("      CLOUDDOC PREPROCESSING BENCHMARK (10 FILES WORKLOAD)          ")
    print("=====================================================================")
    print(f"Corpus Size: {len(corpus)} PDF files")
    print(f"Concurrent Worker Threads: {max_workers}")
    print(f"Target Performance Goal: Complete 10 files in < 6.00 seconds")
    print("---------------------------------------------------------------------\n")

    # 1. Run Baseline (Without Preprocessing)
    print("[1/2] Running Baseline Benchmark (Without Preprocessing)...")
    baseline_t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        baseline_futures = [
            executor.submit(baseline_extract_single, item["path"])
            for item in corpus
        ]
        baseline_results = [f.result() for f in baseline_futures]
    baseline_total_duration_s = round(time.perf_counter() - baseline_t_start, 4)
    baseline_durations_ms = [r["duration_ms"] for r in baseline_results]

    print(f"      -> Baseline Finished in {baseline_total_duration_s:.3f} s "
          f"(Median: {statistics.median(baseline_durations_ms):.2f} ms)\n")

    # 2. Run Preprocessing Pipeline (356 DPI + Quality + Superposition + Artifact Storage)
    print("[2/2] Running Preprocessed Benchmark (356 DPI + Contrast/Blur + Superposition + Storage)...")
    pipe_t_start = time.perf_counter()
    with ThreadPoolExecutor(max_workers=max_workers) as executor:
        pipe_futures = [
            executor.submit(preprocessed_extract_single, item["path"], output_storage, item["id"])
            for item in corpus
        ]
        pipe_results = [f.result() for f in pipe_futures]
    pipe_total_duration_s = round(time.perf_counter() - pipe_t_start, 4)
    pipe_durations_ms = [r["duration_ms"] for r in pipe_results]

    enhancement_count = sum(1 for r in pipe_results if r["enhancement_applied"])
    total_images_saved = sum(len(r["saved_images"]) for r in pipe_results)
    total_texts_saved = sum(len(r["saved_texts"]) for r in pipe_results)

    goal_met = pipe_total_duration_s < 6.0

    print(f"      -> Preprocessed Finished in {pipe_total_duration_s:.3f} s "
          f"(Median: {statistics.median(pipe_durations_ms):.2f} ms)")
    print(f"      -> Enhancements Triggered: {enhancement_count}/{len(corpus)} files")
    print(f"      -> Saved Artifacts: {total_images_saved} images (.jpg), {total_texts_saved} text files (.jpg.txt)")
    print(f"      -> Target < 6.00s Met: {'[PASS] YES' if goal_met else '[FAIL] NO'}\n")

    summary = {
        "workload": {
            "total_files": len(corpus),
            "max_concurrency": max_workers,
            "target_sla_seconds": 6.0,
            "target_met": goal_met
        },
        "baseline_without_preprocessing": {
            "total_batch_duration_seconds": baseline_total_duration_s,
            "throughput_docs_per_sec": round(len(corpus) / baseline_total_duration_s, 2),
            "latency_ms": {
                "min": min(baseline_durations_ms),
                "median": round(statistics.median(baseline_durations_ms), 2),
                "p95": round(sorted(baseline_durations_ms)[min(int(0.95 * len(baseline_durations_ms)), len(baseline_durations_ms) - 1)], 2),
                "max": max(baseline_durations_ms)
            }
        },
        "with_356_dpi_preprocessing_and_superposition": {
            "total_batch_duration_seconds": pipe_total_duration_s,
            "throughput_docs_per_sec": round(len(corpus) / pipe_total_duration_s, 2),
            "superposition_enhancements_applied": enhancement_count,
            "artifacts_generated": {
                "jpg_images": total_images_saved,
                "jpg_txt_files": total_texts_saved
            },
            "latency_ms": {
                "min": min(pipe_durations_ms),
                "median": round(statistics.median(pipe_durations_ms), 2),
                "p95": round(sorted(pipe_durations_ms)[min(int(0.95 * len(pipe_durations_ms)), len(pipe_durations_ms) - 1)], 2),
                "max": max(pipe_durations_ms)
            }
        }
    }

    # Save summary report to JSON
    json_path = os.path.join(current_dir, "results", "preprocessing_benchmark_summary.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(summary, f, indent=2)

    return summary


if __name__ == "__main__":
    workload_dir = os.path.join(current_dir, "workload", "benchmark_10_files")
    corpus = create_test_pdf_corpus(workload_dir, count=10)
    workers = min(8, max(4, os.cpu_count() or 4))
    summary = run_benchmark(corpus, max_workers=workers)
    print("Benchmark JSON Report saved to benchmark/results/preprocessing_benchmark_summary.json")
