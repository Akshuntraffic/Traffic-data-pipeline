from __future__ import annotations

import csv
import math
import sqlite3
import statistics
from pathlib import Path

"""
Traffic Operations, Fault Detection & Signalized Delay Analysis (HCM-Style).

Follows Highway Capacity Manual (HCM) signalized-intersection control delay
approximations (uniform delay d1 + incremental/overflow delay d2) while reading
per-detector cycle lengths from SQLite and validating detector data quality.

Model Assumptions:
- Cycle length (C): Read per detector from database (e.g., 90.0 s or 100.0 s)
- Peak Hour Factor (PHF): 0.92 (peak flow rate v_flow = hourly_volume / PHF)
- Incremental delay parameter (k): 0.5
- Upstream filtering adjustment factor (I): 1.0
- Analysis period (T): 0.25 hours (15-minute peak evaluation window)
"""

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = DATA_DIR / "traffic_counts.db"
SUMMARY_CSV_PATH = DATA_DIR / "analysis_summary.csv"
HOURLY_CHART_PATH = DATA_DIR / "hourly_profile_per_detector.png"
VC_CHART_PATH = DATA_DIR / "vc_per_approach.png"

PHF = 0.92
INCREMENTAL_K = 0.5
UPSTREAM_I = 1.0
ANALYSIS_PERIOD_HR = 0.25

# Peak hours defined for zero-volume fault checks: AM (07:00-09:59) and PM (16:00-19:59)
PEAK_HOURS = {7, 8, 9, 16, 17, 18, 19}


def los_from_delay(delay_sec: float) -> str:
    """Map control delay (sec/veh) to HCM signalized Level of Service (LOS A-F)."""
    if delay_sec <= 10.0:
        return "A"
    if delay_sec <= 20.0:
        return "B"
    if delay_sec <= 35.0:
        return "C"
    if delay_sec <= 55.0:
        return "D"
    if delay_sec <= 80.0:
        return "E"
    return "F"


def estimate_delay_sec(
    volume_vph: float | None,
    capacity_vph: float,
    g_c_ratio: float,
    cycle_sec: float = 90.0,
    phf: float = PHF,
) -> tuple[float | None, float | None]:
    """
    Estimate degree of saturation (v/c) and HCM-style control delay (sec/veh).

    Returns (None, None) if volume is missing (None) or capacity/cycle/PHF is non-positive.
    """
    if volume_vph is None or capacity_vph <= 0 or cycle_sec <= 0 or phf <= 0:
        return None, None

    # Convert hourly volume to peak flow rate before computing v/c and delay.
    flow_rate_vph = float(volume_vph) / phf
    x = flow_rate_vph / float(capacity_vph)

    # Uniform delay d1 (sec/veh)
    x_u = min(x, 1.0)
    d1 = (0.5 * cycle_sec * (1.0 - g_c_ratio) ** 2) / max(1.0 - x_u * g_c_ratio, 0.05)

    # Incremental / overflow delay d2 (sec/veh): d2 = 900 * T * term
    t_hr = ANALYSIS_PERIOD_HR
    k_val = INCREMENTAL_K
    i_val = UPSTREAM_I
    term = max(
        0.0,
        (x - 1.0) + math.sqrt((x - 1.0) ** 2 + (8.0 * k_val * i_val * x) / (float(capacity_vph) * t_hr)),
    )
    d2 = 900.0 * t_hr * term

    return x, d1 + d2


def detect_faults(rows: list[dict]) -> set[tuple[str, int, str]]:
    """
    Detect interval faults per detector:
    - missing_null: volume_15m is NULL
    - stuck_zero: volume_15m == 0 during peak hours
    - flatline: >= 4 consecutive identical non-zero counts
    - spike: count exceeds 2.5x local rolling median (window of +/- 4 intervals) and > 150 veh/15m
    """
    flagged: set[tuple[str, int, str]] = set()
    by_det: dict[str, list[dict]] = {}
    for r in rows:
        by_det.setdefault(r["detector_id"], []).append(r)

    for det_id, det_rows in by_det.items():
        det_rows.sort(key=lambda item: item["interval_idx"])
        n = len(det_rows)

        for i, r in enumerate(det_rows):
            idx = r["interval_idx"]
            vol = r["volume_15m"]

            if vol is None:
                flagged.add((det_id, idx, "missing_null"))
                continue

            if vol == 0 and r["hour"] in PEAK_HOURS:
                flagged.add((det_id, idx, "stuck_zero"))

            # Rolling median check around interval i
            lo = max(0, i - 4)
            hi = min(n, i + 5)
            neighbors = [
                det_rows[j]["volume_15m"]
                for j in range(lo, hi)
                if j != i and det_rows[j]["volume_15m"] is not None
            ]
            if len(neighbors) >= 3:
                med = statistics.median(neighbors)
                if vol > 150 and vol > 2.5 * max(med, 1.0):
                    flagged.add((det_id, idx, "spike"))

        # Flatline check: runs of >= 4 identical positive counts
        run_start = 0
        while run_start < n:
            v0 = det_rows[run_start]["volume_15m"]
            if v0 is None or v0 == 0:
                run_start += 1
                continue
            run_end = run_start + 1
            while run_end < n and det_rows[run_end]["volume_15m"] == v0:
                run_end += 1
            if run_end - run_start >= 4:
                for k in range(run_start, run_end):
                    flagged.add((det_id, det_rows[k]["interval_idx"], "flatline"))
            run_start = run_end

    return flagged


def generate_charts(hourly_by_det: dict[str, dict[int, float]], approach_peak_vc: list[tuple[str, float]]) -> None:
    """Save hourly profile and peak v/c charts using matplotlib."""
    try:
        import matplotlib.pyplot as plt
    except ImportError:
        print("Note: matplotlib not installed; skipping chart generation.")
        return

    DATA_DIR.mkdir(parents=True, exist_ok=True)

    # Chart 1: Hourly flow profile per detector
    plt.figure(figsize=(10, 5))
    hours = list(range(24))
    for det_id, hr_map in sorted(hourly_by_det.items()):
        vals = [hr_map.get(h, 0.0) for h in hours]
        plt.plot(hours, vals, marker="o", linewidth=1.8, markersize=4, label=det_id)
    plt.title("Synthetic Hourly Volume Profile by Detector (veh/h)")
    plt.xlabel("Hour of Day")
    plt.ylabel("Hourly Volume (veh/h)")
    plt.xticks(range(0, 24, 2))
    plt.grid(True, alpha=0.3)
    plt.legend()
    plt.tight_layout()
    plt.savefig(HOURLY_CHART_PATH, dpi=150)
    plt.close()

    # Chart 2: Peak v/c ratio per approach
    if approach_peak_vc:
        plt.figure(figsize=(8, 4.5))
        labels = [item[0] for item in approach_peak_vc]
        vcs = [item[1] for item in approach_peak_vc]
        plt.bar(labels, vcs)
        plt.axhline(1.0, linestyle="--", linewidth=1.2, label="Capacity (v/c = 1.0)")
        plt.title("Peak Volume-to-Capacity (v/c) Ratio by Approach")
        plt.xlabel("Approach")
        plt.ylabel("v/c Ratio (PHF Adjusted)")
        plt.xticks(rotation=20, ha="right")
        plt.grid(True, axis="y", alpha=0.3)
        plt.legend()
        plt.tight_layout()
        plt.savefig(VC_CHART_PATH, dpi=150)
        plt.close()


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Database not found at {DB_PATH}. Run generate_data.py first.")

    with sqlite3.connect(DB_PATH) as conn:
        conn.row_factory = sqlite3.Row
        tables = {
            r["name"]
            for r in conn.execute("SELECT name FROM sqlite_master WHERE type='table';").fetchall()
        }
        if "detector_counts" not in tables:
            print("Database has no detector_counts table.")
            return

        raw_rows = [
            dict(r)
            for r in conn.execute(
                """
                SELECT obs_date, hour, interval_idx, interval_start, detector_id,
                       corridor, approach, volume_15m, volume_vph, sat_flow_per_lane,
                       capacity_vph, g_c_ratio, cycle_sec, lanes
                FROM detector_counts
                ORDER BY detector_id, interval_idx;
                """
            ).fetchall()
        ]

        if not raw_rows:
            print("No records found in detector_counts (empty database).")
            return

        truth_rows = (
            conn.execute(
                "SELECT detector_id, interval_idx, fault_type FROM injected_faults;"
            ).fetchall()
            if "injected_faults" in tables
            else []
        )

    # 1. Fault detection & ground-truth evaluation
    detected = detect_faults(raw_rows)
    truth_set = {(r["detector_id"], r["interval_idx"], r["fault_type"]) for r in truth_rows}
    true_positives = detected & truth_set
    false_positives = detected - truth_set

    det_rate = (len(true_positives) / len(truth_set) * 100.0) if truth_set else 0.0
    print("=== FAULT DETECTION SUMMARY ===")
    print(f"  Injected faults (ground truth): {len(truth_set)}")
    print(f"  Detected flags:                 {len(detected)}")
    print(f"  True positives caught:          {len(true_positives)} ({det_rate:.1f}% detection rate)")
    print(f"  False alarms:                   {len(false_positives)}")

    # 2. Aggregate 15-minute records into hourly volumes per detector/approach
    # Only average non-null intervals; if all 4 intervals in an hour are NULL, hour is None.
    grouped_hr: dict[tuple[str, str, str, int, float, float, float], list[float]] = {}
    for r in raw_rows:
        key = (
            r["detector_id"],
            r["corridor"],
            r["approach"],
            r["hour"],
            float(r["capacity_vph"]),
            float(r["g_c_ratio"]),
            float(r["cycle_sec"]),
        )
        grouped_hr.setdefault(key, [])
        if r["volume_15m"] is not None:
            # Convert 15-min count to hourly equivalent (x4)
            grouped_hr[key].append(float(r["volume_15m"]) * 4.0)

    hourly_summary: list[dict] = []
    hourly_by_det: dict[str, dict[int, float]] = {}
    for (det_id, corridor, approach, hr, cap, gc, cyc), vals in grouped_hr.items():
        avg_vph = (sum(vals) / len(vals)) if vals else None
        vc, delay = estimate_delay_sec(avg_vph, cap, gc, cycle_sec=cyc, phf=PHF)
        los = los_from_delay(delay) if delay is not None else "N/A"
        hourly_summary.append(
            {
                "detector_id": det_id,
                "corridor": corridor,
                "approach": approach,
                "hour": hr,
                "volume_vph": round(avg_vph, 1) if avg_vph is not None else None,
                "capacity_vph": cap,
                "cycle_sec": cyc,
                "vc_ratio": round(vc, 2) if vc is not None else None,
                "delay_sec": round(delay, 1) if delay is not None else None,
                "los": los,
            }
        )
        hourly_by_det.setdefault(det_id, {})[hr] = avg_vph if avg_vph is not None else 0.0

    # 3. Separate AM (06-11) and PM (12-21) peak hours per approach
    approaches = sorted({item["approach"] for item in hourly_summary})
    print("\n=== AM & PM PEAK HOURS PER APPROACH (PHF=0.92) ===")
    approach_peak_vc: list[tuple[str, float]] = []
    for app in approaches:
        app_rows = [x for x in hourly_summary if x["approach"] == app and x["volume_vph"] is not None]
        am_rows = [x for x in app_rows if 6 <= x["hour"] <= 11]
        pm_rows = [x for x in app_rows if 12 <= x["hour"] <= 21]

        am_best = max(am_rows, key=lambda x: x["volume_vph"]) if am_rows else None
        pm_best = max(pm_rows, key=lambda x: x["volume_vph"]) if pm_rows else None

        am_str = (
            f"{am_best['hour']:02d}:00 ({am_best['volume_vph']:.0f} veh/h, v/c={am_best['vc_ratio']:.2f}, LOS {am_best['los']})"
            if am_best
            else "N/A"
        )
        pm_str = (
            f"{pm_best['hour']:02d}:00 ({pm_best['volume_vph']:.0f} veh/h, v/c={pm_best['vc_ratio']:.2f}, LOS {pm_best['los']})"
            if pm_best
            else "N/A"
        )
        print(f"  {app:<14} | AM Peak: {am_str} | PM Peak: {pm_str}")

        valid_vcs = [x["vc_ratio"] for x in app_rows if x["vc_ratio"] is not None]
        if valid_vcs:
            approach_peak_vc.append((app, max(valid_vcs)))

    # 4. Per-corridor daily volume, peak hour, and worst v/c
    corridors = sorted({item["corridor"] for item in hourly_summary})
    print("\n=== CORRIDOR SUMMARY (DAILY VOLUME, PEAK HOUR & WORST v/c) ===")
    for corr in corridors:
        c_rows = [x for x in hourly_summary if x["corridor"] == corr and x["volume_vph"] is not None]
        # Sum 15-min volumes for daily total on this corridor
        daily_15m = sum(
            r["volume_15m"]
            for r in raw_rows
            if r["corridor"] == corr and r["volume_15m"] is not None
        )
        hr_totals: dict[int, float] = {}
        for x in c_rows:
            hr_totals[x["hour"]] = hr_totals.get(x["hour"], 0.0) + x["volume_vph"]

        peak_hr, peak_hr_vol = max(hr_totals.items(), key=lambda kv: kv[1]) if hr_totals else (0, 0.0)
        worst_vc = max((x["vc_ratio"] for x in c_rows if x["vc_ratio"] is not None), default=0.0)
        print(
            f"  {corr:<22} | Daily Vol={daily_15m:,} veh/day | "
            f"Peak Hour={peak_hr:02d}:00 ({peak_hr_vol:,.0f} veh/h) | Worst v/c={worst_vc:.2f}"
        )

    # 5. Save summary CSV and charts
    with SUMMARY_CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(
            f,
            fieldnames=[
                "detector_id",
                "corridor",
                "approach",
                "hour",
                "volume_vph",
                "capacity_vph",
                "cycle_sec",
                "vc_ratio",
                "delay_sec",
                "los",
            ],
        )
        writer.writeheader()
        writer.writerows(hourly_summary)

    generate_charts(hourly_by_det, approach_peak_vc)
    print(f"\nSaved summary CSV to {SUMMARY_CSV_PATH} and charts to {DATA_DIR}")


if __name__ == "__main__":
    main()
