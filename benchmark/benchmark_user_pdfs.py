"""Run a real-PaddleOCR, same-workload concurrency benchmark inside clouddoc.

Run from repository root:
  python benchmark/benchmark_user_pdfs.py --input benchmark/workload/my_10_pdfs
"""
import argparse
import csv
import json
import os
import statistics
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from app.processing import DocumentPreprocessorPipeline, OCRProcessor

_thread_local = threading.local()


def get_worker_ocr():
    """Retrieve or initialize a thread-local OCRProcessor.
    
    PaddleOCR contains stateful C++ prediction handles that are not thread-safe
    for concurrent inference on the same instance. Thread-local instances guarantee
    thread isolation while avoiding reinitialization on every document.
    """
    if not hasattr(_thread_local, "ocr_engine"):
        _thread_local.ocr_engine = OCRProcessor()
    return _thread_local.ocr_engine


def process_one(
    path: Path,
    output_dir: Path,
    reuse_model: bool = True,
    ocr_max_side: int | None = None,
    max_pages: int | None = None,
    shared_engine: OCRProcessor | None = None
):
    t0 = time.perf_counter()
    if not reuse_model:
        engine = OCRProcessor()
    elif shared_engine is not None:
        engine = shared_engine
    else:
        engine = get_worker_ocr()

    pipeline = DocumentPreprocessorPipeline(
        output_base_dir=str(output_dir),
        enable_ocr=True,
        ocr_engine=engine,
        ocr_max_side=ocr_max_side
    )
    if pipeline.ocr_engine is None or pipeline.ocr_engine.engine_type != "paddleocr":
        raise RuntimeError("Real PaddleOCR is required for this benchmark")
    result = pipeline.process_pdf(
        pdf_source=str(path),
        document_id=path.stem,
        max_pages=max_pages
    )
    if result.ocr_engine != "paddleocr":
        raise RuntimeError("OCR fallback detected")
    if not result.pages:
        raise RuntimeError(f"No pages from {path.name}")
    for page in result.pages:
        if not Path(page.image_path).is_file() or not Path(page.text_path).is_file():
            raise RuntimeError(f"Missing JPG or TXT artifact from {path.name}")
    return {
        "file": path.name,
        "pages": result.total_pages,
        "enhanced_pages": result.enhancement_count,
        "seconds": round(time.perf_counter() - t0, 4),
        "text_characters": len(result.extracted_text),
        "engine": result.ocr_engine,
        "output": result.output_directory,
    }


def run_once(
    paths,
    workers: int,
    output_dir: Path,
    reuse_model: bool = True,
    ocr_max_side: int | None = None,
    max_pages: int | None = None
):
    start = time.perf_counter()
    if workers == 1:
        shared_engine = OCRProcessor() if reuse_model else None
        details = [
            process_one(
                p, output_dir,
                reuse_model=reuse_model,
                ocr_max_side=ocr_max_side,
                max_pages=max_pages,
                shared_engine=shared_engine
            )
            for p in paths
        ]
    else:
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = {
                pool.submit(
                    process_one,
                    p, output_dir,
                    reuse_model=reuse_model,
                    ocr_max_side=ocr_max_side,
                    max_pages=max_pages,
                    shared_engine=None
                ): p
                for p in paths
            }
            details = [future.result() for future in as_completed(futures)]
    elapsed = time.perf_counter() - start
    return elapsed, sorted(details, key=lambda item: item["file"])


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--input", required=True, help="Folder with exactly 10 user PDFs")
    parser.add_argument("--output", default="benchmark/results/my_10_pdfs")
    parser.add_argument("--workers", default="1,2", help="Comma-separated workers; e.g. 1,2")
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--warmup", action="store_true", help="Warm up on the first PDF before benchmark")
    parser.add_argument("--no-reuse-model", dest="reuse_model", action="store_false", help="Disable model reuse (instantiate fresh OCR per PDF)")
    parser.set_defaults(reuse_model=True)
    parser.add_argument("--ocr-max-side", type=int, default=1280, help="Max dimension for OCR inference (preserves original 356 DPI saved image). Pass 0 to disable resizing.")
    parser.add_argument("--max-pages-per-doc", type=int, default=None, help="Cap pages per PDF for fast benchmark runs")
    args = parser.parse_args()

    ocr_max_side = args.ocr_max_side if args.ocr_max_side and args.ocr_max_side > 0 else None

    paths = sorted(Path(args.input).resolve().glob("*.pdf"))
    if len(paths) != 10:
        parser.error(f"Expected exactly 10 PDFs; found {len(paths)} in {args.input}")
    workers_list = [int(s.strip()) for s in args.workers.split(",")]
    if not workers_list or any(w < 1 for w in workers_list) or args.repeats < 1:
        parser.error("Worker counts and repeats must be positive")
    out = Path(args.output).resolve()
    out.mkdir(parents=True, exist_ok=True)

    if args.warmup:
        print("Warmup: processing one PDF using the real OCR engine")
        process_one(paths[0], out / "warmup", reuse_model=args.reuse_model, ocr_max_side=ocr_max_side, max_pages=1)

    rows = []
    for workers in workers_list:
        durations = []
        print(f"\nRunning {workers} worker(s), {args.repeats} repetition(s) (reuse_model={args.reuse_model}, ocr_max_side={ocr_max_side})")
        for trial in range(1, args.repeats + 1):
            trial_dir = out / f"workers_{workers}" / f"trial_{trial}"
            elapsed, detail = run_once(
                paths, workers, trial_dir,
                reuse_model=args.reuse_model,
                ocr_max_side=ocr_max_side,
                max_pages=args.max_pages_per_doc
            )
            durations.append(elapsed)
            manifest = {
                "workers": workers,
                "trial": trial,
                "elapsed_s": elapsed,
                "reuse_model": args.reuse_model,
                "ocr_max_side": ocr_max_side,
                "files": detail
            }
            trial_dir.mkdir(parents=True, exist_ok=True)
            (trial_dir / "manifest.json").write_text(json.dumps(manifest, indent=2), encoding="utf-8")
            print(f"  Trial {trial}: {elapsed:.2f}s, {sum(d['pages'] for d in detail)} pages, "
                  f"{sum(d['enhanced_pages'] for d in detail)} enhanced")
        row = {
            "workers": workers,
            "median_batch_seconds": round(statistics.median(durations), 3),
            "min_batch_seconds": round(min(durations), 3),
            "max_batch_seconds": round(max(durations), 3),
            "median_pdfs_per_sec": round(len(paths) / statistics.median(durations), 3),
            "under_6_seconds": statistics.median(durations) < 6.0
        }
        rows.append(row)
        print("  Median:", row["median_batch_seconds"], "seconds")

    with (out / "comparison.csv").open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)
    (out / "comparison.json").write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print("\nSaved:", out / "comparison.csv")
    print("Note: local PDF-to-OCR benchmark. HTTP upload time and external S3/SQS are excluded.")


if __name__ == "__main__":
    main()
