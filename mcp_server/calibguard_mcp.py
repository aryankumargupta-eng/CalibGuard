"""MCP tools for synthetic clinical analyzer QC auditing and containment."""

import json
import os
import shutil
import sqlite3
import uuid
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings
from starlette.responses import HTMLResponse


PROJECT_ROOT = Path(__file__).resolve().parents[1]
BUNDLED_DATA_DIR = PROJECT_ROOT / "data"
DATA_DIR = (
    Path("/tmp/calibguard-data")
    if os.environ.get("VERCEL")
    else BUNDLED_DATA_DIR
)


def _prepare_runtime_data() -> None:
    if DATA_DIR == BUNDLED_DATA_DIR:
        return
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    for source_name in (
        "analyzer_logs.csv",
        "lis_patient_batches.db",
        "agent_memory.json",
        "biomedical_tickets.jsonl",
    ):
        source = BUNDLED_DATA_DIR / source_name
        target = DATA_DIR / source_name
        if source.exists() and not target.exists():
            shutil.copy2(source, target)


_prepare_runtime_data()
LOG_PATH = DATA_DIR / "analyzer_logs.csv"
DATABASE_PATH = DATA_DIR / "lis_patient_batches.db"
MEMORY_PATH = DATA_DIR / "agent_memory.json"
TICKET_LOG_PATH = DATA_DIR / "biomedical_tickets.jsonl"

mcp = FastMCP(
    "CalibGuard-Clinical-MCP",
    host="127.0.0.1",
    port=8000,
    transport_security=TransportSecuritySettings(
        enable_dns_rebinding_protection=not bool(os.environ.get("VERCEL")),
        allowed_hosts=[
            "127.0.0.1:*",
            "localhost:*",
            "moreover-concern-continent-tooth.trycloudflare.com",
        ],
        allowed_origins=[
            "http://127.0.0.1:*",
            "http://localhost:*",
            "https://moreover-concern-continent-tooth.trycloudflare.com",
        ],
    ),
)


@mcp.custom_route("/", methods=["GET"], include_in_schema=False)
async def deployment_status(request: Any) -> HTMLResponse:
    return HTMLResponse(
        """
        <!doctype html>
        <html lang="en">
          <head>
            <meta charset="utf-8">
            <meta name="viewport" content="width=device-width, initial-scale=1">
            <title>CalibGuard MCP</title>
            <style>
              body {
                margin: 0;
                min-height: 100vh;
                display: grid;
                place-items: center;
                background: #08111f;
                color: #e8eef7;
                font-family: system-ui, sans-serif;
              }
              main {
                max-width: 42rem;
                padding: 2rem;
                text-align: center;
              }
              code {
                display: inline-block;
                margin-top: 1rem;
                padding: .65rem .9rem;
                border: 1px solid #334155;
                border-radius: .5rem;
                background: #111827;
                color: #93c5fd;
              }
            </style>
          </head>
          <body>
            <main>
              <h1>CalibGuard MCP is running</h1>
              <p>Connect your MCP client to the streamable HTTP endpoint:</p>
              <code>/mcp</code>
            </main>
          </body>
        </html>
        """
    )


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _empty_memory() -> dict[str, Any]:
    return {
        "baseline_drift_slopes": {},
        "recent_reagent_lot_swaps": [],
        "last_reagent_lot_by_analyzer": {},
        "pathologist_decisions": [],
    }


def _load_memory() -> dict[str, Any]:
    if not MEMORY_PATH.exists():
        return _empty_memory()
    with MEMORY_PATH.open("r", encoding="utf-8") as memory_file:
        memory = json.load(memory_file)
    for key, default in _empty_memory().items():
        memory.setdefault(key, default)
    return memory


def _save_memory(memory: dict[str, Any]) -> None:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    with MEMORY_PATH.open("w", encoding="utf-8") as memory_file:
        json.dump(memory, memory_file, indent=2)


def _record_audit_memory(audit_rows: list[dict[str, Any]]) -> None:
    memory = _load_memory()
    timestamp = _utc_now()
    for row in audit_rows:
        analyzer_id = row["analyzer_id"]
        memory["baseline_drift_slopes"].setdefault(analyzer_id, []).append(
            {
                "timestamp": timestamp,
                "slope_per_day": row["drift_slope_per_day"],
            }
        )

        reagent_lot = row["latest_reagent_lot"]
        previous_lot = memory["last_reagent_lot_by_analyzer"].get(analyzer_id)
        if previous_lot is not None and previous_lot != reagent_lot:
            memory["recent_reagent_lot_swaps"].append(
                {
                    "event": "REAGENT_LOT_SWAP",
                    "timestamp": timestamp,
                    "analyzer_id": analyzer_id,
                    "previous_lot": previous_lot,
                    "new_lot": reagent_lot,
                }
            )
        memory["last_reagent_lot_by_analyzer"][analyzer_id] = reagent_lot
    _save_memory(memory)


def _validate_required_columns(frame: pd.DataFrame, required: set[str], source: str) -> None:
    missing = sorted(required.difference(frame.columns))
    if missing:
        raise ValueError(f"{source} is missing required columns: {', '.join(missing)}")
    if frame.empty:
        raise ValueError(f"{source} contains no records.")


def _consecutive_rule_violations(z_scores: list[float | None]) -> dict[str, bool]:
    available_scores = [score for score in z_scores if score is not None]
    one_2s = any(abs(score) > 2.0 for score in available_scores)
    one_3s = any(abs(score) > 3.0 for score in available_scores)
    two_2s = any(
        left is not None
        and right is not None
        and (
            (left > 2.0 and right > 2.0)
            or (left < -2.0 and right < -2.0)
        )
        for left, right in zip(z_scores, z_scores[1:])
    )
    ten_x = any(
        all(score is not None and score > 0 for score in window)
        or all(score is not None and score < 0 for score in window)
        for window in (
            z_scores[index : index + 10]
            for index in range(max(0, len(z_scores) - 9))
        )
    )
    return {"1_2s": one_2s, "1_3s": one_3s, "2_2s": two_2s, "10_x": ten_x}


@mcp.tool()
def run_westgard_sandbox_audit() -> str:
    """Audit QC telemetry in a sandbox and summarize Westgard and LIS fallback findings."""
    if not LOG_PATH.is_file():
        raise FileNotFoundError(f"QC telemetry not found: {LOG_PATH}")
    if not DATABASE_PATH.is_file():
        raise FileNotFoundError(f"LIS batch database not found: {DATABASE_PATH}")

    logs = pd.read_csv(LOG_PATH)
    _validate_required_columns(
        logs,
        {
            "timestamp",
            "analyzer_id",
            "analyte",
            "measured_value",
            "target_mean",
            "target_sd",
            "reagent_lot",
            "status",
        },
        "QC telemetry",
    )
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        batches = pd.read_sql_query("SELECT * FROM patient_batches", connection)
    _validate_required_columns(
        batches,
        {
            "batch_id",
            "analyzer_id",
            "analyte",
            "sample_count",
            "pending_release",
            "patient_population_mean",
        },
        "LIS patient batches",
    )

    logs["timestamp"] = pd.to_datetime(logs["timestamp"], errors="raise", utc=True)
    audit_rows = []
    for analyzer_id, group in logs.groupby("analyzer_id", sort=True):
        group = group.sort_values("timestamp").copy()
        if group.empty:
            continue

        target_mean = float(group["target_mean"].iloc[0])
        target_sd = float(group["target_sd"].iloc[0])
        if not np.isfinite(target_mean) or not np.isfinite(target_sd) or target_sd <= 0:
            raise ValueError(f"Invalid target mean or standard deviation for {analyzer_id}.")

        valid = group[group["status"] == "OK"].copy()
        valid["measured_value"] = pd.to_numeric(valid["measured_value"], errors="coerce")
        valid = valid.dropna(subset=["measured_value"])
        group["numeric_measured_value"] = pd.to_numeric(
            group["measured_value"], errors="coerce"
        )
        group["z_score"] = (
            group["numeric_measured_value"] - target_mean
        ) / target_sd
        z_score_sequence = [
            float(row["z_score"])
            if row["status"] == "OK" and pd.notna(row["z_score"])
            else None
            for _, row in group.iterrows()
        ]
        z_scores = [score for score in z_score_sequence if score is not None]
        rules = _consecutive_rule_violations(z_score_sequence)

        slope = 0.0
        if len(valid) >= 2:
            elapsed_days = (
                valid["timestamp"] - valid["timestamp"].iloc[0]
            ).dt.total_seconds().to_numpy(dtype=float) / 86400.0
            if np.ptp(elapsed_days) > 0:
                slope = float(np.polyfit(elapsed_days, valid["measured_value"].to_numpy(), 1)[0])

        analyzer_batches = batches[batches["analyzer_id"] == analyzer_id]
        batch_summaries = analyzer_batches[
            [
                "batch_id",
                "analyte",
                "sample_count",
                "pending_release",
                "patient_population_mean",
            ]
        ].to_dict(orient="records")
        corrupt_count = int((group["status"] == "CORRUPT").sum())
        fallback_alerts = []
        if corrupt_count:
            for batch in batch_summaries:
                population_z = (
                    float(batch["patient_population_mean"]) - target_mean
                ) / target_sd
                if abs(population_z) > 2.0:
                    fallback_alerts.append(
                        {
                            "batch_id": batch["batch_id"],
                            "population_mean_z_score": round(population_z, 2),
                        }
                    )

        rejection_rules = [
            rule for rule in ("1_3s", "2_2s", "10_x") if rules[rule]
        ]
        warning_rules = ["1_2s"] if rules["1_2s"] else []
        if rejection_rules or fallback_alerts:
            severity = "REJECT"
        elif warning_rules or corrupt_count:
            severity = "WARNING"
        else:
            severity = "HEALTHY"

        audit_rows.append(
            {
                "analyzer_id": analyzer_id,
                "analyte": str(group["analyte"].iloc[0]),
                "severity": severity,
                "westgard_rules": rules,
                "rejection_rules": rejection_rules,
                "warning_rules": warning_rules,
                "latest_valid_z_score": round(z_scores[-1], 2) if z_scores else None,
                "drift_slope_per_day": round(slope, 6),
                "valid_readings": len(valid),
                "corrupt_readings": corrupt_count,
                "failure_recovery": {
                    "used": bool(corrupt_count),
                    "method": "LIS Bull's Patient Moving Average" if corrupt_count else None,
                    "alerts": fallback_alerts,
                },
                "affected_batches": batch_summaries,
                "latest_reagent_lot": str(group["reagent_lot"].iloc[-1]),
            }
        )

    if not audit_rows:
        raise ValueError("Audit produced no analyzer summaries.")
    _record_audit_memory(audit_rows)
    return json.dumps(
        {
            "audit_timestamp": _utc_now(),
            "analyzer_count": len(audit_rows),
            "analyzers": audit_rows,
        },
        separators=(",", ":"),
    )


@mcp.tool()
def check_reagent_memory(
    action: str = "read",
    analyzer_id: str = "",
    slope_per_day: float | None = None,
    reagent_lot: str = "",
    decision: str = "",
    batch_id: str = "",
) -> str:
    """Read cross-run memory or record a baseline, reagent swap, or pathologist decision."""
    memory = _load_memory()
    timestamp = _utc_now()

    if action == "record_baseline":
        if not analyzer_id or slope_per_day is None or not np.isfinite(slope_per_day):
            raise ValueError("record_baseline requires analyzer_id and a finite slope_per_day.")
        memory["baseline_drift_slopes"].setdefault(analyzer_id, []).append(
            {"timestamp": timestamp, "slope_per_day": float(slope_per_day)}
        )
    elif action == "record_lot_swap":
        if not analyzer_id or not reagent_lot:
            raise ValueError("record_lot_swap requires analyzer_id and reagent_lot.")
        previous_lot = memory["last_reagent_lot_by_analyzer"].get(analyzer_id)
        memory["recent_reagent_lot_swaps"].append(
            {
                "event": "REAGENT_LOT_SWAP",
                "timestamp": timestamp,
                "analyzer_id": analyzer_id,
                "previous_lot": previous_lot,
                "new_lot": reagent_lot,
            }
        )
        memory["last_reagent_lot_by_analyzer"][analyzer_id] = reagent_lot
    elif action == "record_pathologist_decision":
        normalized_decision = decision.strip().lower()
        if not analyzer_id or normalized_decision not in {"approved", "rejected"}:
            raise ValueError(
                "record_pathologist_decision requires analyzer_id and decision approved or rejected."
            )
        memory["pathologist_decisions"].append(
            {
                "timestamp": timestamp,
                "analyzer_id": analyzer_id,
                "batch_id": batch_id or None,
                "decision": normalized_decision,
            }
        )
    elif action != "read":
        raise ValueError(
            "action must be read, record_baseline, record_lot_swap, "
            "or record_pathologist_decision."
        )

    if action != "read":
        _save_memory(memory)
    return json.dumps(memory, separators=(",", ":"))


@mcp.tool()
def hold_patient_reports(batch_id: str, analyzer_id: str, reason: str) -> str:
    """IRREVERSIBLE: Mark an LIS batch unreleasable and record a quarantine lock."""
    if not batch_id.strip() or not analyzer_id.strip() or not reason.strip():
        raise ValueError("batch_id, analyzer_id, and reason must be non-empty.")
    if not DATABASE_PATH.is_file():
        raise FileNotFoundError(f"LIS batch database not found: {DATABASE_PATH}")

    timestamp = _utc_now()
    with closing(sqlite3.connect(DATABASE_PATH)) as connection:
        with connection:
            connection.execute(
                """
                CREATE TABLE IF NOT EXISTS quarantine_locks (
                    lock_id TEXT PRIMARY KEY,
                    batch_id TEXT NOT NULL,
                    analyzer_id TEXT NOT NULL,
                    reason TEXT NOT NULL,
                    created_at TEXT NOT NULL,
                    UNIQUE (batch_id, analyzer_id)
                )
                """
            )
            batch = connection.execute(
                """
                SELECT pending_release FROM patient_batches
                WHERE batch_id = ? AND analyzer_id = ?
                """,
                (batch_id, analyzer_id),
            ).fetchone()
            if batch is None:
                raise ValueError(f"No LIS batch {batch_id} exists for analyzer {analyzer_id}.")
            previous_pending_release = int(batch[0])
            connection.execute(
                """
                UPDATE patient_batches SET pending_release = 0
                WHERE batch_id = ? AND analyzer_id = ?
                """,
                (batch_id, analyzer_id),
            )
            lock = connection.execute(
                """
                SELECT lock_id, created_at, reason FROM quarantine_locks
                WHERE batch_id = ? AND analyzer_id = ?
                """,
                (batch_id, analyzer_id),
            ).fetchone()
            if lock is None:
                lock_id = f"Q-{uuid.uuid4().hex[:12].upper()}"
                connection.execute(
                    """
                    INSERT INTO quarantine_locks (
                        lock_id, batch_id, analyzer_id, reason, created_at
                    ) VALUES (?, ?, ?, ?, ?)
                    """,
                    (lock_id, batch_id, analyzer_id, reason.strip(), timestamp),
                )
                lock_timestamp = timestamp
                lock_reason = reason.strip()
            else:
                lock_id, lock_timestamp, lock_reason = lock

    return json.dumps(
        {
            "action": "QUARANTINED_IN_LIS",
            "lock_id": lock_id,
            "batch_id": batch_id,
            "analyzer_id": analyzer_id,
            "previous_pending_release": previous_pending_release,
            "pending_release": 0,
            "reason": lock_reason,
            "created_at": lock_timestamp,
        },
        separators=(",", ":"),
    )


@mcp.tool()
def dispatch_biomedical_ticket(
    analyzer_id: str, priority: str, diagnostic_summary: str
) -> str:
    """IRREVERSIBLE: Log a biomedical calibration service ticket in the local prototype."""
    if not analyzer_id.strip() or not priority.strip() or not diagnostic_summary.strip():
        raise ValueError("analyzer_id, priority, and diagnostic_summary must be non-empty.")

    DATA_DIR.mkdir(parents=True, exist_ok=True)
    ticket = {
        "action": "SERVICE_TICKET_CREATED",
        "ticket_id": f"BIO-{uuid.uuid4().hex[:4].upper()}",
        "analyzer_id": analyzer_id,
        "priority": priority.upper(),
        "diagnostic_summary": diagnostic_summary.strip(),
        "created_at": _utc_now(),
    }
    with TICKET_LOG_PATH.open("a", encoding="utf-8") as ticket_log:
        ticket_log.write(json.dumps(ticket, separators=(",", ":")) + "\n")
    return json.dumps(ticket, separators=(",", ":"))


if __name__ == "__main__":
    mcp.run(transport="streamable-http")
