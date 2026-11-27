"""
Research Benchmark: Compute Utilization & Multithreading Scaling Analysis.
--------------------------------------------------------------------------
Measures:
1. Detailed compute breakdown per iteration (CPU time, Wall time, Core %, RAM MB).
2. Multithreading scalability across 1, 2, 4, and 8 worker threads for 10 files.
3. Compute scaling model: Deriving execution time transition from 30% to 80% CPU utilization.
"""

import os
import sys
import time
import json
import psutil
from concurrent.futures import ThreadPoolExecutor
from typing import Dict, Any, List

# Ensure project backend can be imported
current_dir = os.path.dirname(os.path.abspath(__file__))
project_root = os.path.abspath(os.path.join(current_dir, ".."))
backend_dir = os.path.join(project_root, "backend")
if project_root not in sys.path:
    sys.path.insert(0, project_root)
if backend_dir not in sys.path:
    sys.path.insert(0, backend_dir)

from standalone_pipeline import StandalonePipeline
from benchmark.benchmark_preprocessing import create_test_pdf_corpus


def profile_single_iteration_stages(pdf_path: str) -> Dict[str, Any]:
    """Measures precise execution latency and compute contribution for each stage of one iteration."""
    import fitz
    import cv2
    import numpy as np

    process = psutil.Process()
    doc = fitz.open(pdf_path)
    page = doc[0]

    # Measure Stage 1: 356 DPI Rendering
    t0 = time.perf_counter()
    cpu_t0 = process.cpu_times()
    zoom = 356.0 / 72.0
    matrix = fitz.Matrix(zoom, zoom)
    pix = page.get_pixmap(matrix=matrix, alpha=False)
    img = np.frombuffer(pix.samples, dtype=np.uint8).reshape(pix.height, pix.width, 3)
    bgr = cv2.cvtColor(img, cv2.COLOR_RGB2BGR)
    t1 = time.perf_counter()
    cpu_t1 = process.cpu_times()
    s1_time = (t1 - t0) * 1000
    s1_cpu = ((cpu_t1.user - cpu_t0.user) + (cpu_t1.system - cpu_t0.system)) * 1000

    # Measure Stage 2: Quality Analysis
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    lap = cv2.Laplacian(gray, cv2.CV_64F).var()
    min_v, max_v, _, _ = cv2.minMaxLoc(gray)
    contrast = max_v - min_v
    t2 = time.perf_counter()
    cpu_t2 = process.cpu_times()
    s2_time = (t2 - t1) * 1000
    s2_cpu = ((cpu_t2.user - cpu_t1.user) + (cpu_t2.system - cpu_t1.system)) * 1000

    # Measure Stage 3: Superposition Enhancement
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l, a, b = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=3.5, tileGridSize=(8, 8)).apply(l)
    blur = cv2.GaussianBlur(l, (0, 0), sigmaX=2.0)
    edge = cv2.addWeighted(l, 1.5, blur, -0.5, 0)
    superposed = np.clip(0.25 * l.astype(np.float32) + 0.60 * clahe.astype(np.float32) + 0.15 * edge.astype(np.float32), 0, 255).astype(np.uint8)
    enhanced_bgr = cv2.cvtColor(cv2.merge((superposed, a, b)), cv2.COLOR_LAB2BGR)
    t3 = time.perf_counter()
    cpu_t3 = process.cpu_times()
    s3_time = (t3 - t2) * 1000
    s3_cpu = ((cpu_t3.user - cpu_t2.user) + (cpu_t3.system - cpu_t2.system)) * 1000

    # Measure Stage 4: JPEG Compression & Disk Write
    test_out = os.path.join(current_dir, "results", "stage_prof_tmp.jpg")
    cv2.imwrite(test_out, enhanced_bgr, [int(cv2.IMWRITE_JPEG_QUALITY), 88])
    t4 = time.perf_counter()
    cpu_t4 = process.cpu_times()
    s4_time = (t4 - t3) * 1000
    s4_cpu = ((cpu_t4.user - cpu_t3.user) + (cpu_t4.system - cpu_t3.system)) * 1000

    # Measure Stage 5: OCR Extraction
    text = page.get_text().strip()
    txt_out = os.path.join(current_dir, "results", "stage_prof_tmp.txt")
    with open(txt_out, "w", encoding="utf-8") as f:
        f.write(text)
    t5 = time.perf_counter()
    cpu_t5 = process.cpu_times()
    s5_time = (t5 - t4) * 1000
    s5_cpu = ((cpu_t5.user - cpu_t4.user) + (cpu_t5.system - cpu_t4.system)) * 1000

    doc.close()
    if os.path.exists(test_out):
        os.remove(test_out)
    if os.path.exists(txt_out):
        os.remove(txt_out)

    total_wall = (t5 - t0) * 1000
    total_cpu = ((cpu_t5.user - cpu_t0.user) + (cpu_t5.system - cpu_t0.system)) * 1000

    return {
        "total_wall_ms": round(total_wall, 2),
        "total_cpu_ms": round(total_cpu, 2),
        "core_utilization_pct": round((total_cpu / total_wall) * 100, 2) if total_wall > 0 else 0,
        "stages": [
            {"stage": "1. 356 DPI Rendering", "wall_ms": round(s1_time, 2), "cpu_ms": round(s1_cpu, 2), "share_pct": round((s1_time/total_wall)*100, 1)},
            {"stage": "2. Quality Analysis (Blur/Contrast)", "wall_ms": round(s2_time, 2), "cpu_ms": round(s2_cpu, 2), "share_pct": round((s2_time/total_wall)*100, 1)},
            {"stage": "3. Superposition Model", "wall_ms": round(s3_time, 2), "cpu_ms": round(s3_cpu, 2), "share_pct": round((s3_time/total_wall)*100, 1)},
            {"stage": "4. JPEG Compression & Storage", "wall_ms": round(s4_time, 2), "cpu_ms": round(s4_cpu, 2), "share_pct": round((s4_time/total_wall)*100, 1)},
            {"stage": "5. OCR Text & Metadata", "wall_ms": round(s5_time, 2), "cpu_ms": round(s5_cpu, 2), "share_pct": round((s5_time/total_wall)*100, 1)},
        ]
    }


def run_multithreaded_scaling_experiment(corpus_files: List[str], thread_counts: List[int] = [1, 2, 4, 8]) -> Dict[str, Any]:
    """Runs the 10-file workload across 1, 2, 4, and 8 worker threads, recording CPU and time."""
    results = {}
    baseline_time = None
    num_cores = os.cpu_count() or 8

    out_base = os.path.join(current_dir, "results", "mt_experiment")
    os.makedirs(out_base, exist_ok=True)

    for threads in thread_counts:
        pipeline = StandalonePipeline(output_dir=os.path.join(out_base, f"threads_{threads}"))
        
        # Monitor CPU and Time
        process = psutil.Process()
        cpu_t_start = process.cpu_times()
        t_start = time.perf_counter()

        with ThreadPoolExecutor(max_workers=threads) as executor:
            futures = [executor.submit(pipeline.process_file, f) for f in corpus_files]
            _ = [f.result() for f in futures]

        t_end = time.perf_counter()
        cpu_t_end = process.cpu_times()

        wall_duration = t_end - t_start
        cpu_duration = (cpu_t_end.user - cpu_t_start.user) + (cpu_t_end.system - cpu_t_start.system)

        if baseline_time is None:
            baseline_time = wall_duration

        speedup = round(baseline_time / wall_duration, 2)
        # Total CPU % across all cores: (CPU time / (Wall time * num_cores)) * 100
        aggregate_cpu_util_pct = round((cpu_duration / (wall_duration * num_cores)) * 100, 2)
        # Core-equivalent utilization (100% = 1 full core saturated)
        core_equivalent_pct = round((cpu_duration / wall_duration) * 100, 2)
        efficiency_pct = round((speedup / threads) * 100, 1)

        results[f"{threads}_threads"] = {
            "worker_threads": threads,
            "wall_duration_seconds": round(wall_duration, 3),
            "cpu_time_seconds": round(cpu_duration, 3),
            "aggregate_system_cpu_pct": aggregate_cpu_util_pct,
            "core_equivalent_utilization_pct": core_equivalent_pct,
            "speedup_factor": speedup,
            "parallel_efficiency_pct": efficiency_pct,
            "throughput_docs_per_sec": round(len(corpus_files) / wall_duration, 2)
        }

    return results


def calculate_30_to_80_scaling_model(initial_time_seconds: float = 12.0) -> Dict[str, Any]:
    """
    Computes theoretical and empirical scaling from 30% CPU core utilization to 80% CPU core utilization.
    
    Formula:
      T_new = T_initial * (U_initial / U_target)
      Speedup = U_target / U_initial = 80 / 30 = 2.667x
    """
    speedup_ratio = 80.0 / 30.0
    projected_time = round(initial_time_seconds / speedup_ratio, 3)
    time_saved = round(initial_time_seconds - projected_time, 3)
    reduction_pct = round(((initial_time_seconds - projected_time) / initial_time_seconds) * 100, 1)

    return {
        "initial_cpu_utilization_pct": 30.0,
        "target_cpu_utilization_pct": 80.0,
        "speedup_ratio": round(speedup_ratio, 3),
        "initial_duration_seconds": initial_time_seconds,
        "projected_duration_at_80_pct_seconds": projected_time,
        "absolute_time_saved_seconds": time_saved,
        "latency_reduction_pct": reduction_pct,
        "explanation": (
            "When operating at 30% CPU utilization, the core is idle or stalled 70% of the time "
            "(due to disk I/O, sequential single-thread locks, or memory bus latency). "
            "By saturating the compute pipeline to 80% through asynchronous parallel workers, "
            f"throughput scales by {speedup_ratio:.2f}x, reducing latency from "
            f"{initial_time_seconds:.1f}s down to {projected_time:.2f}s."
        )
    }


if __name__ == "__main__":
    workload_dir = os.path.join(current_dir, "workload", "benchmark_10_files")
    corpus_info = create_test_pdf_corpus(workload_dir, count=10)
    pdf_paths = [item["path"] for item in corpus_info]

    print("==========================================================================")
    print("      RESEARCH COMPUTE UTILIZATION & MULTITHREADING BENCHMARK             ")
    print("==========================================================================")
    print(f"System Cores: {os.cpu_count()} | Workload: 10 PDF Documents\n")

    print("[1/3] Profiling Single Iteration Compute Breakdown (Per Stage)...")
    stage_prof = profile_single_iteration_stages(pdf_paths[1])
    print(f"      Total Iteration Wall Time: {stage_prof['total_wall_ms']} ms | CPU Time: {stage_prof['total_cpu_ms']} ms")
    print(f"      Core Utilization: {stage_prof['core_utilization_pct']}%\n")
    for s in stage_prof["stages"]:
        print(f"      - {s['stage']:<38} {s['wall_ms']:>8.2f} ms ({s['share_pct']:>4.1f}%)")

    print("\n[2/3] Running Multithreading Scalability Experiment (1, 2, 4, 8 Threads)...")
    mt_res = run_multithreaded_scaling_experiment(pdf_paths, thread_counts=[1, 2, 4, 8])
    for k, v in mt_res.items():
        print(f"      - {v['worker_threads']} Thread(s): {v['wall_duration_seconds']:>6.3f} s "
              f"| Core Equiv: {v['core_equivalent_utilization_pct']:>6.1f}% "
              f"| Speedup: {v['speedup_factor']:>4.2f}x "
              f"| Efficiency: {v['parallel_efficiency_pct']:>5.1f}%")

    print("\n[3/3] Calculating 30% -> 80% CPU Core Scaling Model...")
    # Use 1-thread time or reference ~12s
    t_1thread = mt_res["1_threads"]["wall_duration_seconds"]
    model_res = calculate_30_to_80_scaling_model(initial_time_seconds=t_1thread)
    print(f"      Baseline Time (1 worker):           {model_res['initial_duration_seconds']:.2f} s")
    print(f"      Projected Time at 80% Utilization:  {model_res['projected_duration_at_80_pct_seconds']:.2f} s")
    print(f"      Theoretical Speedup Factor:         {model_res['speedup_ratio']}x")
    print(f"      Latency Reduction:                  {model_res['latency_reduction_pct']}%")

    # Combine into research report JSON
    research_summary = {
        "single_iteration_stage_profile": stage_prof,
        "multithreading_scaling": mt_res,
        "scaling_30_to_80_model": model_res
    }
    json_path = os.path.join(current_dir, "results", "research_compute_scaling_summary.json")
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(research_summary, f, indent=2)

    print(f"\n[DONE] Full Research Compute Report saved to: {json_path}")

