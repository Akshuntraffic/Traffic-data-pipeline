from __future__ import annotations

import csv
import math
import random
import sqlite3
from datetime import date, timedelta
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CSV_PATH = DATA_DIR / "synthetic_detector_counts.csv"
FAULTS_CSV_PATH = DATA_DIR / "injected_faults.csv"
DB_PATH = DATA_DIR / "traffic_counts.db"

# Default saturation flow per lane (veh/h/ln) used to compute effective capacity.
SAT_FLOW_PER_LANE = 1800.0
OBS_DATE = date(2026, 11, 24).isoformat()

# Detector configurations:
# - NB (1500), SB (1400), EB (1150) are tuned for realistic peak loading.
# - WB (650) is intentionally over capacity / oversaturated during peak hours
#   to test overflow delay (d2) and LOS degradation.
DETECTORS = [
    {
        "detector_id": "DET_N_MAIN_01",
        "corridor": "North-South Arterial",
        "approach": "NB_THROUGH",
        "lanes": 2,
        "sat_flow_per_lane": SAT_FLOW_PER_LANE,
        "g_c_ratio": 0.45,
        "cycle_sec": 90.0,
        "base_peak_vph": 1500,
    },
    {
        "detector_id": "DET_S_MAIN_01",
        "corridor": "North-South Arterial",
        "approach": "SB_THROUGH",
        "lanes": 2,
        "sat_flow_per_lane": SAT_FLOW_PER_LANE,
        "g_c_ratio": 0.45,
        "cycle_sec": 90.0,
        "base_peak_vph": 1400,
    },
    {
        "detector_id": "DET_E_COLL_02",
        "corridor": "East-West Collector",
        "approach": "EB_LEFT_THRU",
        "lanes": 2,
        "sat_flow_per_lane": SAT_FLOW_PER_LANE,
        "g_c_ratio": 0.35,
        "cycle_sec": 100.0,
        "base_peak_vph": 1150,
    },
    {
        # Intentionally oversaturated at peak hour to demonstrate queue spillback.
        "detector_id": "DET_W_COLL_02",
        "corridor": "East-West Collector",
        "approach": "WB_THROUGH",
        "lanes": 1,
        "sat_flow_per_lane": SAT_FLOW_PER_LANE,
        "g_c_ratio": 0.35,
        "cycle_sec": 100.0,
        "base_peak_vph": 650,
    },
]


def effective_capacity_vph(lanes: int, sat_flow_per_lane: float, g_c_ratio: float) -> int:
    """Compute effective signalized approach capacity (veh/h) from saturation flow and g/C."""
    if lanes <= 0 or sat_flow_per_lane <= 0 or not (0.0 < g_c_ratio < 1.0):
        raise ValueError("Invalid detector capacity parameters.")
    return max(1, int(round(lanes * sat_flow_per_lane * g_c_ratio)))


def synthetic_15m_flow(
    hour: int,
    quarter_idx: int,
    peak_vph: int,
    rng: random.Random,
) -> int:
    """Generate realistic 15-minute vehicle counts with AM/PM peaks and mild noise."""
    # Continuous time in hours (e.g., 08:15 -> 8.25)
    t_hr = hour + quarter_idx * 0.25
    am_peak = math.exp(-((t_hr - 8.0) ** 2) / (2 * 1.35**2))
    pm_peak = math.exp(-((t_hr - 17.5) ** 2) / (2 * 1.55**2))
    interpeak = (
        0.28 + 0.14 * math.sin(math.pi * max(0.0, t_hr - 6.0) / 14.0)
        if 6.0 <= t_hr <= 20.0
        else 0.08
    )

    profile = max(interpeak, 0.88 * am_peak + 1.0 * pm_peak)
    raw_15m = (peak_vph / 4.0) * min(profile, 1.08)
    noisy_15m = raw_15m * rng.uniform(0.93, 1.07)
    return max(5, int(round(noisy_15m)))


def init_db(conn: sqlite3.Connection) -> None:
    """Create detector_counts (allowing NULL volumes) and injected_faults tables."""
    conn.execute("DROP TABLE IF EXISTS detector_counts;")
    conn.execute("DROP TABLE IF EXISTS injected_faults;")

    # volume_15m and volume_vph allow NULL to represent missing telemetry intervals.
    conn.execute(
        """
        CREATE TABLE detector_counts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            obs_date TEXT NOT NULL,
            hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            interval_idx INTEGER NOT NULL CHECK (interval_idx BETWEEN 0 AND 95),
            interval_start TEXT NOT NULL,
            detector_id TEXT NOT NULL,
            corridor TEXT NOT NULL,
            approach TEXT NOT NULL,
            volume_15m INTEGER CHECK (volume_15m IS NULL OR volume_15m >= 0),
            volume_vph INTEGER CHECK (volume_vph IS NULL OR volume_vph >= 0),
            sat_flow_per_lane REAL NOT NULL CHECK (sat_flow_per_lane > 0),
            capacity_vph INTEGER NOT NULL CHECK (capacity_vph > 0),
            g_c_ratio REAL NOT NULL CHECK (g_c_ratio > 0 AND g_c_ratio < 1),
            cycle_sec REAL NOT NULL CHECK (cycle_sec > 0),
            lanes INTEGER NOT NULL CHECK (lanes > 0)
        );
        """
    )

    conn.execute(
        """
        CREATE TABLE injected_faults (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            obs_date TEXT NOT NULL,
            detector_id TEXT NOT NULL,
            interval_idx INTEGER NOT NULL CHECK (interval_idx BETWEEN 0 AND 95),
            interval_start TEXT NOT NULL,
            fault_type TEXT NOT NULL CHECK (
                fault_type IN ('stuck_zero', 'missing_null', 'spike', 'flatline')
            ),
            detail TEXT NOT NULL
        );
        """
    )

    conn.execute(
        "CREATE INDEX idx_detector_date_interval ON detector_counts (detector_id, obs_date, interval_idx);"
    )
    conn.execute(
        "CREATE INDEX idx_faults_detector_interval ON injected_faults (detector_id, obs_date, interval_idx);"
    )


def inject_faults(
    records: list[dict],
    fault_records: list[tuple],
) -> None:
    """
    Inject four deterministic ground-truth faults across detectors:
    1. stuck_zero: DET_N_MAIN_01 during AM peak (08:00-08:45, intervals 32..34)
    2. missing_null: DET_S_MAIN_01 missing telemetry (intervals 52..53)
    3. spike: DET_E_COLL_02 sudden outlier count (interval 70, 17:30)
    4. flatline: DET_W_COLL_02 identical repeated count across 6 intervals (intervals 68..73)
    """
    by_key = {(r["detector_id"], r["interval_idx"]): r for r in records}

    # 1. Stuck-at-zero during peak hour
    for idx in (32, 33, 34):
        rec = by_key[("DET_N_MAIN_01", idx)]
        rec["volume_15m"] = 0
        rec["volume_vph"] = 0
        fault_records.append(
            (
                rec["obs_date"],
                rec["detector_id"],
                idx,
                rec["interval_start"],
                "stuck_zero",
                "Zero count during AM peak hour",
            )
        )

    # 2. Missing intervals (NULL)
    for idx in (52, 53):
        rec = by_key[("DET_S_MAIN_01", idx)]
        rec["volume_15m"] = None
        rec["volume_vph"] = None
        fault_records.append(
            (
                rec["obs_date"],
                rec["detector_id"],
                idx,
                rec["interval_start"],
                "missing_null",
                "Missing detector interval (NULL)",
            )
        )

    # 3. Spike outlier
    spike_rec = by_key[("DET_E_COLL_02", 70)]
    spike_15m = 950
    spike_rec["volume_15m"] = spike_15m
    spike_rec["volume_vph"] = spike_15m * 4
    fault_records.append(
        (
            spike_rec["obs_date"],
            spike_rec["detector_id"],
            70,
            spike_rec["interval_start"],
            "spike",
            f"Sudden spike to {spike_15m} veh/15m",
        )
    )

    # 4. Flatline (identical count across consecutive intervals)
    flat_val = 142
    for idx in range(68, 74):
        rec = by_key[("DET_W_COLL_02", idx)]
        rec["volume_15m"] = flat_val
        rec["volume_vph"] = flat_val * 4
        fault_records.append(
            (
                rec["obs_date"],
                rec["detector_id"],
                idx,
                rec["interval_start"],
                "flatline",
                f"Repeated identical count ({flat_val} veh/15m) across 6 intervals",
            )
        )


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)

    records: list[dict] = []
    for det in DETECTORS:
        cap_vph = effective_capacity_vph(
            det["lanes"],
            det["sat_flow_per_lane"],
            det["g_c_ratio"],
        )
        for interval_idx in range(96):
            minutes_from_midnight = interval_idx * 15
            hour = minutes_from_midnight // 60
            quarter_idx = (minutes_from_midnight % 60) // 15
            start_dt = timedelta(minutes=minutes_from_midnight)
            hh = int(start_dt.total_seconds() // 3600)
            mm = int((start_dt.total_seconds() % 3600) // 60)
            interval_start = f"{hh:02d}:{mm:02d}"

            vol_15m = synthetic_15m_flow(hour, quarter_idx, det["base_peak_vph"], rng)
            records.append(
                {
                    "obs_date": OBS_DATE,
                    "hour": hour,
                    "interval_idx": interval_idx,
                    "interval_start": interval_start,
                    "detector_id": det["detector_id"],
                    "corridor": det["corridor"],
                    "approach": det["approach"],
                    "volume_15m": vol_15m,
                    "volume_vph": vol_15m * 4,
                    "sat_flow_per_lane": det["sat_flow_per_lane"],
                    "capacity_vph": cap_vph,
                    "g_c_ratio": det["g_c_ratio"],
                    "cycle_sec": det["cycle_sec"],
                    "lanes": det["lanes"],
                }
            )

    fault_records: list[tuple] = []
    inject_faults(records, fault_records)

    headers = [
        "obs_date",
        "hour",
        "interval_idx",
        "interval_start",
        "detector_id",
        "corridor",
        "approach",
        "volume_15m",
        "volume_vph",
        "sat_flow_per_lane",
        "capacity_vph",
        "g_c_ratio",
        "cycle_sec",
        "lanes",
    ]
    with CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        for r in records:
            writer.writerow(["" if r[h] is None else r[h] for h in headers])

    with FAULTS_CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(["obs_date", "detector_id", "interval_idx", "interval_start", "fault_type", "detail"])
        writer.writerows(fault_records)

    row_tuples = [
        (
            r["obs_date"],
            r["hour"],
            r["interval_idx"],
            r["interval_start"],
            r["detector_id"],
            r["corridor"],
            r["approach"],
            r["volume_15m"],
            r["volume_vph"],
            r["sat_flow_per_lane"],
            r["capacity_vph"],
            r["g_c_ratio"],
            r["cycle_sec"],
            r["lanes"],
        )
        for r in records
    ]

    with sqlite3.connect(DB_PATH) as conn:
        init_db(conn)
        conn.executemany(
            """
            INSERT INTO detector_counts (
                obs_date, hour, interval_idx, interval_start, detector_id,
                corridor, approach, volume_15m, volume_vph, sat_flow_per_lane,
                capacity_vph, g_c_ratio, cycle_sec, lanes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            row_tuples,
        )
        conn.executemany(
            """
            INSERT INTO injected_faults (
                obs_date, detector_id, interval_idx, interval_start, fault_type, detail
            ) VALUES (?, ?, ?, ?, ?, ?);
            """,
            fault_records,
        )
        conn.commit()

    print(
        f"Wrote {len(records)} 15-min intervals and {len(fault_records)} injected faults "
        f"to {CSV_PATH} and {DB_PATH}"
    )


if __name__ == "__main__":
    main()
