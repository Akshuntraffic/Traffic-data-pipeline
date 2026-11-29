from __future__ import annotations

import math
import sqlite3
from pathlib import Path

DB_PATH = Path(__file__).resolve().parent / "data" / "traffic_counts.db"
CYCLE_SEC = 90.0
ANALYSIS_PERIOD_HR = 0.25  # 15-minute peak evaluation window


def estimate_delay_sec(volume_vph: int, capacity_vph: int, g_c_ratio: float) -> tuple[float, float]:
    """Return (degree_of_saturation, control_delay_sec_per_veh)."""
    x = volume_vph / capacity_vph
    c_len = CYCLE_SEC
    g_eff = g_c_ratio * c_len

    # Uniform delay d1 (sec/veh), capped cleanly near saturation
    x_u = min(x, 1.0)
    d1 = (0.5 * c_len * (1.0 - g_c_ratio) ** 2) / max(1.0 - x_u * g_c_ratio, 0.05)

    # Incremental / overflow delay d2 (sec/veh) for T = 0.25 h, k = 0.5, I = 1.0
    t_hr = ANALYSIS_PERIOD_HR
    term = max(0.0, (x - 1.0) + math.sqrt((x - 1.0) ** 2 + (8.0 * 0.5 * x) / (capacity_vph * t_hr)))
    d2 = 900.0 * t_hr * 0.5 * term

    return x, d1 + d2


def main() -> None:
    if not DB_PATH.exists():
        raise FileNotFoundError(f"Database not found at {DB_PATH}. Run generate_data.py first.")

    with sqlite3.connect(DB_PATH) as conn:
        hourly_totals = conn.execute(
            """
            SELECT hour, time_window, SUM(volume_vph) AS total_vph, AVG(volume_vph) AS avg_det_vph
            FROM detector_counts
            GROUP BY hour, time_window
            ORDER BY total_vph DESC;
            """
        ).fetchall()

        corridor_trends = conn.execute(
            """
            SELECT
                corridor,
                MIN(volume_vph) AS min_vph,
                ROUND(AVG(volume_vph), 1) AS mean_vph,
                MAX(volume_vph) AS max_vph
            FROM detector_counts
            GROUP BY corridor
            ORDER BY max_vph DESC;
            """
        ).fetchall()

        peak_hour = hourly_totals[0][0]
        peak_rows = conn.execute(
            """
            SELECT detector_id, approach, volume_vph, capacity_vph, g_c_ratio
            FROM detector_counts
            WHERE hour = ?
            ORDER BY (CAST(volume_vph AS REAL) / capacity_vph) DESC;
            """,
            (peak_hour,),
        ).fetchall()

    print("=== TOP 5 SYSTEM PEAK HOURS (ALL DETECTORS COMBINED) ===")
    for hour, window, total_vph, avg_vph in hourly_totals[:5]:
        print(f"  {window} (h={hour:02d}): Total={total_vph:,} veh/h | Avg/Det={avg_vph:,.1f} veh/h")

    print("\n=== CORRIDOR FLOW TRENDS (24-HOUR WINDOW) ===")
    for corridor, min_vph, mean_vph, max_vph in corridor_trends:
        print(f"  {corridor:<22} | Min={min_vph:4d} | Mean={mean_vph:6.1f} | Max={max_vph:4d} veh/h")

    print(f"\n=== SATURATION & DELAY ESTIMATE AT PEAK HOUR ({peak_hour:02d}:00-{(peak_hour+1)%24:02d}:00) ===")
    for det_id, approach, vol, cap, gc in peak_rows:
        x, delay = estimate_delay_sec(vol, cap, gc)
        status = "OVERSATURATED" if x > 1.0 else ("NEAR CAPACITY" if x >= 0.85 else "UNDERSATURATED")
        print(f"  {det_id:<15} ({approach:<12}) | v/c={x:5.2f} | Delay={delay:5.1f} s/veh | {status}")


if __name__ == "__main__":
    main()