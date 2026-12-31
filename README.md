# CalibGuard — Clinical QC Auditor

**Team CODEHUNTERS (GCET)** The CodeSolstice, NSUT Delhi · Round 2 — Build
Theme: Worst Day Ever

CalibGuard is an open-source prototype for auditing synthetic pathology
analyzer quality-control telemetry. It summarizes Westgard multirule findings,
uses LIS patient moving averages to recover from corrupted telemetry, keeps
cross-run reagent and decision memory, and demonstrates human-approved
quarantine and biomedical escalation tools.

> **Prototype notice:** All provided data is synthetic and anonymized. This
> project is for demonstration only; it is not a medical device, and it must
> not be used to make clinical decisions or release patient results.

## Architecture

```mermaid
flowchart LR
    TF[TrueForge agent] --> SK[westgard-qc-auditor skill]
    SK --> MCP[CalibGuard FastMCP server]
    MCP --> CSV[(Synthetic QC CSV)]
    MCP --> LIS[(SQLite LIS batches)]
    MCP --> MEM[(Cross-run JSON memory)]
    MCP --> TKT[(Biomedical ticket log)]
    SK -->|Human approval required| HOLD[Quarantine / service tools]
```

The audit runs inside Python and returns a compact JSON summary rather than
placing raw telemetry in the agent context. Generator and server paths are
resolved relative to the project root, so commands work from any current
working directory.

## TrueForge six-capability mapping

| Capability | CalibGuard implementation |
| --- | --- |
| Agent instructions | `skills/westgard-qc-auditor/SKILL.md` defines the audit and decision workflow. |
| Context engineering | Raw CSV rows stay in the Python sandbox; the agent receives compact summaries. |
| Tool use | FastMCP exposes the audit, memory, LIS quarantine, and ticket tools. |
| Memory | `check_reagent_memory` and audit runs persist drift slopes, lot swaps, and pathologist decisions. |
| Human-in-the-loop | The skill requires Chief Pathologist approval before either irreversible action. |
| Agentic automation | Westgard evaluation, corruption recovery, and proposed escalation form an end-to-end workflow. |

## Repository layout

```text
data/
  generate_synthetic_logs.py
skills/
  westgard-qc-auditor/
    SKILL.md
mcp_server/
  calibguard_mcp.py
.gitignore
requirements.txt
README.md
```

The generator creates `data/analyzer_logs.csv` and
`data/lis_patient_batches.db`. The server also creates
`data/agent_memory.json` and `data/biomedical_tickets.jsonl` as needed.
Cross-run memory is git-ignored.

## Quickstart

From the project directory, install dependencies and generate the demo data:

```powershell
pip install -r requirements.txt
python data/generate_synthetic_logs.py
```

Start the MCP server in its own terminal:

```powershell
python mcp_server/calibguard_mcp.py
```

In a second terminal, launch TrueForge:

```powershell
npx @truefoundry/trueforge@latest
```

Add the included skill directory in the TrueForge workspace's skill setup:
`skills/westgard-qc-auditor/`.

## MCP connector setup

With the server running, add a **Remote MCP** connector in the TrueForge UI
using this URL:

```text
http://127.0.0.1:8000/mcp
```

The server binds to loopback only. Generate the CSV and SQLite database once
before connecting.

## Deploy to Vercel

From the project directory, deploy the FastMCP server with the Vercel CLI:

```powershell
npm install -g vercel
vercel login
vercel
```

Use the production URL shown by Vercel and append `/mcp` as the MCP connector
endpoint, for example:

```text
https://your-project.vercel.app/mcp
```

The server uses bundled synthetic data and copies it to Vercel's writable
temporary runtime directory on cold start. Because Vercel serverless instances
are ephemeral, memory, quarantine, and ticket changes are not durable across
deployments or instance replacements.

### Optional tunnel access

For the configured Cloudflare Tunnel, DNS rebinding protection remains enabled
and the server allowlists the exact host
`moreover-concern-continent-tooth.trycloudflare.com` and its HTTPS origin.
Connect TrueForge to:

```text
https://moreover-concern-continent-tooth.trycloudflare.com/mcp
```

The local connector URL above remains available as well. If the tunnel hostname
changes, update its exact value in both `allowed_hosts` and `allowed_origins`
in `mcp_server/calibguard_mcp.py`, then restart the server. Do not use a
wildcard hostname.

### Available tools

- `run_westgard_sandbox_audit`: summarize Z-scores, drift slopes, rule
  violations, affected batches, and LIS Bull's Patient Moving Average fallback
  alerts.
- `check_reagent_memory`: read memory or record a baseline, lot swap, or
  pathologist decision (`read`, `record_baseline`, `record_lot_swap`, or
  `record_pathologist_decision`).
- `hold_patient_reports`: set a batch's `pending_release` to zero and record a
  persistent quarantine lock in SQLite.
- `dispatch_biomedical_ticket`: append a structured `BIO-XXXX` service ticket
  to the local ticket log.

The last two tools represent irreversible actions in the demo workflow. Follow
the skill's explicit Chief Pathologist approval gate before invoking them.

## Demo walkthrough

1. Generate the synthetic data with `python data/generate_synthetic_logs.py`.
2. Start the server and ask the TrueForge agent to run a QC audit.
3. Confirm `AN-01` is healthy; `AN-02` shows the upward slope and `2_2s` /
   `10_x` rejection signals; and `AN-03` reports corrupt serial readings with
   an elevated LIS moving-average fallback alert.
4. Ask the agent to check cross-run memory. Re-running the audit appends drift
   slope history; reagent lot changes and pathologist decisions can be recorded
   through the memory tool.
5. Review the structured executive report. If the agent recommends a report
   hold or biomedical ticket, provide explicit Chief Pathologist approval
   before the agent calls the corresponding tool.
6. Inspect `data/lis_patient_batches.db` for quarantine locks and
   `data/biomedical_tickets.jsonl` for any approved service dispatch.

See [`mcp_server/calibguard_mcp.py`](mcp_server/calibguard_mcp.py) and the
[Westgard QC auditor skill](skills/westgard-qc-auditor/SKILL.md) for the
implementation and agent workflow.

## Team & AI Disclosure

Team CODEHUNTERS (GCET): Aryan Kumar Gupta (team lead), Alaukik Mishra, Ashish Prajapati, Ashmit Jaiswal.

AI tools (including GitHub Copilot) were used for code assistance, debugging and documentation during development. The problem selection, system design, Westgard QC logic, testing and final decisions were done by the team. All demo data is synthetic.
