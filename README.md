# traffic-data-pipeline

A lightweight Python and SQLite data pipeline that generates synthetic hourly traffic sensor counts, stores structured time-series records in a relational database, and computes peak hours, corridor flow trends, degree of saturation (`v/c`), and signalized control delay (`s/veh`).

---

## Why This Project Exists

Road sensors produce raw hourly vehicle counts, not operational decisions. High traffic volume on a multi-lane arterial may flow smoothly, while a lower volume on a single-lane collector approach with a short green light can back up quickly.

This project demonstrates a clean, reproducible workflow that:
- Simulates realistic 24-hour weekday detector counts without using confidential client or authority data.
- Stores time-series readings in an indexed SQLite table for fast querying and aggregation.
- Translates raw counts + capacity + signal green share into **peak-hour rankings**, **corridor trends**, **saturation ratios (`v/c`)**, and **estimated control delay (`d1 + d2`)**.

---

## Architecture & Data Flow

```text
+-------------------------------------------------------------------+
| 1. Synthetic Sensor Generator (generate_data.py)                  |
|    - Simulates 24h weekday counts (AM & PM peaks + random noise)  |
|    - Models 4 detectors across Arterial & Collector approaches     |
+-------------------------------------------------------------------+
                 |                                       |
                 v                                       v
   [data/synthetic_detector_counts.csv]   [data/traffic_counts.db]
      (Flat CSV snapshot / audit)         (SQLite: detector_counts
                                           + index on detector_id, hour)
                                                         |
                                                         v
+-------------------------------------------------------------------+
| 2. Traffic Operations & Delay Engine (analyze_traffic.py)         |
|    - Ranks Top 5 peak hours across all detectors                  |
|    - Summarizes min / mean / max flow by corridor                 |
|    - Computes v/c saturation and control delay (sec/veh)          |
+-------------------------------------------------------------------+
                                                         |
                                                         v
+-------------------------------------------------------------------+
| 3. Console Diagnostic Output                                      |
|    - Flags UNDERSATURATED, NEAR CAPACITY, or OVERSATURATED states |
+-------------------------------------------------------------------+
