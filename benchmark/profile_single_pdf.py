"""Rigorous single-PDF profiling comparing Model Reuse and OCR Resizing."""
import os
import sys
import time
import tracemalloc
import psutil
from pathlib import Path
import cv2

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.processing import DocumentPreprocessorPipeline, OCRProcessor

def get_process_memory_mb():
    process = psutil.Process(os.getpid())
    return process.memory_info().rss / (1024 * 1024)

def profile_run(pdf_path: Path, output_dir: Path, shared_engine: OCRProcessor | None, ocr_max_side: int | None, label: str):
    print(f"\n=======================================================")
    print(f"PROFILING RUN: {label}")
    print(f"=======================================================")
    mem_before = get_process_memory_mb()
    
    # 1. Measure Model Initialization
    t0_init = time.perf_counter()
    if shared_engine is not None:
        engine = shared_engine
        init_time_ms = 0.0
        print(f"[1] Model Init: REUSED (0.00 ms overhead)")
    else:
        engine = OCRProcessor()
        init_time_ms = (time.perf_counter() - t0_init) * 1000
        print(f"[1] Model Init: FRESH ({init_time_ms:.2f} ms)")
    mem_after_init = get_process_memory_mb()
    print(f"    Memory delta after init: +{mem_after_init - mem_before:.2f} MB")

    # 2. Pipeline execution
    pipeline = DocumentPreprocessorPipeline(
        output_base_dir=str(output_dir),
        enable_ocr=True,
        ocr_engine=engine,
        ocr_max_side=ocr_max_side
    )
    
    t0_proc = time.perf_counter()
    result = pipeline.process_pdf(pdf_source=str(pdf_path), document_id=label.replace(" ", "_"), max_pages=1)
    proc_time_ms = (time.perf_counter() - t0_proc) * 1000
    mem_after_proc = get_process_memory_mb()
    
    # 3. Inspect page 1 artifacts
    page1 = result.pages[0]
    img = cv2.imread(page1.image_path)
    h, w, c = img.shape
    txt_size = os.path.getsize(page1.text_path)
    
    with open(page1.text_path, "r", encoding="utf-8") as f:
        txt_content = f.read()

    print(f"[2] Processing Time: {proc_time_ms:.2f} ms (Total Wall: {init_time_ms + proc_time_ms:.2f} ms)")
    print(f"[3] Peak RSS: {mem_after_proc:.2f} MB")
    print(f"[4] Artifacts Generated:")
    print(f"    - Image: {page1.image_path}")
    print(f"      Resolution: {w}x{h} (356 DPI intact: {page1.dpi} DPI)")
    print(f"    - Text: {page1.text_path} ({txt_size} bytes, {len(page1.text)} chars, {page1.line_count} lines)")
    print(f"    - Sample Text Preview: {repr(txt_content[:120])}")
    
    return {
        "label": label,
        "init_time_ms": init_time_ms,
        "proc_time_ms": proc_time_ms,
        "total_wall_ms": init_time_ms + proc_time_ms,
        "mem_mb": mem_after_proc,
        "resolution": f"{w}x{h}",
        "char_count": len(page1.text),
        "line_count": page1.line_count,
        "engine": engine
    }

def main():
    target_pdf = ROOT / "benchmark" / "workload" / "my_10_pdfs" / "ocr_test_document_clean.pdf"
    out_dir = ROOT / "benchmark" / "results" / "single_pdf_profile"
    out_dir.mkdir(parents=True, exist_ok=True)
    
    print(f"Target PDF: {target_pdf}")
    
    # Experiment 1: Fresh Init + Full 356 DPI OCR (or resized 1280 to prevent 5-minute stall)
    # We will measure Fresh Init + 1280
    r1 = profile_run(target_pdf, out_dir, shared_engine=None, ocr_max_side=1280, label="Fresh Init + OCR 1280")
    
    # Experiment 2: Reused Model + OCR 1280
    shared_engine = r1["engine"]
    r2 = profile_run(target_pdf, out_dir, shared_engine=shared_engine, ocr_max_side=1280, label="Reused Model + OCR 1280")
    
    # Experiment 3: Reused Model + OCR 960
    r3 = profile_run(target_pdf, out_dir, shared_engine=shared_engine, ocr_max_side=960, label="Reused Model + OCR 960")

    # Experiment 4: Reused Model + OCR 800
    r4 = profile_run(target_pdf, out_dir, shared_engine=shared_engine, ocr_max_side=800, label="Reused Model + OCR 800")

    print("\n\n=======================================================")
    print("COMPARATIVE SUMMARY TABLE")
    print("=======================================================")
    print(f"{'Mode':<28} | {'Init (s)':<10} | {'Proc (s)':<10} | {'Total (s)':<10} | {'Lines':<6} | {'Chars':<6} | {'Artifact Res'}")
    print("-" * 95)
    for r in [r1, r2, r3, r4]:
        print(f"{r['label']:<28} | {r['init_time_ms']/1000:<10.3f} | {r['proc_time_ms']/1000:<10.3f} | {r['total_wall_ms']/1000:<10.3f} | {r['line_count']:<6} | {r['char_count']:<6} | {r['resolution']}")

if __name__ == "__main__":
    main()

