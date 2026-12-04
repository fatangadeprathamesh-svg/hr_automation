# Month-End HR Self-Audit Assistant

[![CI](https://github.com/fatangadeprathamesh-svg/hr_automation/actions/workflows/ci.yml/badge.svg)](https://github.com/fatangadeprathamesh-svg/hr_automation/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)

> An employee-centric, deterministic, privacy-first month-end audit, autonomous close engine, and compliance platform designed to eliminate payroll discrepancies, expense errors, and compliance blockers before monthly financial close.

> [!TIP]
> ### 🏆 Live Demo & Quick Login Credentials for Judges & Evaluators
> - **Live Web App (Single Link — Frontend + Backend):** ** https://hr-audit-backend.onrender.com **
> - **Local Dev URL:** `http://localhost:3000/login`
>
> All visitors start at **`/login`**. Use any of the 4 pre-seeded role accounts below (or click the **Quick Persona Pre-fills** buttons on the login card), enter the password, and verify with the **DEV OTP code `123456`**:
>
> | Role | Email | Password | DEV OTP Code | Landing Page After Login |
> |:---|:---|:---:|:---:|:---|
> | **Employee** (Alice Employee) | `alice@company.com` | `Password123!` | `123456` | `/employee` |
> | **Manager** (Bob Manager) | `bob@company.com` | `Password123!` | `123456` | `/manager` |
> | **HR Admin** (Carol HR Admin) | `carol@company.com` | `Password123!` | `123456` | `/hr` |
> | **IC Member** (Irene IC Member) | `irene@company.com` | `Password123!` | `123456` | `/duties` *(POSH isolated)* |
>
> **3-Step Walkthrough:** Open **https://hr-audit-backend.onrender.com** $\rightarrow$ Pick a persona (or enter email + `Password123!`) $\rightarrow$ Enter OTP **`123456`** on the verification screen.
> *(Note: Hosted on Render's Free plan — if the site was idle, the first load may take ~30 seconds to wake up.)*

---

## Autonomous Month-End Close

After startup seeding (300 employees, 13,263 records across October 2026), the system automatically runs one idempotent **`Initial automated close`** (actor: `system`, recorded in the SHA-256 ledger) plus the 10 duty bots so HR immediately sees populated Close Run, Auto-Resolved, Decisions, Impact, Alerts, and Duties views.

> [!NOTE]
> All measurements below were measured directly on a fresh SQLite database using the bundled **synthetic** dataset (`sample-data/hr_audit_demo_oct.csv` vs. `sample-data/hr_audit_demo_oct_ground_truth.csv`).

### Measured Close Run Summary (`2026-10`, Synthetic Dataset)

| Metric | Measured Value | Notes |
|:---|:---:|:---|
| **Close Run Duration** | **9.74s** | 7 sequential idempotent steps with 3x retry |
| **Exceptions Found** | **329** | After deduplicating `LEAVE_CONFLICT` to 1 per employee-day |
| **Auto-Resolved** | **96 (29.2%)** | `MISSING_PUNCH` (approved 6–9.5h TS), `HOURS_MISMATCH` ($\le$ 60m approved TS), duplicate later `DUPLICATE_CLAIM` |
| **Chased / Escalated Tracked** | **233** | Routed to Employee $\rightarrow$ Manager $\rightarrow$ HR SLA timers |
| **Left for Human Decisions** | **107** | Policy exceptions + non-auto-resolvable items |
| **Pre-Payroll Gate (Ready vs. Held)** | **132 Ready / 168 Held** | 300 employees total; carved out cleanly in PDF + JSON packs |
| **Estimated Time Saved** | **384.0 min (6.4h)** | **ASSUMPTION (editable in UI):** `4.0` minutes saved per auto-resolved exception (`96 * 4.0`) |

### Per-Rule Precision & Recall vs. Synthetic October Ground Truth

| Rule ID | Ground Truth | Detected | TP | FP | FN | Precision | Recall | Explanation |
|:---|:---:|:---:|:---:|:---:|:---:|:---:|:---:|:---|
| `MISSING_PUNCH` | 90 | 90 | 90 | 0 | 0 | **1.0000** | **1.0000** | Exact detection of unpaired clock-in / clock-out punches |
| `PENDING_APPROVAL` | 107 | 107 | 107 | 0 | 0 | **1.0000** | **1.0000** | Matches case-insensitive/trimmed unapproved timesheets |
| `OVERTIME_NO_APPROVAL` | 52 | 52 | 52 | 0 | 0 | **1.0000** | **1.0000** | Flags $> 9.5\text{h}$ without `overtime_approved = Y` |
| `MISSING_RECEIPT` | 5 | 5 | 5 | 0 | 0 | **1.0000** | **1.0000** | Flags missing receipts for claims $\ge \$25$ |
| `DUPLICATE_CLAIM` | 5 | 5 | 5 | 0 | 0 | **1.0000** | **1.0000** | Flags later identical claims only (`original` preserved) |
| `OVER_LIMIT_CLAIM` | 4 | 4 | 4 | 0 | 0 | **1.0000** | **1.0000** | Flags claims exceeding category ceiling |
| `LEAVE_CONFLICT` | 5 | 5 | 5 | 0 | 0 | **1.0000** | **1.0000** | Deduplicated to 1 finding per conflicting employee-day |
| `HOURS_MISMATCH` | 66 | 61 | 61 | 0 | 5 | **1.0000** | **0.9242** | 5 synthetic misses (`TIM-032573`, `TIM-033309`, `TIM-033725`, `TIM-034062`, `TIM-035606`): badge hours ($8.67$–$9.40\text{h}$) with `overtime_approved=N` are capped to $8.0\text{h}$, putting `7.52`–`8.02h` timesheets within $\le 30\text{m}$ of `8.0h` |

---

## 1. Executive Summary & Core Principles

The **Month-End HR Self-Audit Assistant** empowers employees, managers, and HR administrators to verify and reconcile attendance punches, timesheet hours, expense claims, leave records, and compliance documentation prior to month-end payroll submission.

Unlike traditional surveillance tools or subjective grading algorithms, this system is governed by strict ethical and operational design principles:
- **100% Deterministic Rule Engine**: Every audit decision is evaluated by reproducible code with exact threshold comparison.
- **Strict 4-Outcome Evaluation Matrix**: Every check outputs one of `pass`, `fail`, `unknown`, or `not_applicable`.
- **Zero False Accusations (Data Health Safeguard)**: Missing, corrupted, or incomplete upstream data is classified as `unknown` (`is_data_health_issue=True`) and flagged to IT/HR Operations—it is **never** attributed as an employee infraction.
- **Anti-Surveillance & Anti-Grading Guarantee**: The system measures data completeness and compliance readiness only. It **never** computes productivity scores, keystroke metrics, employee rankings, or punitive surveillance metrics.
- **Provider-Agnostic Auxiliary LLM**: Generative AI is strictly auxiliary (used only for plain-English rule explanations, correction drafting assistance, and executive briefings) with automated PII sanitization and offline deterministic fallback templates.
- **Tamper-Evident Ledger**: Every correction decision and submission is sealed with cryptographic SHA-256 hash chaining (`prev_hash` $\rightarrow$ `record_hash`).

```
+---------------------------------------------------------------------------------------------------+
|                                          USER INTERFACES                                          |
|  [React 18 + Vite]  -  Employee Dashboard  |  Manager Review  |  HR Admin Console  |  Duties Hub   |
+-------------------------------------------------+-------------------------------------------------+
                                                  | REST API (HTTP Bearer + httpOnly Cookies)
+-------------------------------------------------v-------------------------------------------------+
|                                       FASTAPI BACKEND CORE                                        |
|  +-----------------------------+  +------------------------------+  +---------------------------+ |
|  | Authentication & RBAC       |  | Deterministic Rules Engine   |  | Corrections State Machine | |
|  | (Employee/Manager/HR/IC)    |  | (9 Core Policy Rules)        |  | & Concurrency Lock (409)  | |
|  +-----------------------------+  +------------------------------+  +---------------------------+ |
|  +-----------------------------+  +------------------------------+  +---------------------------+ |
|  | Master CSV Importer         |  | Real-Time Sync &             |  | Cryptographic SHA-256     | |
|  | (55/61 Cols, Streaming)    |  | Fast Aggregations Layer      |  | Audit Ledger              | |
|  +-----------------------------+  +------------------------------+  +---------------------------+ |
|  +-----------------------------+  +------------------------------+  +---------------------------+ |
|  | Auxiliary LLM Layer         |  | Statutory Duties Engine      |  | Submission Packager       | |
|  | (Zero-PII Scrubbing)       |  | & POSH Isolation             |  | & Dual Payroll/Fin Export | |
|  +-----------------------------+  +------------------------------+  +---------------------------+ |
+-------------------------------------------------+-------------------------------------------------+
                                                  | SQLAlchemy 2.0 ORM (WAL Mode)
+-------------------------------------------------v-------------------------------------------------+
|                                         PERSISTENCE LAYER                                         |
|                 SQLite (Local Development with WAL) / PostgreSQL + Alembic                        |
+-------------------------------------------------+-------------------------------------------------+
                                                  | Webhooks & Automation
+-------------------------------------------------v-------------------------------------------------+
|                                         n8n WORKFLOW ENGINE                                       |
|     A: Audit Reminders  |  B: Ingestion Sync  |  C: Review Alerts  |  D: Dual Controlled Export   |
+---------------------------------------------------------------------------------------------------+
```

---

## 2. Complete Delivery & Feature Audit Trail

| Phase / Release | Component | Key Accomplishments & Deliverables |
|:---:|:---|:---|
| **Phase 0** | Baseline & Recovery | Python 3.11+, Node 18+, virtualenv setup, `.env` baseline, no-docker recovery. |
| **Phase 1** | Frontend Shell | React 18, Tailwind CSS, sliding orange blade authentication, 6-digit OTP UI, employee dashboard. |
| **Phase 2** | Financial Dashboard | Recharts expense breakdown, dynamic readiness ring, blocker drawer, responsive grid. |
| **Phase 3** | Database Architecture | 16 Alembic tables, UUID keys, effective-dated policy versions (`POLICY-2026.1`, `POLICY-2026.2`), 30-employee seed dataset. |
| **Phase 4** | Rules Engine v1 | `MISSING_PUNCH`, `HOURS_MISMATCH`, `MISSING_RECEIPT`, 50 unit tests, data health guards. |
| **Phase 5** | Corrections & Ledger | Corrections state machine (`requested` $\rightarrow$ `approved`/`rejected`), optimistic locking (409), dual export, SHA-256 hash-chained ledger. |
| **Phase 6** | Auth & Security | bcrypt passwords, 10m email OTP, Google SSO OAuth2, httpOnly cookies, RBAC, rate limiting. |
| **Phase 7** | n8n Automation | Blueprints Workflows A–E, zero hardcoded credentials, 5-step controlled export integration tests. |
| **Phase 8** | Rules Engine v2 | `LEAVE_CONFLICT`, `DUPLICATE_CLAIM`, `OVER_LIMIT_CLAIM`, `UNAPPROVED_OVERTIME`, `PENDING_APPROVALS`, `EXPIRING_DOCUMENTS`. |
| **Phase 9** | Auxiliary AI Layer | Plain-English explainers, correction drafting assist, HR executive summary, PII scrub, offline fallback. |
| **Phase 10**| Benchmark & Ground Truth | Labeled unit benchmark (28 synthetic cases), evaluation script (`evaluate_rules.py`), and October 300-employee ground-truth comparison. |
| **Sprint 11**| Master Data Importer | Scalable 55-to-61 column CSV bulk ingestion (78,759 rows), chunked streaming upload, server-side paginated record viewer, rejected rows CSV export. |
| **Sprint 12**| Enterprise RBAC & Duties | 4 discrete roles (Employee, Manager, HR Admin, IC Member), role-scoped navigation, IC Member POSH isolation, 12 statutory duties hub. |
| **Sprint 13**| UI/UX Centering & Theme | Graphite & Ice Blue theme tokens, symmetrical layout centering, accessible eye toggle for passwords, auto-dismissing role notices. |
| **Sprint 14**| Data Sync & Latency Fix | Resolved `EMP0001` vs `EMP001` mapping, fixed Manager crash, optimized SQL aggregations (slashed query time from 4.4s to 0.39s), eliminated tab-switching delay with throttled background refresh. |
| **Sprint 15**| Auth Hardening & Real Contacts | Login-first `sessionStorage` sessions validated via `GET /api/auth/me`, strict role routing & `strictPort: 3000`, backend `DEV_OTP_CODE=123456` single source of truth, and centralized MIT Academy of Engineering team contact config. |
| **Phase 11 (B1)**| Autonomous Month-End Close | 7-step idempotent Close Run engine with 3x retry & resume, safe reversible auto-resolution playbooks + Undo, SLA escalation timers (with DEV Demo Timers), ranked HR Decisions Queue, Pre-Payroll Gate (Ready vs Held packs), Impact & Ground-Truth Accuracy metrics, Header Alerts Bell, locally compiled Tailwind CSS v3 bundle, MIT License, and GitHub Actions CI. |

---

## 3. Core Features & Capabilities

### A. Role-Based Dashboards & Access Control (RBAC)
The application enforces strict server-side and client-side isolation for 4 distinct personas:
1. **Employee Dashboard (`/employee`)**:
   - Displays deterministic month-end audit readiness percentage (e.g. 90.9%).
   - Displays real-time counts for Blocking Issues, Warning Flags, and Resolved Items.
   - Interactive Findings Table with **Explain** (plain-English AI explainer) and **Correct** (policy correction submission modal).
   - Historical readiness trend chart and open issues by category breakdown.
   - Month-end Freeze & Submit button (enabled strictly when 0 blockers remain).
2. **Manager Dashboard (`/manager`)**:
   - Review pending employee correction requests (timesheet punch adjustments, unreceipted claims, leave conflicts).
   - Approvals workflow: mark approved/rejected with mandatory managerial reason, incrementing record versions.
   - Team Readiness overview across all direct reports (team members count, average readiness, open blockers).
   - Weekly approvals velocity chart.
3. **HR Admin Console (`/hr`)**:
   - Company-wide compliance metrics across all active employees.
   - Submission donut chart (Submitted vs. Pending).
   - Issues by Policy Rule breakdown and top recurring issues ranking.
   - Submissions review and dual export packaging (Payroll and Finance export files).
   - AI Executive Month-End Briefing with data health completeness indicators.
4. **IC Member Duties Portal (`/duties`)**:
   - Dedicated access for Internal Committee (POSH) members.
   - Strictly isolated to POSH compliance records (`/duties/posh`); access to other employee attendance, payroll, or duties is strictly forbidden (HTTP 403).

### B. Master HR CSV Ingestion Pipeline (`/data-import`)
- **Backward-Compatible Schema**: Supports legacy 55-column enterprise master files and modern 61-column extended files (adding `email`, `project_code`, `amount`, `expense_category`, `receipt_attached`, `overtime_approved`).
- **Streaming Background Processing**: Streams chunks directly to disk without memory exhaustion, supporting files up to 200MB+.
- **Database Safety & Chunking**: Utilizes parameterized batches of $\le 400$ rows per statement to stay well within SQLite variable limits and prevent database lock timeouts.
- **Atomic UPSERT & Mapping**: Automatically normalizes and upserts rows into operational tables:
  - `employees` (employee profiles and reporting hierarchy)
  - `attendance` (clock-in, clock-out, total hours, overtime status)
  - `timesheets` (logged hours, approval states)
  - `expense_claims` (categories, claim dates, amounts, receipts)
  - `leaves` (leave requests and balances)
- **Automatic Audit Trigger**: Automatically runs deterministic evaluation across all imported employees upon completion, populating audit runs and findings instantly.
- **Records Viewer**: Server-side paginated table with filtering by record type, department, date range, and full-text search, with one-click rejected rows CSV download.

### C. Performance Optimizations & Tab Latency Architecture
- **Fast SQL Aggregations**: Replaced heavy ORM model instantiation (which loaded 20,000+ objects into Python memory) with SQL `GROUP BY` and `CASE` aggregation in `get_hr_metrics`, cutting query times from **4.365s to 0.39s (over 10x faster)**.
- **Indexed Period Lookups & Caching**: Audit periods are resolved in $< 1\text{ms}$ via indexed `AuditRun.period.distinct()` with an in-memory 60-second TTL cache on the backend and 30-second cache in the frontend.
- **Tab Switching Cooldown**: Replaced unthrottled `focus` listeners with a 30-second ref cooldown and silent background update mode (`isBackground = true`), completely eliminating screen flashing, skeleton loader wipes, and multi-request queuing.

### D. UI/UX & Design Tokens (Graphite & Ice Blue)
- **Design Tokens**: Standardized CSS variables for dark and light modes:
  - `--accent`: `#38BDF8` (Ice Blue)
  - `--accent-hover`: `#0284C7`
  - `--accent-ink`: `#0F172A`
  - `--surface-1`: `#0F172A` (Graphite)
  - `--surface-2`: `#1E293B`
- **Centered Viewport**: Symmetrical padding across all viewports (`md:pl-28 md:pr-28`) ensures content is centered without left-tilting.
- **Accessible Password Controls**: Interactive show/hide toggle inside Sign In and Sign Up fields with proper ARIA attributes, keyboard focus, and contrast compliance ($\ge 3:1$).
- **Production-Compiled Tailwind CSS**: Compiled locally at build time via Tailwind CSS v3 + PostCSS (`frontend/tailwind.config.js`), eliminating runtime external CDN downloads on cold/Incognito page loads.

### E. Autonomous Month-End Close Engine (`/close-run`) & Alerts Bell
- **7-Step Deterministic Orchestration**: Background Close Run state machine executing (1) Data Health Check $\rightarrow$ (2) Deterministic Audit Engine $\rightarrow$ (3) Safe Auto-Resolution Playbooks $\rightarrow$ (4) Automated Chase Notifications $\rightarrow$ (5) SLA Escalation Timers $\rightarrow$ (6) Pre-Payroll Gate Carve-out $\rightarrow$ (7) Signed SHA-256 Close Pack Generation, with 3x step retries, resume-from-failure, and period idempotency.
- **Reversible Auto-Resolution Playbooks**: Safely auto-resolves only low-risk items (`MISSING_PUNCH` with approved 6–9.5h same-day timesheet, `HOURS_MISMATCH` $\le$ 60 min on approved timesheet, and duplicate later `DUPLICATE_CLAIM` rows) while preserving maker-checker separation (`MISSING_RECEIPT`, `OVER_LIMIT_CLAIM`, `UNAPPROVED_OVERTIME`, `PENDING_APPROVALS`, and `LEAVE_CONFLICT` are never auto-approved). Every auto-action records JSON evidence, writes an audit ledger entry, and supports 1-click **Undo** by HR.
- **SLA Escalation & Ranked HR Decisions Queue**: Automatic Employee (24h) $\rightarrow$ Manager (24h) $\rightarrow$ HR escalation (plus an explicit DEV-only **Demo Timers (1m)** switch), feeding an HR queue ranked by financial amount at risk and age with Approve / Reject actions.
- **Pre-Payroll Gate & Dual Export**: Separates employees with zero blockers (`Ready for Payroll`) from blocked staff (`Held Back` with specific rule reasons) and emits signed PDF + JSON payroll packs.
- **Impact & Accuracy Analytics**: Live DB-computed automation savings (with editable minutes-saved assumption) and per-rule Precision / Recall verification against ground-truth CSV (`hr_audit_demo_oct_ground_truth.csv`).
- **Header Alerts Bell (`/api/alerts`)**: Real-time monitoring for stale imports, rejected-row spikes ($>5\%$), stuck steps ($>10$ min), SLA breaches, SHA-256 ledger integrity verification, and close-cutoff blocker forecast.

---

## 4. Deterministic Rules Engine Specification

The system evaluates 9 deterministic rules against operational employee records:

| Rule ID | Name | Monitored Condition | Default Threshold | Fail Severity |
|:---|:---|:---|:---|:---:|
| `MISSING_PUNCH` | Unpaired Punches | Clock-in without clock-out or vice-versa | 0 unpaired punches | `blocking` |
| `HOURS_MISMATCH` | Hours Discrepancy | Variance between timesheet hours and badge punch duration | 30 minutes | `blocking` |
| `MISSING_RECEIPT` | Unreceipted Expense | Expense claim lacking receipt attachment | $\ge \$25.00$ | `blocking` |
| `LEAVE_CONFLICT` | Leave Overlap | Attendance punches or timesheets on approved leave days | 0h (full day) / 4.5h (half day) | `blocking` / `warning` |
| `DUPLICATE_CLAIM` | Duplicate Expense | Identical receipt reference or (date + amount + merchant) | Exact match | `blocking` |
| `OVER_LIMIT_CLAIM` | Expense Cap Exceeded | Claim amount exceeding policy category limits | Category ceiling | `blocking` |
| `UNAPPROVED_OVERTIME` | Overtime Compliance | Overtime logged without explicit manager approval | > 0 overtime hours | `warning` / `blocking` |
| `PENDING_APPROVALS` | Pending Workflow Items| Timesheets or expenses awaiting managerial sign-off | 0 pending at close | `blocking` |
| `EXPIRING_DOCUMENTS` | Compliance Expiry | Passports, visas, work permits nearing expiration | 60 days (warning), 30 days (blocking) | `warning` / `blocking` |

### 4-Outcome Evaluation Matrix
1. **`PASS`**: Data conforms strictly to policy requirements.
2. **`FAIL`**: Valid discrepancy detected requiring employee correction or manager review.
3. **`UNKNOWN`**: Upstream feed incomplete, corrupted, or truncated (`is_data_health_issue=True`). **Never blamed on the employee.**
4. **`NOT_APPLICABLE`**: Record category not present for this employee in the evaluated cycle.

---

## 5. Dataset & Micro-Benchmark Verification

The rule engine is verified against both the 28-case synthetic unit micro-benchmark (`evaluation/ground_truth_dataset.json`, `evaluation/benchmark_report.json`) and the 300-employee October synthetic dataset (`sample-data/hr_audit_demo_oct.csv`, `sample-data/hr_audit_demo_oct_ground_truth.csv`, results in the [Autonomous Month-End Close](#autonomous-month-end-close) table above):

```
================================================================================
 MONTH-END HR SELF-AUDIT ASSISTANT - 28-CASE UNIT MICRO-BENCHMARK
================================================================================
Rules Evaluated:         9
Total Test Cases:        28 (synthetic unit cases only)
--------------------------------------------------------------------------------
Micro-Benchmark Precision: 14/14 TP, 0 FP
Micro-Benchmark Recall:    14/14 TP, 0 FN
Data Health Handling:      3/3
--------------------------------------------------------------------------------
See "Autonomous Month-End Close" above for 300-employee October dataset metrics.
```

---

## 6. Quickstart & Local Setup Guide (Windows PowerShell)

### Prerequisites
- Python 3.11 or higher
- Node.js 18 or higher & npm
- Git

### Step 1: Backend Setup
```powershell
# Clone repository and navigate to backend directory
cd hr_automation\backend

# Copy .env.example (uses local SQLite by default and DEV OTP 123456)
Copy-Item ..\.env.example .env

# Create virtual environment and activate
python -m venv venv
.\venv\Scripts\Activate.ps1

# Install backend dependencies
pip install -r requirements.txt

# Run migrations
alembic upgrade head

# Start backend server manually (runs on http://127.0.0.1:8000)
uvicorn app.main:app --host 127.0.0.1 --port 8000
```

### Step 2: Frontend Setup (Separate Terminal)
```powershell
# From repository root, navigate to frontend directory
cd hr_automation\frontend

# Install frontend dependencies
npm install

# Start development server (strictly pinned to http://localhost:3000 via strictPort: true)
npm run dev
```

Open **`http://localhost:3000`** in your browser. Visitors always start at **`/login`**, and sessions are tab-scoped (`sessionStorage`) and validated against `GET /api/auth/me`.

---

## 7. Demo Accounts, Password & OTP Guide (For Judges)

Every visitor opens at **`/login`**. Sessions are stored per browser tab (`sessionStorage`) and validated against `GET /api/auth/me`.

| Role | Persona Name | Linked ID | Email | Password | DEV OTP Code | Allowed Dashboards & Permissions |
|:---|:---|:---:|:---|:---:|:---:|:---|
| **Employee** | Alice Employee | `EMP0001` | `alice@company.com` | `Password123!` | `123456` | `/employee`, `/duties` (own tasks). View personal readiness, review flags, submit corrections. |
| **Manager** | Bob Manager | `EMP0002` | `bob@company.com` | `Password123!` | `123456` | `/manager`, `/duties`, `/audit-log`. Review direct reports, approve/reject corrections. |
| **HR Admin** | Carol HR Admin | `EMP0003` | `carol@company.com` | `Password123!` | `123456` | `/hr`, `/data-import`, `/audit-log`, `/duties`. Full org metrics, master CSV ingestion, dual export. |
| **IC Member** | Irene IC Member | `EMP0004` | `irene@company.com` | `Password123!` | `123456` | `/duties`, `/duties/posh`. Strictly isolated to POSH inquiry registers, complaints, and annual reports. |

*(Legacy email aliases `alice@example.com`, `bob.manager@example.com`, `carol.hr@example.com`, and `irene.ic@example.com` also use the same password `Password123!` and OTP `123456` in DEV mode.)*

- **How OTP works in DEV mode (`ENVIRONMENT=development` or `APP_ENV=dev`):** The backend reads `DEV_OTP_CODE` from `backend/.env` (default **`123456`**) as the single source of truth, displays **`123456`** in the verification banner, and returns the same code on **Resend code**.
- **How OTP works outside DEV mode (`ENVIRONMENT=production` or `APP_ENV=production`):** The system generates a random expiring 6-digit code, hides the DEV banner, never logs or exposes any OTP code in API responses, and rejects `123456`.
- **Role Switching:** Once logged in during development mode, you can also switch personas from the TopBar dropdown, or sign out to test another persona from `/login`.

---

## 8. Complete API Reference

| Method | Endpoint | Access Role | Description |
|:---|:---|:---:|:---|
| **Authentication** | | | |
| `GET` | `/api/auth/mode` | Public | Reports DEV auth mode status (returns `dev_code` in DEV mode only). |
| `POST` | `/api/auth/login` | Public | Email and password login challenge. |
| `POST` | `/api/auth/verify-otp` | Public | Validates 6-digit OTP code (`123456` in DEV mode) and mints JWT + httpOnly cookie. |
| `POST` | `/api/auth/resend-otp` | Public | Issues/refreshes OTP respecting 60-second cooldown. |
| `GET` | `/api/auth/me` | Authenticated | Validates token/cookie and returns authoritative persona profile & role. |
| `POST` | `/api/auth/logout` | Authenticated | Clears session cookie and client session state. |
| **Audit & Readiness** | | | |
| `GET` | `/api/audit/periods` | Authenticated | Returns list of available audit periods (e.g. `2026-10`). |
| `GET` | `/employees/me/readiness` | Employee | Returns personal audit readiness percentage, blockers, and flags. |
| `GET` | `/api/audit/manager-metrics`| Manager / HR | Returns team members, pending review count, and open blockers. |
| `GET` | `/api/audit/hr-metrics` | HR Admin | Returns company-wide compliance metrics, donuts, and rule stats. |
| `POST` | `/api/audit/re-run` | HR Admin | Triggers deterministic audit evaluation across all employees. |
| `GET` | `/api/sync/status` | Authenticated | Returns unified live data sync status across all tables. |
| **Autonomous Close Run & Alerts** | | | |
| `POST` | `/api/close-runs` | HR Admin / Service | Starts an idempotent 7-step month-end close run for a period. |
| `GET` | `/api/close-runs` | HR Admin / Service | Lists close run history with step counts and durations. |
| `GET` | `/api/close-runs/{id}` | HR Admin / Service | Returns live step progress, retry counts, and run summary. |
| `POST` | `/api/close-runs/{id}/retry` | HR Admin / Service | Resumes a failed close run from the failed step. |
| `GET` | `/api/close-runs/period/{period}/auto-resolved` | HR Admin / Service | Lists reversible auto-resolutions with JSON evidence. |
| `POST` | `/api/auto-resolutions/{id}/undo` | HR Admin / Service | Reverts an auto-resolution and restores prior operational state. |
| `GET/POST` | `/api/close-runs/period/{period}/decisions` | HR Admin / Service | Lists ranked HR decisions queue and records Approve/Reject sign-off. |
| `GET` | `/api/close-runs/{id}/pack` | HR Admin / Service | Returns Pre-Payroll Gate ready vs. held employee split and SHA-256 digest. |
| `GET` | `/api/close-runs/period/{period}/impact` | HR Admin / Service | Computes DB impact metrics and ground-truth per-rule precision/recall. |
| `GET` | `/api/alerts` | HR Admin / Service | Evaluates stale data, rejected spikes, SLA breaches, ledger verify, and forecast. |
| `GET` | `/api/notifications/my` | Authenticated | Returns role-scoped in-app chase notifications for Employee/Manager/HR. |
| **Corrections & Workflow** | | | |
| `POST` | `/corrections` | Employee | Submits a proposed correction with employee justification. |
| `GET` | `/corrections/pending` | Manager / HR | Lists pending corrections awaiting manager review. |
| `POST` | `/corrections/{id}/review` | Manager / HR | Signs off (approves or rejects) a correction with reasoning. |
| `POST` | `/submissions` | Employee | Packages and freezes month-end audit pack (requires 0 blockers). |
| **Master HR Uploads** | | | |
| `POST` | `/api/uploads` | HR Admin | Streaming chunked upload of 55/61-column master HR CSV file. |
| `GET` | `/api/uploads` | HR Admin | Returns upload batch history and processing durations. |
| `GET` | `/api/uploads/{id}` | HR Admin | Retrieves live ingestion progress and pipeline stage statuses. |
| `GET` | `/api/uploads/{id}/rejected`| HR Admin | Retrieves rejected rows with reasons; format=csv downloads file. |
| `GET` | `/api/records` | HR Admin | Server-side paginated records viewer with search and filtering. |
| `GET` | `/api/stats` | HR Admin | Returns row counts by record type and key operational totals. |
| `POST` | `/api/admin/reset-data` | HR Admin | Safely purges ingested data to genesis state while preserving accounts. |
| **Auxiliary AI Layer** | | | |
| `POST` | `/api/ai/explain` | Authenticated | Plain-English forensic explanation of a flagged policy rule. |
| `POST` | `/api/ai/draft-correction` | Authenticated | Assistive AI drafting for professional correction justifications. |
| `POST` | `/api/ai/hr-summary` | HR Admin | Generates statistical month-end compliance briefing for leadership. |
| **Statutory Duties & POSH**| | | |
| `GET` | `/api/duties/hub` | Authenticated | Returns permitted statutory compliance modules for the active role. |
| `GET` | `/api/duties/{key}` | Authenticated | Returns duty detail (POSH strictly isolated for IC members). |
| `GET` | `/audit-events` | Manager / HR | Cryptographically ordered SHA-256 audit ledger log. |

---

## 9. Security, Privacy & Integrity Guarantees

1. **Zero-PII Prompts**: The auxiliary LLM engine processes only anonymized identifiers, dates, and amounts. Names, email addresses, and national IDs are sanitized before prompt formatting.
2. **Deterministic Offline Fallbacks**: If external LLM APIs time out or fail, the application generates deterministic template text without failing user actions.
3. **No Surveillance Metrics**: Strict design constraint against screen recording, active-window timing, keystroke counting, or productivity ranking.
4. **Optimistic Locking (HTTP 409)**: Corrections enforce `original_record_version` concurrency checks. Concurrent updates return HTTP 409 Conflict with state diffs.
5. **Cryptographic Audit Ledger**: Every correction decision generates an immutable record with SHA-256 hash chaining:
   $$\text{record\_hash} = \text{SHA256}(\text{prev\_hash} + \text{correction\_id} + \text{reviewer\_id} + \text{decision} + \text{timestamp})$$

---

## 10. Verification Suite

Execute the automated system verification tests at any time:

```powershell
# 1. Run Backend Auth, OTP, Consent & RBAC Tests
$env:PYTHONPATH="C:\Users\Dell\Downloads\hr-self-audit;C:\Users\Dell\Downloads\hr-self-audit\backend"
.\backend\venv\Scripts\python.exe -m pytest backend\tests\test_stage6_auth.py backend\tests\test_cookie_consent.py backend\tests\test_dev_auth_and_sync.py backend\tests\test_role_rbac_and_sync.py -v

# 2. Run Frontend Session/Auth & Cookie Consent Tests
npm --prefix frontend run test:auth
npm --prefix frontend run test:consent

# 3. Run Comprehensive System Verification (Readiness, Manager, HR, Sync, POSH)
python backend/tests/verify_all.py

# 4. Run Master Dataset Precision & Recall Verification
python backend/tests/test_dataset_verification.py

# 5. Build Frontend Production Bundle
npm --prefix frontend run build
```

---

## 11. Cloud Deployment Guide

The repository includes pre-configured deployment manifests for **Render**, **Vercel**, and **Railway**.

### Option A: One-Click Full-Stack Deployment on Render (Recommended)

Click the link below to deploy both the Python FastAPI backend and Vite React frontend with a single click via Render Blueprints (`render.yaml`):

[![Deploy to Render](https://render.com/images/deploy-to-render-button.svg)](https://render.com/deploy?repo=https://github.com/fatangadeprathamesh-svg/hr_automation)

**Live Deployed Application:** **https://hr-audit-backend.onrender.com**

**Direct Deployment URL:**  
`https://render.com/deploy?repo=https://github.com/fatangadeprathamesh-svg/hr_automation`

Render will automatically provision:
- **`hr-audit-backend`**: Unified Python 3.11 + Node build service (`render.yaml`) that builds the React 18 SPA (`frontend/dist`) and serves both the frontend UI and FastAPI REST API from **one single URL** (`https://hr-audit-backend.onrender.com`).

### Option B: Deploy Frontend to Vercel

1. Go to [vercel.com/new](https://vercel.com/new) and import `https://github.com/fatangadeprathamesh-svg/hr_automation`.
2. Set **Root Directory** to `frontend`.
3. Add Environment Variable:
   - `VITE_API_BASE`: `<your_deployed_backend_url>`
4. Click **Deploy**. Vercel will automatically apply the pre-configured [`frontend/vercel.json`](frontend/vercel.json) rewrite rules.

### Option C: Deploy with Docker / Railway

Both root and backend include a [`backend/Dockerfile`](backend/Dockerfile) and [`backend/Procfile`](backend/Procfile) for container platforms:
```bash
docker build -t hr-audit-backend backend/
docker run -p 8000:8000 hr-audit-backend
```

### Option D: Connect n8n Workflow Automation (`n8n/workflows/`)

Five n8n workflow blueprints are pre-built in [`n8n/workflows/`](n8n/workflows):
1. **Workflow A (`workflow_a_import_and_audit.json`)** — Feed ingestion (`/imports`) to deterministic audit execution (`/audit-runs`).
2. **Workflow B (`workflow_b_flag_to_notification.json`)** — Deduplicated, zero-PII notification dispatch (`/notifications/check-dedup`, `/notifications/dispatch`).
3. **Workflow C (`workflow_c_correction_to_decision_re_audit.json`)** — Correction submission alert & post-approval re-audit trigger.
4. **Workflow D (`workflow_d_submission_to_export.json`)** — 5-step controlled export & payroll reconciliation pipeline.
5. **Workflow E (`workflow_e_crustdata_enrichment_optional.json`)** — Optional external enrichment sidecar.

Import those JSON files into your local or cloud **n8n** instance and set two n8n environment variables:
- `HR_AUDIT_BACKEND_URL` = your local or deployed backend URL (e.g. `https://hr-audit-backend.onrender.com`, defaults to `http://backend:8000` in Docker)
- `N8N_SERVICE_API_KEY` = matching backend service key (`X-Service-Key` header)

---

## 12. Project Team Contact

Contact details for the frontend legal/contact pages are managed centrally in [`frontend/src/config/contact.js`](frontend/src/config/contact.js):

- **Team email:** `vaishanavinair161@gmail.com`, `fatangadeprathamesh@gmail.com`
- **Team phone:** `+91 83800 82061`, `+91 87670 86434`
- **Campus address:** `MIT Academy of Engineering, Dehu Phata, Alandi (D), Pune - 412105, Maharashtra, India`

> This is a student hackathon prototype built at MIT Academy of Engineering, Alandi, Pune. Questions, data-correction or deletion requests are handled by the team contacts above, and we aim to reply within 3 working days. All data in this prototype is fictional or synthetic.


