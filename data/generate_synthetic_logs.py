"""Generate deterministic, anonymized QC telemetry and synthetic LIS batches."""

import sqlite3
from contextlib import closing
from datetime import date, datetime, time, timedelta
from pathlib import Path

import numpy as np
import pandas as pd


PROJECT_ROOT = Path(__file__).resolve().parents[1]
DATA_DIR = PROJECT_ROOT / "data"
LOG_PATH = DATA_DIR / "analyzer_logs.csv"
DATABASE_PATH = DATA_DIR / "lis_patient_batches.db"


def build_analyzer_logs() -> pd.DataFrame:
    """Build 12 days of telemetry with repeatable QC scenarios."""
    rng = np.random.default_rng(20261212)
    first_day = date.today() - timedelta(days=11)
    records = []

    analyzer_specs = [
        ("AN-01", "Hemoglobin", 14.0, 0.3, "LOT-HB-24A"),
        ("AN-02", "Glucose_QC", 100.0, 2.5, "LOT-GLU-24B"),
        ("AN-03", "Troponin_I", 0.04, 0.005, "LOT-TNI-24C"),
    ]

    for day_index in range(12):
        run_date = first_day + timedelta(days=day_index)
        timestamp = datetime.combine(run_date, time(8, 0)).isoformat()

        for analyzer_id, analyte, target_mean, target_sd, reagent_lot in analyzer_specs:
            status = "OK"
            room_temp_c = round(float(rng.normal(22.0, 0.35)), 2)

            if analyzer_id == "AN-01":
                measured_value = float(rng.normal(target_mean, target_sd * 0.45))
            elif analyzer_id == "AN-02":
                if day_index == 0:
                    drift = -0.5
                elif day_index == 1:
                    drift = -0.25
                elif day_index == 2:
                    drift = 0.2
                else:
                    drift = 0.65 * (day_index - 2)
                measured_value = float(target_mean + drift + rng.normal(0.0, 0.12))
            elif analyzer_id == "AN-03" and day_index in (9, 10):
                measured_value = "ERR_SERIAL_CRC"
                status = "CORRUPT"
            else:
                measured_value = float(rng.normal(target_mean, target_sd * 0.45))

            records.append(
                {
                    "timestamp": timestamp,
                    "analyzer_id": analyzer_id,
                    "analyte": analyte,
                    "measured_value": measured_value,
                    "target_mean": target_mean,
                    "target_sd": target_sd,
                    "reagent_lot": reagent_lot,
                    "room_temp_c": room_temp_c,
                    "status": status,
                }
            )

    columns = [
        "timestamp",
        "analyzer_id",
        "analyte",
        "measured_value",
        "target_mean",
        "target_sd",
        "reagent_lot",
        "room_temp_c",
        "status",
    ]
    return pd.DataFrame.from_records(records, columns=columns)


def create_lis_database() -> None:
    """Create the synthetic patient-batch table and an empty quarantine ledger."""
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    run_date = date.today().isoformat()
    batches = [
        ("BATCH-901", "AN-01", "Hemoglobin", run_date, 48, 12, 13.8),
        ("BATCH-902", "AN-02", "Glucose_QC", run_date, 64, 29, 114.6),
        ("BATCH-903", "AN-03", "Troponin_I", run_date, 19, 19, 0.089),
    ]

    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute("DROP TABLE IF EXISTS patient_batches")
            connection.execute("DROP TABLE IF EXISTS quarantine_locks")
            connection.execute(
                """
                CREATE TABLE patient_batches (
                    batch_id TEXT PRIMARY KEY,
                    analyzer_id TEXT NOT NULL,
                    analyte TEXT NOT NULL,
                    run_date TEXT NOT NULL,
                    sample_count INTEGER NOT NULL,
                    pending_release INTEGER NOT NULL,
                    patient_population_mean REAL NOT NULL
                )
                """
            )
            connection.executemany(
                """
                INSERT INTO patient_batches (
                    batch_id, analyzer_id, analyte, run_date, sample_count,
                    pending_release, patient_population_mean
                ) VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                batches,
            )
            connection.execute(
                """
                CREATE TABLE quarantine_locks (
                    lock_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    analyzer_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (batch_id, analyzer_id)
                )
                """
            )


def main() -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    build_analyzer_logs().to_csv(LOG_PATH, index=False)
    create_lis_database()
    print("Generated data/analyzer_logs.csv and data/lis_patient_batches.db")


if __name__ == "__main__":
    main()
