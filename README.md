# traffic-data-pipeline

A lightweight Python and SQLite data pipeline that generates synthetic hourly traffic sensor counts, stores structured time-series records in a relational database, and computes peak hours, corridor flow trends, degree of saturation (`v/c`), and signalized control delay (`s/veh`).

---

## Why This Project Exists

Road sensors produce raw hourly vehicle counts, not operational decisions. High traffic volume on a multi-lane arterial may flow smoothly, while a lower volume on a single-lane collector approach with a short green light can back up quickly.# traffic-data-pipeline

A traffic detector data pipeline in Python and SQLite that generates synthetic 15-minute sensor counts with injected faults, stores records in SQLite, flags data-quality anomalies, and computes AM/PM peak hours, corridor metrics, volume-to-capacity (`v/c`), control delay, and Level of Service (LOS). It is relevant to traffic engineering because raw sensor counts alone do not show where approaches are overloaded or where sensor telemetry is failing.

---

## Architecture & Data Flow

```text
+-------------------------------------------------------------------+
| 1. Synthetic 15-Min Generator & Fault Injector (generate_data.py) |
|    - Generates 96 daily 15-min intervals per detector             |
|    - Computes effective capacity = lanes * sat_flow * (g/C)       |
|    - Injects stuck_zero, missing_null, spike, and flatline faults |
+-------------------------------------------------------------------+
                 |                                       |
                 v                                       v
   [data/synthetic_detector_counts.csv]   [data/traffic_counts.db]
    + [data/injected_faults.csv]          (detector_counts & injected_faults)
                                                         |
                                                         v
+-------------------------------------------------------------------+
| 2. Fault Detection & HCM Delay Engine (analyze_data.py)           |
|    - Detects faults & evaluates against injected_faults           |
|    - Reports AM/PM peaks per approach & corridor metrics          |
|    - Computes v/c, control delay (d1 + d2), LOS, CSV & PNG charts |
+-------------------------------------------------------------------+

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
