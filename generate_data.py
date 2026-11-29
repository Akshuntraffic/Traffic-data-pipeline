
from __future__ import annotations

import csv
import math
import random
import sqlite3
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
CSV_PATH = DATA_DIR / "synthetic_detector_counts.csv"
DB_PATH = DATA_DIR / "traffic_counts.db"

# Synthetic signalized/controlled approach detectors (capacity in veh/h, green ratio g/C)
DETECTORS = [
    {
        "detector_id": "DET_N_MAIN_01",
        "corridor": "North-South Arterial",
        "approach": "NB_THROUGH",
        "lanes": 2,
        "capacity_vph": 2200,
        "g_c_ratio": 0.45,
        "base_peak_vph": 1980,
    },
    {
        "detector_id": "DET_S_MAIN_01",
        "corridor": "North-South Arterial",
        "approach": "SB_THROUGH",
        "lanes": 2,
        "capacity_vph": 2150,
        "g_c_ratio": 0.45,
        "base_peak_vph": 1820,
    },
    {
        "detector_id": "DET_E_COLL_02",
        "corridor": "East-West Collector",
        "approach": "EB_LEFT_THRU",
        "lanes": 2,
        "capacity_vph": 1650,
        "g_c_ratio": 0.35,
        "base_peak_vph": 1520,
    },
    {
        "detector_id": "DET_W_COLL_02",
        "corridor": "East-West Collector",
        "approach": "WB_THROUGH",
        "lanes": 1,
        "capacity_vph": 1150,
        "g_c_ratio": 0.35,
        "base_peak_vph": 1090,
    },
]


def synthetic_flow(hour: int, peak_vph: int, rng: random.Random) -> int:
    """Generate bimodal AM (08:00) and PM (17:30) weekday flow with noise."""
    am_peak = math.exp(-((hour - 8.0) ** 2) / (2 * 1.4**2))
    pm_peak = math.exp(-((hour - 17.5) ** 2) / (2 * 1.6**2))
    interpeak = 0.28 + 0.14 * math.sin(math.pi * max(0, hour - 6) / 14) if 6 <= hour <= 20 else 0.08

    profile = max(interpeak, 0.88 * am_peak + 1.0 * pm_peak)
    raw = peak_vph * min(profile, 1.08)
    noisy = raw * rng.uniform(0.92, 1.08)
    return max(40, int(round(noisy)))


def init_db(conn: sqlite3.Connection) -> None:
    conn.execute("DROP TABLE IF EXISTS detector_counts;")
    conn.execute(
        """
        CREATE TABLE detector_counts (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            detector_id TEXT NOT NULL,
            corridor TEXT NOT NULL,
            approach TEXT NOT NULL,
            hour INTEGER NOT NULL CHECK (hour BETWEEN 0 AND 23),
            time_window TEXT NOT NULL,
            volume_vph INTEGER NOT NULL CHECK (volume_vph >= 0),
            capacity_vph INTEGER NOT NULL CHECK (capacity_vph > 0),
            g_c_ratio REAL NOT NULL CHECK (g_c_ratio > 0 AND g_c_ratio < 1),
            lanes INTEGER NOT NULL CHECK (lanes > 0)
        );
        """
    )
    conn.execute(
        "CREATE INDEX idx_detector_hour ON detector_counts (detector_id, hour);"
    )


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    rng = random.Random(42)

    rows: list[tuple] = []
    for det in DETECTORS:
        for hour in range(24):
            vol = synthetic_flow(hour, det["base_peak_vph"], rng)
            window = f"{hour:02d}:00-{(hour + 1) % 24:02d}:00"
            rows.append(
                (
                    det["detector_id"],
                    det["corridor"],
                    det["approach"],
                    hour,
                    window,
                    vol,
                    det["capacity_vph"],
                    det["g_c_ratio"],
                    det["lanes"],
                )
            )

    headers = [
        "detector_id",
        "corridor",
        "approach",
        "hour",
        "time_window",
        "volume_vph",
        "capacity_vph",
        "g_c_ratio",
        "lanes",
    ]
    with CSV_PATH.open("w", newline="", encoding="utf-8") as f:
        writer = csv.writer(f)
        writer.writerow(headers)
        writer.writerows(rows)

    with sqlite3.connect(DB_PATH) as conn:
        init_db(conn)
        conn.executemany(
            """
            INSERT INTO detector_counts (
                detector_id, corridor, approach, hour, time_window,
                volume_vph, capacity_vph, g_c_ratio, lanes
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?);
            """,
            rows,
        )
        conn.commit()

    print(f"Wrote {len(rows)} synthetic records to {CSV_PATH} and {DB_PATH}")


if __name__ == "__main__":
    main()