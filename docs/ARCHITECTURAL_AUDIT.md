# Comprehensive Architectural Audit & System Reconnaissance Report: `wes-vendor`

**Target System**: Wener Trading Company Internal Procurement Web Application (`wes-vendor`)  
**Workspace Path**: `/home/muhts/dev/Codes/wes-vendor`  
**Current Branch**: `vps-deployment` (HEAD Commit: `dfd9a404e086fdc603ca2ee8cb3b4296f5f7092f`)  
**Audit Author**: Architectural Reconnaissance Team (Synthesized by Worker M2)  
**Date of Audit**: 2026-11-15  
**Integrity Mode**: Non-Destructive / Read-Only Inspection  
**Test Suite Status**: 115 Passed / 0 Failed (`./.venv/bin/pytest`)  
**Repository State**: Clean working tree (`git status --porcelain` verified)  

---

## Table of Contents
1. [Section A: Executive Summary](#section-a-executive-summary)
   - 1.1 Purpose & Scope of Audit
   - 1.2 System Purpose & High-Level Architecture
   - 1.3 Component Interactions & System Topology
   - 1.4 Current Codebase State & Evolution
   - 1.5 Key Strengths & Operational Maturity
   - 1.6 Top Architectural Concerns & Immediate Risks
2. [Section B: Architecture Map](#section-b-architecture-map)
   - 2.1 High-Level Architecture Diagram
   - 2.2 Frontend Tier Architecture
   - 2.3 Backend Tier Architecture
   - 2.4 Database & Data Tier Architecture
   - 2.5 Entity-Relationship Model & Schema Diagram
   - 2.6 Shared Utilities & External Integrations
   - 2.7 Infrastructure & Deployment Topology
3. [Section C: Feature Inventory](#section-c-feature-inventory)
4. [Section D: Communication & Data Flow (Core User Journeys)](#section-d-communication--data-flow-core-user-journeys)
   - 4.1 Flow 1: Requisition Creation & Multi-Supplier RFQ Email Dispatch
   - 4.2 Flow 2: External Supplier Quotation Submission Portal
   - 4.3 Flow 3: Management Quotation Review, Comparison Matrix & V2 Negotiation Dispatch
   - 4.4 Flow 4: Winner Selection, Requisition Award & Work Order Issuance
   - 4.5 Flow 5: Goods Receiving, Tabular QC Inspection, Accepted Challan & Ratings
5. [Section E: Infrastructure & Deployment Review](#section-e-infrastructure--deployment-review)
   - 5.1 Strict Demarcation: Verified Facts vs. Unverified Assumptions
   - 5.2 Bare-Metal Ubuntu VPS Deployment Architecture
   - 5.3 Deployment Automation & Scripts
   - 5.4 Containerization Status
   - 5.5 Coolify / PaaS Orchestration Status
   - 5.6 CI/CD Pipelines Status
   - 5.7 Environment Variables, Secrets & Configuration Security
6. [Section F: Technical Debt & Risks Matrix](#section-f-technical-debt--risks-matrix)
   - 6.1 Critical Severity Items
   - 6.2 High Severity Items
   - 6.3 Medium Severity Items
   - 6.4 Low Severity Items
7. [Section G: Prioritized Recommended Improvements](#section-g-prioritized-recommended-improvements)
8. [Section H: Phased Implementation Roadmap](#section-h-phased-implementation-roadmap)
   - 8.1 Phase 1: Critical Security, Startup Sanitization & Concurrency Stabilization
   - 8.2 Phase 2: Schema Migration Modernization & Alembic Async Reactivation
   - 8.3 Phase 3: High-Priority Defect Remediation & Async Performance Optimization
   - 8.4 Phase 4: Frontend Build Pipeline, UI/UX Hardening & AI-Agent Compatibility
   - 8.5 Phase 5: Documentation Synchronization, Packaging & Repository Hygiene
9. [Section I: Missing Information & Unverified Assumptions](#section-i-missing-information--unverified-assumptions)

---

## Section A: Executive Summary

### 1.1 Purpose & Scope of Audit
This architectural audit was conducted under non-destructive constraints to establish an authoritative, comprehensive understanding of the `wes-vendor` application—the internal procurement and supplier management web platform of Wener Trading Company (Bangladesh). The audit evaluated the codebase structure, database layer, server-side and client-side rendering pipelines, infrastructure deployment configuration, technical debt, and documentation accuracy without modifying code, database schemas, or deployment runtime environments.

### 1.2 System Purpose & High-Level Architecture
`wes-vendor` is a server-side rendered (SSR) monolithic enterprise application built using Python 3.11+ and FastAPI. It orchestrates the full procurement lifecycle for physical trading goods:
- Requisition creation via an in-browser spreadsheet canvas.
- Multi-supplier Request for Quotation (RFQ) dispatch with tokenized links and auto-generated PDFs.
- Public, unauthenticated quotation submission portal with mandatory receipt/quotation document uploads.
- Management comparison matrix with procurement blind-mode masking, delta-price calculations, and line-item shortlisting.
- Round 2 (v2) quote negotiations for shortlisted items.
- Award decision management and formal Work Order / Purchase Order issuance with dynamic corporate letterheads.
- Physical goods receipt with tabular Quality Control (QC) inspection, bilingual Accepted Challan (গৃহীত চালান) PDF generation, and automated supplier defect rate ratings.
- Off-portal Cash Purchase logging with receipt image attachment.

### 1.3 Component Interactions & System Topology
The platform operates as a unified monolithic service running on an Ubuntu 22.04 LTS host:
- **Application Server**: Gunicorn managing 4 Uvicorn asynchronous worker processes listening on local port `127.0.0.1:8000`.
- **Reverse Proxy**: Nginx terminating external HTTPS, proxying requests to Uvicorn, and directly serving `/uploads` media files from the filesystem.
- **Database**: PostgreSQL 16 (in production) accessed through async SQLAlchemy 2.0 and the `asyncpg` driver; SQLite (`aiosqlite`) is utilized for local development and the 115-test pytest suite.
- **External Email Gateway**: Resend REST API SDK (`app/email/resend.py`) executing batch transactional emails with PDF attachments via `asyncio.to_thread`.
- **PDF Generation Engine**: WeasyPrint compiling HTML/CSS templates into A4 print-ready PDF documents incorporating bilingual Bengali/English fonts (`Noto Sans Bengali`, `SolaimanLipi`).

### 1.4 Current Codebase State & Evolution
The repository reflects an application that began as a serverless/cloud prototype (Vercel + Supabase Auth + Supabase Storage + Mailgun) and transitioned into an on-premise/VPS monolithic deployment.
- **Backend Footprint**: Approximately 8,680 lines of Python code organized into 15 domain routers (across 13 module namespaces) within `app/`, exposing 75 router endpoints plus 4 root application endpoints (79 total business endpoints).
- **Frontend Footprint**: 40 Jinja2 HTML templates across 13 functional subdirectories (plus root templates) containing 8,447 lines of template markup and client-side JavaScript.
- **Data Footprint**: 15 relational tables managed across 10 model files.
- **Test Suite**: 115 passing tests (7 integration tests, 108 unit tests) in `tests/`, passing in ~4.3 seconds.
- **Documentation Drift**: Significant desynchronization between documentation (`README.md`, `ARCHITECTURE.md`, `CHECKPOINT.md`, `LIFECYCLE.md`) and the actual implementation. Features such as Cash Purchases, dynamic Work Order regeneration, and per-item shortlisting are fully implemented but either unmentioned or marked as pending in documentation.

### 1.5 Key Strengths & Operational Maturity
1. **Domain-Specific Bangladeshi Business Logic**: The platform implements mature localization including Bangladesh Standard Time (BST, UTC+6) formatting, South Asian numbering format (Lakhs and Crores, e.g. `1,00,000.00`), conversion of amounts into Bangla words, and bilingual Accepted Challan documentation.
2. **Robust Multi-Round Negotiation**: The system natively supports iterative procurement workflows, generating distinct v1 and v2 tokenized RFQ cycles, cloning shortlisted item subsets, and maintaining historical quotation records.
3. **High Unit Test Coverage of Core Rules**: Core business rules—including state machine transitions, Bangladeshi number formatting, invoice payable calculations, supplier rating calculations, and user permission hierarchies—are thoroughly covered by 115 automated tests.

### 1.6 Top Architectural Concerns & Immediate Risks
| Risk Area | Severity | Impact |
|---|---|---|
| **Hardcoded Admin Password & Startup User Wipe** | **CRITICAL** | `app/database.py:140-181` forces `admin@wenerbd.com` password to `"pu55inboot$"` and permanently deletes demo user accounts on every application boot. |
| **Multi-Worker Startup DDL Race Condition** | **CRITICAL** | Gunicorn spawns 4 workers; all 4 execute `init_db()` and run `ALTER TABLE` / `CREATE INDEX` concurrently against PostgreSQL, risking lock deadlocks. |
| **Abandoned Alembic Migrations** | **CRITICAL** | `migrations/versions/` is empty; database migrations run as unmanaged ad-hoc raw SQL inside application boot code. |
| **Duplicate Email Dispatch Bug** | **HIGH** | `app/requisitions/routes_receiving.py:367-368` calls `await send_batch([payload])` twice, sending duplicate Accepted Challans. |
| **Documented Negotiation Rejection Email Missing** | **HIGH** | `LIFECYCLE.md` specifies non-shortlisted suppliers receive rejection notices upon starting negotiation; `routes_selection.py` never calls `build_rejection_notification`. |
| **Event-Loop Blocking WeasyPrint Calls** | **HIGH** | WeasyPrint executes synchronously on the main asyncio event loop, blocking all HTTP traffic for 200–800ms per PDF render. |
| **Silent Error Swallowing in UI** | **HIGH** | `base.html` has no `flash-error` rendering block; backend errors redirected with `?error=...` are completely invisible to end users. |
| **Global Spinner Hijacking** | **HIGH** | `apple_spinner.html` intercepts all internal `<a>` tag clicks and covers the screen with `z-[9999]`, breaking AI agents and automated testing. |

---

## Section B: Architecture Map

### 2.1 High-Level Architecture Diagram

```
                                 [External Internet]
                                          │
                    ┌─────────────────────┴─────────────────────┐
                    │                                           │
          [Supplier Browser]                               [Internal Users]
         (Public Quote Portal)                         (Procurement, QC, Mgmt)
                    │                                           │
                    │ HTTPS:443                                 │ HTTPS:443
                    ▼                                           ▼
       ┌──────────────────────────────────────────────────────────────┐
       │                   Nginx 1.18+ Reverse Proxy                  │
       │  - SSL Termination                                           │
       │  - Static Asset Routing (/uploads/ -> /var/wes-vendor/uploads)│
       │  - Reverse Proxy (http://127.0.0.1:8000)                     │
       └──────────────────────────────┬───────────────────────────────┘
                                      │ HTTP / Socket
                                      ▼
       ┌──────────────────────────────────────────────────────────────┐
       │             Gunicorn 22.0.0 (4 Uvicorn Workers)              │
       │                                                              │
       │   FastAPI Web Application (app/main.py)                      │
       │   ├── SessionMiddleware (Signed Cookie, 7-day TTL)           │
       │   ├── Custom Jinja2 Environment (BST, Currency Filters)      │
       │   │                                                          │
       │   ├── Domain Routers (15 Routers / 13 Modules):              │
       │   │   ├── /auth               ├── /quotations                │
       │   │   ├── /requisitions       ├── /decisions                 │
       │   │   ├── /vendor-quote       ├── /work-orders               │
       │   │   ├── /cash-purchases     ├── /reports                   │
       │   │   ├── /vendors            ├── /users                     │
       │   │   ├── /categories         ├── /settings                  │
       │   │   └── /audit                                             │
       │   │                                                          │
       │   ├── Business Services:                                     │
       │   │   ├── State Machine (app/requisitions/service.py)        │
       │   │   ├── Audit Logging (app/audit/service.py)               │
       │   │   ├── Dynamic PDF Engine (WeasyPrint / C-Cairo)          │
       │   │   └── Email Pipeline (Resend REST API Client)            │
       │   │                                                          │
       │   └── Async SQLAlchemy 2.0 ORM                              │
       │       └── Connection Pool (AsyncAdaptedQueuePool, max=15)    │
       └──────────────┬───────────────────────────────┬───────────────┘
                      │                               │
        asyncpg       │                               │ HTTPS REST
        (Port 5432)   ▼                               ▼
       ┌──────────────────────────────┐ ┌──────────────────────────────┐
       │   PostgreSQL 16 Database     │ │      Resend Email API        │
       │  - 15 Relational Tables      │ │  - Batch Transactional HTML  │
       │  - Ad-hoc DDL (init_db)      │ │  - PDF Invoice Attachments   │
       │  - Null/Bcrypt Credentials   │ │  - Real-time CC Resolution   │
       └──────────────────────────────┘ └──────────────────────────────┘
                      ▲
                      │ Filesystem I/O
       ┌──────────────┴──────────────────────────────┐
       │   Local Filesystem Storage (/uploads)       │
       │  - Supplier Quotation Photos / Receipts     │
       │  - Quality Control Delivery Photos          │
       │  - Company Letterhead Templates             │
       │  - Cash Purchase Invoice Slips              │
       └─────────────────────────────────────────────┘
```

### 2.2 Frontend Tier Architecture
- **Rendering Model**: Multi-Page Application (MPA) rendered entirely on the server using FastAPI and Jinja2 (`templates = Jinja2Templates(directory="app/templates")`).
- **Template Organization**: Exactly 40 template files totaling 8,447 lines arranged across 13 functional subdirectories (plus root templates):
  - `templates/` (root): `base.html` (main authenticated frame), `public_base.html` (external vendor layout), `index.html` (dashboard), `resend_health.html`.
  - `templates/auth/`: `login.html`, `signup.html` (orphaned/disabled).
  - `templates/audit/`: `list.html`.
  - `templates/cash_purchases/`: `list.html`, `detail.html`, `form.html`.
  - `templates/categories/`: `list.html`.
  - `templates/components/`: `apple_spinner.html`, `flash.html` (orphaned), `forms.html` (orphaned), `status_badge.html`.
  - `templates/decisions/`: `list.html` (orphaned), `detail.html`.
  - `templates/quotations/`: `inbox.html`, `compare.html`, `detail.html`, `vendor_form.html`, `vendor_thanks.html`, `vendor_invalid.html`.
  - `templates/reports/`: `list.html`.
  - `templates/requisitions/`: `list.html`, `detail.html`, `create.html`, `edit.html`, `select_vendors.html`, `receive.html`, `past_orders.html`, `invoice.html`.
  - `templates/settings/`: `index.html`.
  - `templates/users/`: `list.html`.
  - `templates/vendors/`: `audit.html`, `create.html`, `detail.html`, `list.html` (4 templates totaling 424 lines).
  - `templates/work_orders/`: `list.html`, `detail.html`.
- **Styling Architecture & CDN Dependency**:
  - Tailwind CSS is loaded in both `base.html` and `public_base.html` via client-side runtime script: `<script src="https://cdn.tailwindcss.com"></script>`.
  - Brand palettes (`brand`, `navy`, `accent`, `warn`, `danger`) are injected via inline JavaScript configuration objects.
  - *Risk*: Client browsers re-compile utility classes dynamically on every page load, causing latency, Flash of Unstyled Content (FOUC), and failure if `cdn.tailwindcss.com` is inaccessible.
- **Interactivity Engine**:
  - HTMX 2.0.4 (`unpkg.com/htmx.org@2.0.4`) provides targeted DOM swaps for status updates and inline filtering.
  - Vanilla JavaScript is used for complex spreadsheet manipulations (`create.html`), dynamic line item additions, real-time comparison sorting (`compare.html`), and modal management.
- **Global Activity Indicator (`AppleLoader`)**:
  - Defined in `app/templates/components/apple_spinner.html` (202 lines).
  - Monkey-patches `window.fetch`, wraps `XMLHttpRequest.prototype.open/send`, intercepts HTMX lifecycle events (`htmx:beforeRequest`), form submissions (`submit`), and internal page link navigations (`<a>` clicks).
  - Features an un-cancellable 15-second safety timeout.

### 2.3 Backend Tier Architecture
- **Application Core**: `app/main.py` (286 LOC) instantiates `FastAPI(title="Wener Supplier Management", version="0.1.0")`.
- **Application Lifespan**: Defined in `app/main.py:46-63`. Executes `await init_db()` on boot and `await close_storage_client()` on shutdown.
- **Router Hierarchy**:
  15 modular APIRouter instances mounted across 13 domain namespaces in `app/main.py`, providing 75 router endpoints plus 4 root application endpoints (`/`, `/health`, `/past-orders`, `/resend-health`) for a total of 79 business endpoints:
  | Router | Prefix | Handlers / Endpoints | Primary Domain Responsibilities |
  |---|---|---|---|
  | `auth_router` | `/auth` | 6 endpoints | Login (GET/POST), logout (GET), disabled self-registration stubs (GET/POST 303 redirect), seed-db 404 stub |
  | `audit_router` | `/audit` | 1 endpoint | Paginated system-wide audit event log viewer |
  | `vendors_router` | `/vendors` | 8 endpoints | Supplier CRUD (list, create form, create POST, detail, update, delete), rejection notes, ratings & audit log |
  | `categories_router` | `/categories` | 4 endpoints | Category taxonomy CRUD (list, create, edit, delete) |
  | `requisitions_router` | `/requisitions` | 8 endpoints | Requisition listing, search, draft creation canvas, worksheet detail & edit (GET/POST), cancel, reject |
  | `requisitions_selection_router` | `/requisitions` | 7 endpoints | Supplier RFQ invites (GET/POST), temporary vendors, line shortlisting, v2 negotiations, resend link, forward quotes to CC |
  | `requisitions_receiving_router` | `/requisitions` | 4 endpoints | Tabular QC receipt form (GET/POST), Accepted Challan (GET), printable requisition invoice (GET) |
  | `cash_purchases_router` | `/cash-purchases` | 7 endpoints | Off-portal cash purchases (list, create form, create POST, detail, edit form, edit POST, delete) |
  | `quotations_vendor_router` | `/vendor-quote` | 2 endpoints | Public supplier portal: token resolution (GET), quotation upload with mandatory receipt (POST) |
  | `quotations_internal_router` | `/quotations` | 5 endpoints | Internal quotation inbox (GET), quote detail view (GET), quote status update (POST), single-quote forward CC (POST), comparison matrix (GET) |
  | `decisions_router` | `/decisions` | 5 endpoints | Decision listing (301 redirect), new decision creation (POST), decision detail view (GET), approve decision (POST), approve work order (POST) |
  | `reports_router` | `/reports` | 1 endpoint | Management delivery lead-time analysis |
  | `users_router` | `/users` | 7 endpoints | User provisioning (list, create POST, edit POST, permissions POST, active toggle POST, password reset POST, safe deletion POST) |
  | `work_orders_router` | `/work-orders` | 4 endpoints | Work order register list (GET), work order detail view (GET), dynamic PDF download/regen (GET), work order issuance (POST) |
  | `settings_router` | `/settings` | 6 endpoints | Settings dashboard (GET), add CC email (POST), remove CC email (POST), upload letterhead (POST), activate letterhead (POST), rename letterhead (POST) |
  *(Note: In addition to the 75 router endpoints, `app/main.py` directly mounts 4 root application endpoints: `GET /` (dashboard), `GET /health` (uptime probe), `GET /past-orders` (historical archive), and `GET /resend-health` (email quota monitor), establishing the complete surface of 79 business endpoints).*
- **Security & Authorization Model**:
  - `SessionMiddleware` manages cryptographically signed cookies with a 7-day expiration (`max_age=604800`).
  - Passwords are encrypted using `bcrypt` (12 rounds) via `app/auth/security.py`.
  - 5 core user roles: `procurement`, `qc_receiver`, `operations_manager`, `management`, `admin`.
  - Normalization helpers map legacy role strings (`purchase_person`, `approver`, `receiver`).
  - Granular authorization properties on `UserProfile`: `is_procurement_blind`, `can_see_quotes`, `can_perform_qc`, `has_management_authority`, `has_audit_access`, `has_users_access`, `has_settings_access`, `can_see_all_requisitions`.

### 2.4 Database & Data Tier Architecture
- **Engines & Connection Pooling**:
  - Engine setup is isolated in `app/database.py:34-47`.
  - In development/testing, SQLite is operated with `NullPool`.
  - In production, PostgreSQL connects via `asyncpg` with `AsyncAdaptedQueuePool` (`pool_size=5`, `max_overflow=10`, `pool_recycle=1800`, `pool_pre_ping=True`).
  - `connect_args={"prepared_statement_cache_size": 0}` disables statement caching to ensure compatibility with transaction connection poolers (PgBouncer/Supavisor).
- **Session Management**:
  - `AsyncSessionLocal = async_sessionmaker(engine, class_=AsyncSession, expire_on_commit=False)`.
  - Session dependency `get_db()` (`app/database.py:60-72`) rolls back on unhandled exceptions. It does not auto-commit; mutating routes must invoke `await db.commit()`.
- **Database Tables (15 Relational Entities)**:
  1. `user_profiles`: System user accounts, hashed credentials, roles, and granular flags.
  2. `categories`: Material and service taxonomies.
  3. `vendors`: Registered suppliers with contact info, tax IDs, and `is_temporary` flags.
  4. `vendor_categories`: Many-to-many junction linking vendors to categories.
  5. `requisitions`: Core procurement requisitions containing JSON line items and status state machine.
  6. `requisition_vendors`: RFQ invitations linking requisitions to vendors with unique UUID tokens.
  7. `quotations`: Supplier quotation bids (v1 and v2) containing item pricing and receipt URLs.
  8. `shortlisted_items`: Line-item allocations mapping item indices to specific invited vendors.
  9. `received_items`: Tabular QC receiving entries recording ordered, received, and rejected quantities.
  10. `work_orders`: Formal Purchase Orders issued to awarded vendors.
  11. `supplier_ratings`: Automated defect rate and delivery turnaround metrics per work order.
  12. `decisions`: Management award decisions approving winning vendors.
  13. `audit_logs`: Append-only system activity log.
  14. `system_settings`: Key-value store for CC recipient lists and active letterhead configurations.
  15. `cash_purchases`: Off-portal cash expenditures with receipt image metadata.

### 2.5 Entity-Relationship Model & Schema Diagram

```mermaid
erDiagram
    user_profiles ||--o{ requisitions : "created_by / qc_done_by"
    user_profiles ||--o{ vendors : "created_by"
    user_profiles ||--o{ work_orders : "issued_by"
    user_profiles ||--o{ decisions : "decided_by / approved_by"
    user_profiles ||--o{ audit_logs : "actor_id"
    user_profiles ||--o{ cash_purchases : "created_by / updated_by"

    vendors ||--o{ vendor_categories : "has"
    categories ||--o{ vendor_categories : "belongs_to"
    vendors ||--o{ requisition_vendors : "invited_as"
    vendors ||--o{ work_orders : "awarded_to"
    vendors ||--o{ supplier_ratings : "evaluated_for"
    vendors ||--o{ cash_purchases : "supplied_by"

    requisitions ||--o{ requisition_vendors : "dispatches"
    requisitions ||--o{ received_items : "receives"
    requisitions ||--o{ work_orders : "fulfills"
    requisitions ||--o{ decisions : "awarded_in"
    requisitions ||--o{ supplier_ratings : "assessed_in"

    requisition_vendors ||--o{ quotations : "submits"
    requisition_vendors ||--o{ shortlisted_items : "allocated"
    requisition_vendors ||--o{ work_orders : "referenced_in"

    work_orders ||--o{ received_items : "inspected_in"
    work_orders ||--o{ supplier_ratings : "rated_in"

    categories ||--o{ cash_purchases : "categorized_as"
```

### 2.6 Shared Utilities & External Integrations
- **Audit Service (`app/audit/service.py`)**:
  - `log_action()` records actions (`REQUISITION_CREATED`, `VENDORS_INVITED`, `QUOTATION_SUBMITTED`, etc.) directly into the active session without premature commits.
- **Email Pipeline (`app/email/resend.py`)**:
  - Wrapper around Resend Python SDK. Offloaded to worker threads via `asyncio.to_thread`.
  - Falls back to writing HTML files into `local_emails/` when running in development without API credentials.
  - Dynamically merges global CC lists from `system_settings` (`get_cc_emails()`).
- **File Storage (`app/storage/__init__.py`)**:
  - Local disk storage abstraction writing to `settings.upload_dir` (`/uploads`).
- **Formatting Utilities (`app/utils/`)**:
  - `number_formatting.py`: South Asian number formatting (`format_indian_number`), quantity formatting (`format_quantity`), and conversion of currency amounts to spoken Bengali words (`amount_to_words_bangla`).
  - `date_formatting.py`: Conversion of UTC timestamps into Bangladesh Standard Time (BST, UTC+6) formatted strings (`format_datetime_bst`, `format_date_bst`).

### 2.7 Infrastructure & Deployment Topology

```
[Internet Traffic]
       │
       ▼ (Port 80/443)
┌────────────────────────────────────────────────────────┐
│  Ubuntu 22.04 LTS Bare-Metal VPS Host                  │
│                                                        │
│  ┌──────────────────────────────────────────────────┐  │
│  │ Nginx Reverse Proxy (systemd managed)            │  │
│  │  - Proxy Pass to 127.0.0.1:8000                  │  │
│  │  - Static Alias: /uploads -> /var/wes-vendor/... │  │
│  └──────────────────────────┬───────────────────────┘  │
│                             │ 127.0.0.1:8000           │
│                             ▼                          │
│  ┌──────────────────────────────────────────────────┐  │
│  │ wes-vendor.service (systemd)                     │  │
│  │ Gunicorn Master Process                          │  │
│  │  ├── Worker 1 (Uvicorn Async Worker)             │  │
│  │  ├── Worker 2 (Uvicorn Async Worker)             │  │
│  │  ├── Worker 3 (Uvicorn Async Worker)             │  │
│  │  └── Worker 4 (Uvicorn Async Worker)             │  │
│  └──────────────────────────┬───────────────────────┘  │
│                             │ Port 5432                │
│                             ▼                          │
│  ┌──────────────────────────────────────────────────┐  │
│  │ PostgreSQL 16 (Local Database Service)           │  │
│  │ Database: wes_vendor                             │  │
│  └──────────────────────────────────────────────────┘  │
│                                                        │
│  ┌──────────────────────────────────────────────────┐  │
│  │ pgadmin.service (systemd, port 5050)             │  │
│  └──────────────────────────────────────────────────┘  │
└────────────────────────────────────────────────────────┘
```

---

## Section C: Feature Inventory

The following table provides a comprehensive cross-stack inventory of all 51 distinct capabilities across the platform, mapping frontend templates, backend handlers, models, operational state, and implementation notes:

| # | Feature Name | Frontend Location | Backend Route & Service | Database Dependencies | Current State | Operational Notes & Findings |
|---|---|---|---|---|---|---|
| 1 | **User Login & Session** | `app/templates/auth/login.html` | `app/auth/routes.py:15, 25` | `UserProfile`, `SessionMiddleware`, `bcrypt` | **Working** | Case-insensitive email or username lookup. Validates password via bcrypt. Sets 7-day signed session cookie. |
| 2 | **User Self-Registration** | `app/templates/auth/signup.html` (Orphaned) | `app/auth/routes.py:88, 96` | None | **Disabled / Stub** | Endpoints return 303 redirect to `/auth/login?error=Self-registration+is+disabled...`. Template is unrendered. |
| 3 | **User Logout** | Desktop & mobile topbars in `base.html:256, 282` | `app/auth/routes.py:104` | `SessionMiddleware` | **Working** | Clears user session and redirects to `/auth/login`. |
| 4 | **Executive Dashboard & KPIs** | `app/templates/index.html` | `app/main.py:174-285` | `Requisition`, `Decision`, `Vendor`, `AuditLog` | **Working (Risk)** | Aggregates 6 KPI tiles. Uses `asyncio.gather` on single `AsyncSession`, risking interface errors under PostgreSQL. |
| 5 | **Past Orders Archive** | `app/templates/requisitions/past_orders.html` | `app/main.py:152-171` | `Requisition`, `UserProfile` | **Working** | Displays closed requisitions with display IDs and completed QC timestamps. Role filtered. |
| 6 | **Resend Email Health Monitor** | `app/templates/resend_health.html` | `app/main.py:138-142`, `app/email/resend.py` | Resend REST API, `SystemSettings` | **Working** | Tracks live Resend Free Tier daily (100) and monthly (3,000) email quotas and active CC addresses. |
| 7 | **System Health Probe** | None (JSON response) | `app/main.py:133-135` | None | **Working** | Returns `{"status": "ok"}` for uptime monitoring. |
| 8 | **User Management: Directory** | `app/templates/users/list.html` | `app/users/routes.py:14-34` | `UserProfile` (`has_users_access`) | **Working** | Card and table layouts displaying users, roles, active status, and granular permissions. |
| 9 | **User Management: Create User** | `app/templates/users/list.html` | `app/users/routes.py:36-138` | `UserProfile`, `AuditLog` | **Working** | Validates email/username uniqueness, minimum 6-character password constraint, logs `USER_CREATED`. |
| 10 | **User Management: Edit Profile** | `app/templates/users/list.html` (`#edit-user-modal`) | `app/users/routes.py:140-221` | `UserProfile`, `AuditLog` | **Working** | Updates full name, username, email; verifies uniqueness. |
| 11 | **User Management: Permissions** | `app/templates/users/list.html` (`#permissions-modal`) | `app/users/routes.py:223-315` | `UserProfile`, `AuditLog` | **Working** | Sets role and 7 granular permission checkboxes with automatic default synchronization. |
| 12 | **User Management: Toggle Active** | `app/templates/users/list.html` | `app/users/routes.py:317-357` | `UserProfile`, `AuditLog` | **Working** | Activates/deactivates user accounts with self-deactivation prevention. |
| 13 | **User Management: Reset Password** | `app/templates/users/list.html` (`#password-modal`) | `app/users/routes.py:359-399` | `UserProfile`, `AuditLog` | **Working** | Administrative password override with 6-character minimum requirement. |
| 14 | **User Management: Safe Deletion** | `app/templates/users/list.html` | `app/users/routes.py:401-494` | `UserProfile`, `Requisition`, `WorkOrder`, `AuditLog` | **Working** | Safely disassociates or reassigns foreign keys to system administrator prior to account deletion. |
| 15 | **Requisition Register: Table View** | `app/templates/requisitions/list.html` | `app/requisitions/routes.py:20-214` | `Requisition`, `UserProfile` | **Working** | Filterable by search string and status. Includes `@media print` rules for A4 landscape printouts. |
| 16 | **Requisition Register: Kanban** | `app/templates/requisitions/list.html` (`#view-container-kanban`) | `app/requisitions/routes.py:20-214` (`?view=kanban`) | `Requisition`, `UserProfile` | **Working** | Multi-column Kanban board displaying requisitions by operational status. |
| 17 | **Requisition Create: Canvas** | `app/templates/requisitions/create.html` | `app/requisitions/routes.py:337-425` | `Requisition`, `AuditLog` | **Working** | Dynamic Excel-style spreadsheet. Tab key on unit field automatically spawns a new row. |
| 18 | **Requisition Detail & Worksheet** | `app/templates/requisitions/detail.html` | `app/requisitions/routes.py:428-502` | `Requisition`, `RequisitionVendor`, `WorkOrder` | **Working** | In-place toggle (`?edit=1`) for line items. Displays RFQ status, quotes, and timeline. |
| 19 | **Requisition Worksheet Edit** | `app/templates/requisitions/edit.html` & `detail.html:259` | `app/requisitions/routes.py:215-334` | `Requisition`, `AuditLog` | **Working** | Updates line items; strictly locked once supplier quotes are submitted. |
| 20 | **Requisition Cancel / Reject** | `app/templates/requisitions/detail.html` | `app/requisitions/routes.py:505-618` | `Requisition`, `AuditLog` | **Working** | Transitions state machine to `CANCELLED` or `REJECTED` with mandatory justification notes. |
| 21 | **Supplier Selection & RFQ Dispatch** | `app/templates/requisitions/select_vendors.html` | `app/requisitions/routes_selection.py:33-198` | `RequisitionVendor`, `Vendor`, `Resend`, WeasyPrint | **Working** | Generates RFQ PDF, creates unique tokens, delivers batch emails via Resend, moves status to `NEW`. |
| 22 | **Temporary / Unlisted Supplier** | `select_vendors.html:101`, `detail.html:579` | `app/requisitions/routes_selection.py:201-260` | `Vendor` (`is_temporary`), `RequisitionVendor` | **Working** | Generates shareable quote link for WhatsApp/offline dispatch. Auto-converts to permanent on submission. |
| 23 | **Resend RFQ Supplier Link** | `app/templates/requisitions/detail.html:698` | `app/requisitions/routes_selection.py:591-717` | `RequisitionVendor`, `Vendor`, `Resend` | **Working** | Resends invitation email with attached RFQ PDF to specific invited vendor. |
| 24 | **Forward Quotes Summary to CC** | `app/templates/requisitions/detail.html:634` | `app/requisitions/routes_selection.py:719-786` | `Requisition`, `Quotation`, `Resend` | **Working** | Compiles summary of all submitted quotes and emails to management CC list. |
| 25 | **External Supplier Quote Form** | `app/templates/quotations/vendor_form.html` | `app/quotations/routes_vendor.py:110-160` | `RequisitionVendor`, `ShortlistedItem` | **Working** | Public unauthenticated route. Shows all items for v1 or shortlisted allocations for v2. |
| 26 | **External Supplier Submission** | `app/templates/quotations/vendor_form.html` | `app/quotations/routes_vendor.py:163-403` | `Quotation`, `RequisitionVendor`, WeasyPrint, Storage | **Working** | **Mandatory receipt image upload**. Transitions req to `IN_PROGRESS`, auto-generates Quotation PDF. |
| 27 | **Internal Quotation Inbox & Detail View** | `app/templates/quotations/inbox.html`, `detail.html` | `app/quotations/routes_internal.py:15-130` | `Quotation`, `RequisitionVendor`, `UserProfile` | **Working** | Central inbox (`GET /quotations/inbox`) listing incoming supplier quotes; detail view (`GET /quotations/detail/{id}`) for line-item rates, delivery days, status toggle (`UNDER_REVIEW`/`ACCEPTED`/`REJECTED`), and single-quote CC forward. |
| 28 | **Quotation Comparison Matrix** | `app/templates/quotations/compare.html` | `app/quotations/routes_internal.py:272-496` | `Requisition`, `Quotation`, `UserProfile` | **Working** | Side-by-side comparison table, sorting by price/delivery/recency, delta pricing against lowest bid. |
| 29 | **Procurement Blind Mode** | `app/templates/quotations/compare.html:84-89` | `app/auth/models.py:143-151` | `UserProfile.is_procurement_blind` | **Working** | Masks unit prices and grand totals with `—` for procurement staff lacking quotation permissions. |
| 30 | **Line-Item Shortlisting** | `app/templates/quotations/compare.html:94` | `app/requisitions/routes_selection.py:260-373` | `ShortlistedItem`, `RequisitionVendor`, `AuditLog` | **Working** | Persists vendor allocations per line item with designated quantities for negotiation. |
| 31 | **Round 2 (v2) Negotiation Launch** | `app/templates/quotations/compare.html:547` | `app/requisitions/routes_selection.py:376-587` | `RequisitionVendor` (`version=2`), `Resend` | **Partial (Missing Alert)** | Creates v2 links and dispatches v2 quote invites. **Omission**: Documented rejection notice is not sent. |
| 32 | **Winner Selection & Award** | `app/templates/quotations/compare.html:225` | `app/decisions/routes.py:35-141` | `Decision`, `Requisition`, `Resend`, `AuditLog` | **Working** | Management selects winner. Transitions req to `AWARDED`. Dispatches winner and non-winner emails. |
| 33 | **Decision Detail & Approval View** | `app/templates/decisions/detail.html` | `app/decisions/routes.py:144-270` | `Decision`, `Requisition`, `Vendor`, `UserProfile`, `WorkOrder`, `AuditLog` | **Working** | Dedicated decision review interface (`GET /decisions/{id}`) displaying winning supplier metrics, justification notes, and administrative action buttons to approve decisions and trigger work order issuance. |
| 34 | **Purchase Order / Work Order Issuance** | `app/templates/requisitions/detail.html:687` | `app/work_orders/routes.py:164-309` | `WorkOrder`, `SystemSettings`, WeasyPrint, `Resend` | **Working** | Selects letterhead slot, generates formal WeasyPrint PO PDF, dispatches email, sets `WORK_ORDER_ISSUED`. |
| 35 | **Dynamic Work Order PDF Regen** | `app/templates/work_orders/detail.html:15` | `app/work_orders/routes.py:86-135` | `WorkOrder`, `SystemSettings`, WeasyPrint | **Working** | Serves cached PDF from disk or regenerates on-the-fly if missing to avoid 404 errors. |
| 36 | **Work Order Register & Detail View** | `app/templates/work_orders/list.html`, `detail.html` | `app/work_orders/routes.py:25-85` | `WorkOrder`, `Requisition`, `Vendor`, `UserProfile` | **Working** | Master work order register (`GET /work-orders`) with status filtering; detail view (`GET /work-orders/{wo_id}`) presenting full line-item specifications, vendor details, letterhead template slot info, and on-demand PDF preview links. |
| 37 | **Goods Receipt & Tabular QC** | `app/templates/requisitions/receive.html` | `app/requisitions/routes_receiving.py:32-418` | `ReceivedItem`, `WorkOrder`, `SupplierRating`, WeasyPrint | **Partial (Duplicate Bug)** | Tabular receipt vs defect entry. Mandatory delivery photo. **Bug**: Duplicate `send_batch` on lines 367-368. |
| 38 | **Accepted Challan (গৃহীত চালান) PDF** | `app/templates/requisitions/receive.html` | `app/requisitions/routes_receiving.py:258-351` | `ReceivedItem`, `SystemSettings`, WeasyPrint | **Working** | Generates bilingual PDF excluding defects from payable total; emails PDF to CC list. |
| 39 | **Printable Requisition Invoice / Accepted Challan Web View** | `app/templates/requisitions/invoice.html` | `app/requisitions/routes_receiving.py:420-475` | `Requisition`, `Decision`, `WorkOrder`, `ReceivedItem`, `SystemSettings` | **Working** | Dedicated responsive web view and browser-printable invoice / Accepted Challan display (`GET /requisitions/{req_id}/invoice`, `/challan`) detailing accepted vs rejected defect item quantities, calculated payable totals, QC inspection notes, and signatory blocks. |
| 40 | **Supplier Defect & Rating Metric** | `app/templates/vendors/detail.html:99-156` | `app/work_orders/service.py:360-398` | `SupplierRating`, `WorkOrder` | **Working** | Calculates turnaround days and defect rate percentage upon QC receipt. Updates vendor profile card. |
| 41 | **Cash Purchases: List & Totals** | `app/templates/cash_purchases/list.html` | `app/cash_purchases/routes.py:41-174` | `CashPurchase`, `UserProfile` | **Working** | Filterable by month/year, total expenditure tally badge, search by title and reference code. |
| 42 | **Cash Purchase: Create with Slip** | `app/templates/cash_purchases/form.html` | `app/cash_purchases/routes.py:176-392` | `CashPurchase`, Storage, `AuditLog` | **Working** | Mandatory physical receipt upload, image preview canvas, auto-generated code `CP-YYYYMMDD-XXXX`. |
| 43 | **Cash Purchase: Edit & Delete** | `detail.html`, `form.html` | `app/cash_purchases/routes.py:394-582` | `CashPurchase`, `AuditLog` | **Working** | Edits metadata, replaces receipt slip, or deletes record with full audit logging. |
| 44 | **Supplier Onboarding & Creation Form** | `app/templates/vendors/create.html` | `app/vendors/routes.py:33-77` | `Vendor`, `Category`, `AuditLog` | **Working** | Dedicated full-page supplier onboarding form (`GET /vendors/new`, `POST /vendors`) allowing procurement officers to register new suppliers, assign category tags, enter trade license numbers, contact details, and initial rating parameters. |
| 45 | **Suppliers Directory CRUD** | `app/templates/vendors/list.html`, `detail.html` | `app/vendors/routes.py:16-217` | `Vendor`, `Category`, `AuditLog` | **Working** | Directory management, category assignment, soft deletion (`is_active=False`), audit history. |
| 46 | **Supplier Audit & Rejection Log** | `app/templates/vendors/audit.html` | `app/vendors/routes.py:219-289` | `Vendor`, `AuditLog` | **Working** | Displays QC rejections and allows logging permanent manual vendor defect notes. |
| 47 | **Supplier Categories CRUD** | `app/templates/categories/list.html` | `app/categories/routes.py:14-70` | `Category` | **Working** | Category creation, modification, and deletion. |
| 48 | **Lead Time Reports & Analytics** | `app/templates/reports/list.html` | `app/reports/routes.py:18-68` | `Requisition`, `Decision` | **Working** | Analyzes elapsed days between management award approval and QC completion. |
| 49 | **System Audit Trail Log** | `app/templates/audit/list.html` | `app/audit/routes.py:16-34` | `AuditLog` | **Working** | Chronological event stream recording actor, action type, entity, and timestamp. |
| 50 | **Settings: CC Recipient List** | `app/templates/settings/index.html` | `app/settings/routes.py:33-114` | `SystemSettings`, `AuditLog` | **Working** | Adds/removes persistent email CC addresses stored in DB with in-memory TTL caching. |
| 51 | **Settings: Letterhead Slots** | `app/templates/settings/index.html` | `app/settings/routes.py:116-187` | `SystemSettings`, Storage | **Working** | Uploads image/PDF templates into 4 configurable letterhead slots and toggles active status. |

---

## Section D: Communication & Data Flow (Core User Journeys)

### 4.1 Flow 1: Requisition Creation & Multi-Supplier RFQ Email Dispatch

```
[Procurement Officer]            [FastAPI Backend]              [Database]             [WeasyPrint / Resend]
         │                               │                           │                           │
         │ 1. POST /requisitions         │                           │                           │
         ├──────────────────────────────►│                           │                           │
         │   (title, notes, items[])     │ 2. Parse JSON line items  │                           │
         │                               │ 3. INSERT Requisition     │                           │
         │                               │    status='DRAFT'         ├──────────────────────────►│
         │                               │ 4. log_action()           │                           │
         │ 5. 303 Redirect               │                           │                           │
         │◄──────────────────────────────┤                           │                           │
         │                               │                           │                           │
         │ 6. POST .../select-vendors    │                           │                           │
         ├──────────────────────────────►│                           │                           │
         │   (vendor_ids=[...])          │ 7. Create tokens          │                           │
         │                               │    INSERT RequisitionVendor                           │
         │                               │    status='pending'       ├──────────────────────────►│
         │                               │ 8. Compile RFQ PDF        │                           │
         │                               │    (A4 Landscape)         │                           ├───────────────► [WeasyPrint Engine]
         │                               │                           │                           │◄─────────────── [Binary PDF Data]
         │                               │ 9. Save PDF to /uploads   │                           │
         │                               │ 10. Deliver Batch Emails  │                           │
         │                               │     via send_batch()      │                           ├───────────────► [Resend REST API]
         │                               │ 11. Transition status     │                           │
         │                               │     'DRAFT' -> 'NEW'      ├──────────────────────────►│
         │ 12. 303 Redirect (Success)    │ 12. COMMIT Transaction    │                           │
         │◄──────────────────────────────┤                           │                           │
```

- **Step 1**: The procurement officer submits form data via `create.html` to `POST /requisitions` (`app/requisitions/routes.py:368-425`).
- **Step 2**: Route handler aggregates parallel arrays `item_name[]`, `item_desc[]`, `item_qty[]`, `item_unit[]` into a structured JSON list:
  ```python
  items = [
      {"name": n, "description": d, "quantity": float(q), "unit": u}
      for n, d, q, u in zip(names, descs, qtys, units)
  ]
  ```
- **Step 3**: `Requisition` model is instantiated with `status=RequisitionStatus.DRAFT` and persisted to the session (`routes.py:395-406`).
- **Step 4**: `log_action()` records `REQUISITION_CREATED` into the audit trail.
- **Step 5**: The client is redirected to `GET /requisitions/{req_id}/select-vendors` (`routes_selection.py:33-63`).
- **Step 6**: The user selects one or more supplier IDs and posts to `POST /requisitions/{req_id}/select-vendors` (`routes_selection.py:66-198`).
- **Step 7**: For each selected supplier, a `RequisitionVendor` record is created with a cryptographically unique UUID token:
  ```python
  unique_token = str(uuid4())
  rv = RequisitionVendor(requisition_id=req_id, vendor_id=v_id, unique_link_token=unique_token)
  ```
- **Step 8**: `generate_rfq_pdf()` compiles an RFQ document with Bengali typography support and itemized tables.
- **Step 9**: The compiled PDF is saved to disk at `/var/wes-vendor/uploads/rfqs/RFQ_{req.id}_{vendor.id}_v1.pdf`.
- **Step 10**: `send_batch()` delivers emails via Resend to all invited suppliers with the attached RFQ PDF and tokenized link `/vendor-quote/{token}`.
- **Step 11**: State machine transitions the requisition status from `DRAFT` to `NEW` (`routes_selection.py:182-189`).
- **Step 12**: `await db.commit()` finalizes persistence and redirects back to the requisition detail page.

### 4.2 Flow 2: External Supplier Quotation Submission Portal

```
[External Supplier]              [Public Vendor Route]           [Filesystem / DB]           [Email Service]
         │                               │                               │                          │
         │ 1. GET /vendor-quote/{token}  │                               │                          │
         ├──────────────────────────────►│ 2. Validate token             │                          │
         │                               │ 3. Check submission status    │                          │
         │                               │    (if submitted -> thanks)   │                          │
         │ 4. Render vendor_form.html    │                               │                          │
         │◄──────────────────────────────┤                               │                          │
         │                               │                               │                          │
         │ 5. POST /vendor-quote/{token} │                               │                          │
         ├──────────────────────────────►│ 6. Verify mandatory quote_doc │                          │
         │   (items pricing, doc upload) │ 7. Write file to disk         ├─────────────────────────►│ [Uploads Storage]
         │                               │ 8. INSERT Quotation           │                          │
         │                               │    (version=1, form_data)     ├─────────────────────────►│ [Database]
         │                               │ 9. Update RequisitionVendor   │                          │
         │                               │    status='submitted'         ├─────────────────────────►│
         │                               │ 10. Transition Requisition    │                          │
         │                               │     'NEW' -> 'IN_PROGRESS'    ├─────────────────────────►│
         │                               │ 11. Compile Quotation PDF     │                          │
         │                               │ 12. Send acknowledgment email │                          ├──────────────► [Resend API]
         │                               │ 13. Send alert to creator     │                          ├──────────────► [Creator Email]
         │ 14. 303 Redirect to Thanks    │ 14. COMMIT Transaction        │                          │
         │◄──────────────────────────────┤                               │                          │
```

- **Step 1**: The supplier navigates to the public route `GET /vendor-quote/{token}` (`app/quotations/routes_vendor.py:110-160`). No user session or authentication is required.
- **Step 2**: Handler looks up the `RequisitionVendor` record matching `unique_link_token`. If token is missing, invalid, or the requisition is cancelled/rejected, it renders `vendor_invalid.html`.
- **Step 3**: If a quotation has already been submitted for this link, it renders `vendor_thanks.html`.
- **Step 4**: Renders `vendor_form.html` displaying the line items (or shortlisted item subset if v2).
- **Step 5**: Supplier submits per-item unit prices, delivery days, notes, and attaches their quotation document to `POST /vendor-quote/{token}` (`routes_vendor.py:163-403`).
- **Step 6**: The endpoint enforces mandatory document upload (`quote_image`). Missing files return HTTP 400.
- **Step 7**: The file is stored to disk at `uploads/quotations/{link.id}/{uuid}.ext` via `upload_file()`.
- **Step 8**: A `Quotation` record is persisted containing item pricing in `form_data` (JSON), grand total, and delivery lead time.
- **Step 9**: `RequisitionVendor.status` is updated to `"submitted"`.
- **Step 10**: Requisition state transitions from `NEW` to `IN_PROGRESS` via `transition_requisition_status()`.
- **Step 11**: `_generate_quotation_pdf()` renders an archival PDF receipt of the submission.
- **Step 12**: Resend delivers a submission acknowledgment with the attached PDF to the supplier.
- **Step 13**: A notification email is dispatched to the requisition creator and management CC recipients (masking prices if the recipient has `is_procurement_blind = True`).
- **Step 14**: Database commits and redirects the browser to `vendor_thanks.html`.

### 4.3 Flow 3: Management Quotation Review, Comparison Matrix & V2 Negotiation Dispatch

```
[Management User]               [Internal Comparison Route]       [Database Layer]           [Supplier Email]
         │                               │                               │                          │
         │ 1. GET /quotations/compare/{id}                               │                          │
         ├──────────────────────────────►│ 2. Fetch all quotes & links   │                          │
         │                               │ 3. Calculate deltas & ranks   │                          │
         │ 4. Render compare.html        │                               │                          │
         │◄──────────────────────────────┤                               │                          │
         │                               │                               │                          │
         │ 5. POST .../shortlist         │                               │                          │
         ├──────────────────────────────►│ 6. Clear old ShortlistedItem  │                          │
         │   (allocations per item)      │ 7. INSERT ShortlistedItem     ├─────────────────────────►│
         │                               │ 8. Mark rv.is_shortlisted=True│                          │
         │ 9. 303 Redirect to Compare    │ 9. COMMIT Transaction         │                          │
         │◄──────────────────────────────┤                               │                          │
         │                               │                               │                          │
         │ 10. POST .../negotiate        │                               │                          │
         ├──────────────────────────────►│ 11. Create v2 link records    │                          │
         │                               │     INSERT RequisitionVendor  │                          │
         │                               │     (negotiation_version=2)   ├─────────────────────────►│
         │                               │ 12. Copy ShortlistedItem rows │                          │
         │                               │ 13. State machine transition: │                          │
         │                               │     'IN_PROGRESS'->'NEGOTIATING'                         │
         │                               │ 14. Dispatch v2 RFQ emails    │                          ├──────────────► [Shortlisted Suppliers]
         │                               │ 15. (⚠️ Rejection email omitted)                         │
         │ 16. 303 Redirect (Success)    │ 16. COMMIT Transaction        │                          │
         │◄──────────────────────────────┤                               │                          │
```

- **Step 1**: Management opens `GET /quotations/compare/{req_id}` (`app/quotations/routes_internal.py:272-496`).
- **Step 2**: Route handler queries all `RequisitionVendor` links and associated `Quotation` records, selecting v2 quotes over v1 quotes when present.
- **Step 3**: Server sorts vendors by total price ascending, calculates percentage deltas against the lowest bid, and flags lowest unit prices per line item.
- **Step 4**: Renders `compare.html`. If user has `is_procurement_blind = True`, price numbers are masked with `—`.
- **Step 5**: User toggles "Shortlist & Allocate Items" mode and posts allocations to `POST /requisitions/{req_id}/shortlist` (`routes_selection.py:260-373`).
- **Step 6**: Existing `ShortlistedItem` rows for this requisition are deleted.
- **Step 7**: New `ShortlistedItem` entities are inserted mapping `item_index` and `allocated_qty` to `RequisitionVendor.id`.
- **Step 8**: Target `RequisitionVendor.is_shortlisted` flags are set to `True`.
- **Step 9**: Transaction commits and redirects back to compare view.
- **Step 10**: Management triggers Round 2 negotiation by posting to `POST /requisitions/{req_id}/negotiate` (`routes_selection.py:376-587`).
- **Step 11**: For each shortlisted supplier, a new `RequisitionVendor` entity is instantiated with `negotiation_version=2` and a new UUID token.
- **Step 12**: `ShortlistedItem` allocations are copied to the new v2 links.
- **Step 13**: State machine transitions requisition from `IN_PROGRESS` to `NEGOTIATING`.
- **Step 14**: A tailored v2 RFQ PDF containing only the allocated items is generated and dispatched to shortlisted suppliers via `build_negotiation_invitation()`.
- **Step 15**: *(Documented Non-Shortlisted Rejection Notice is omitted due to technical debt in `routes_selection.py`)*.
- **Step 16**: Transaction commits and redirects back to comparison matrix.

### 4.4 Flow 4: Winner Selection, Requisition Award & Work Order Issuance

```
[Management User]               [Decisions / Work Order Routes]   [Database Layer]           [Winning Supplier]
         │                               │                               │                          │
         │ 1. POST /decisions/new/...    │                               │                          │
         ├──────────────────────────────►│ 2. INSERT Decision record     ├─────────────────────────►│
         │                               │ 3. State machine transition:  │                          │
         │                               │    status -> 'AWARDED'        ├─────────────────────────►│
         │                               │ 4. Send congratulations email │                          ├──────────────► [Winner Email]
         │                               │ 5. Send regret notices        │                          ├──────────────► [Other Suppliers]
         │ 6. 303 Redirect to Compare    │ 6. COMMIT Transaction         │                          │
         │◄──────────────────────────────┤                               │                          │
         │                               │                               │                          │
[Procurement User]                       │                               │                          │
         │ 7. POST /work-orders/issue/...│                               │                          │
         ├──────────────────────────────►│ 8. Resolve active letterhead  ├─────────────────────────►│ [SystemSettings]
         │   (letterhead_slot=1)         │ 9. INSERT WorkOrder record    │                          │
         │                               │    (status='issued')          ├─────────────────────────►│
         │                               │ 10. Generate formal PO PDF    │                          │
         │                               │     via WeasyPrint            ├─────────────────────────►│ [WeasyPrint Engine]
         │                               │ 11. Save PDF to /uploads      │                          │
         │                               │ 12. Transition status:        │                          │
         │                               │     'AWARDED'->'WORK_ORDER_ISSUED'                       │
         │                               │ 13. Deliver PO PDF via email  │                          ├──────────────► [Winner & CCs]
         │ 14. 303 Redirect to Req Detail│ 14. COMMIT Transaction        │                          │
         │◄──────────────────────────────┤                               │                          │
```

- **Step 1**: Management awards a supplier via `POST /decisions/new/{req_id}/{vendor_id}` (`app/decisions/routes.py:35-141`).
- **Step 2**: A `Decision` record is created with `management_approved=True` and timestamps.
- **Step 3**: Requisition status advances to `AWARDED`.
- **Step 4**: Congratulatory email is sent to the winner; non-awarded suppliers receive courteous non-selection emails.
- **Step 5**: Transaction commits.
- **Step 6**: Procurement user sees the "Issue Work Order" button on the awarded vendor in `detail.html`.
- **Step 7**: Procurement triggers `POST /work-orders/issue/{req_id}/{rv_id}` (`app/work_orders/routes.py:164-309`), choosing the corporate letterhead slot.
- **Step 8**: System resolves the active letterhead background image from `SystemSettings`.
- **Step 9**: `WorkOrder` entity is inserted with `status="issued"`, `delivery_started_at=now()`.
- **Step 10**: `generate_work_order_pdf()` renders the official Purchase Order with itemized quantities, unit rates, tax details, dynamic terms, and Bengali currency in words.
- **Step 11**: The PDF is saved to disk at `/var/wes-vendor/uploads/work_orders/{wo.id}/{uuid}.pdf`.
- **Step 12**: State machine advances status to `WORK_ORDER_ISSUED`.
- **Step 13**: `send_work_order_email()` delivers the PO PDF to the winning supplier and internal CC recipients.
- **Step 14**: Transaction commits and redirects to requisition detail view.

### 4.5 Flow 5: Goods Receiving, Tabular QC Inspection, Accepted Challan & Ratings

```
[QC Receiver]                    [Receiving Route]                [Database / Storage]       [CC Recipients]
         │                               │                               │                          │
         │ 1. GET /requisitions/{id}/receive                             │                          │
         ├──────────────────────────────►│ 2. Pre-fill items from quote  │                          │
         │ 3. Render receive.html        │                               │                          │
         │◄──────────────────────────────┤                               │                          │
         │                               │                               │                          │
         │ 4. POST .../receive           │                               │                          │
         ├──────────────────────────────►│ 5. Validate mandatory photo   │                          │
         │   (received_qty[], defects[]) │ 6. Upload photo to disk       ├─────────────────────────►│ [Uploads Storage]
         │                               │ 7. INSERT ReceivedItem rows   ├─────────────────────────►│ [Database]
         │                               │ 8. Calculate turnaround days  │                          │
         │                               │    & defect rate percentage   │                          │
         │                               │ 9. INSERT SupplierRating      ├─────────────────────────►│
         │                               │ 10. Generate Accepted Challan │                          │
         │                               │     bilingual PDF             ├─────────────────────────►│ [WeasyPrint Engine]
         │                               │ 11. Deliver Challan PDF email │                          │
         │                               │     (⚠️ Sent twice - Bug)     │                          ├──────────────► [Management CCs]
         │                               │ 12. Transition status:        │                          │
         │                               │     qc_done=True -> 'CLOSED'  ├─────────────────────────►│
         │ 13. 303 Redirect (Success)    │ 13. COMMIT Transaction        │                          │
         │◄──────────────────────────────┤                               │                          │
```

- **Step 1**: Authorized QC inspector opens `GET /requisitions/{req_id}/receive` (`app/requisitions/routes_receiving.py:32-100`).
- **Step 2**: Handler extracts item rows and approved unit rates from the winning quotation.
- **Step 3**: Renders `receive.html` with tabular columns for ordered, received, rejected, and remarks.
- **Step 4**: Inspector submits physical delivery photo, challan document, and tabular inspection quantities to `POST /requisitions/{req_id}/receive` (`routes_receiving.py:103-418`).
- **Step 5**: Endpoint validates mandatory physical delivery photo upload (`delivery_photo`).
- **Step 6**: Photo is stored to `uploads/deliveries/{req.id}/{uuid}.ext`.
- **Step 7**: `ReceivedItem` records are inserted for every line item with accepted and rejected counts.
- **Step 8**: `WorkOrder.delivery_completed_at` is set to current time; delivery duration days are calculated.
- **Step 9**: `SupplierRating` entity is created, calculating `defect_rate_pct = (rejected_qty / ordered_qty) * 100`.
- **Step 10**: WeasyPrint renders the bilingual Accepted Challan (গৃহীত চালান) PDF, dynamically subtracting rejected quantities from the total payable invoice amount.
- **Step 11**: The Accepted Challan PDF is emailed to the management CC list *(sent twice consecutively due to duplicate lines 367-368)*.
- **Step 12**: If inspection covers all ordered items, `req.qc_done = True` and status transitions to `CLOSED`.
- **Step 13**: Transaction commits and redirects back to requisition detail page with success flash.

---

## Section E: Infrastructure & Deployment Review

### 5.1 Strict Demarcation: Verified Facts vs. Runtime Server Reality

| Architectural Area | Repository Files & Legacy Scripts | Verified Live Runtime Reality (Server Reconnaissance) |
|---|---|---|
| **Host Environment** | `scripts/vps_setup.sh` specifies Ubuntu 22.04 LTS bare-metal setup. | **Debian GNU/Linux 13 (trixie)**, Kernel `6.12.111+deb13-amd64` x86_64.<br>AMD EPYC 9354P 32-Core (4 vCPUs allocated), 15 GiB RAM, 197 GiB NVMe disk (5% used). |
| **PaaS / Orchestration** | Zero Coolify files in repo; `mise.toml` references Railpack builder settings. | **Coolify 4.7.5** runs on the server as primary orchestrator.<br>Uses BuildKit + Railpack 0.43.0 to build the application container directly from Git branch `vps-deployment`. |
| **Containerization** | Zero Dockerfiles in repository root. | **Production runs entirely inside Docker containers**.<br>• App: `zxwbvr5bebbyzvzb7ziatk6u-20261109T123551` (healthy, 0 restarts, up 6+ days).<br>• Proxy: Traefik v3.6 (`coolify-proxy`).<br>• Database: PostgreSQL 18.6 Alpine (`dppdqhkepjxmfeo7z6j9x41m`). |
| **Application Server** | `vps_setup.sh` specifies Gunicorn 4 workers on `127.0.0.1:8000`. | Gunicorn running **2 Uvicorn workers** on port 3000:<br>`/app/.venv/bin/gunicorn -k uvicorn.workers.UvicornWorker -w 2 --timeout 120 --bind 0.0.0.0:3000 app.main:app`. |
| **Reverse Proxy & SSL** | `plans/DEPLOY.md` describes manual Nginx setup. | **Traefik v3.6** terminates HTTPS on ports 80/443 using automated Let's Encrypt certificates for `procurement.wenerbd.cloud` and proxies internally to container port 3000. |
| **Database Tier** | SQLAlchemy asyncpg config in `app/database.py`. | **PostgreSQL 18.6** in Docker container `dppdqhkepjxmfeo7z6j9x41m`.<br>Live database: `wes_vendor`, 8.9 MB total size, 15 tables, 0 Alembic migration table. |
| **Database Migrations** | `migrations/versions/` is empty (0 migration files). | All schema evolution runs via raw SQL in `init_db()` on application startup.<br>Live logs confirm startup transaction aborts and skipped index creation due to 2 workers running DDL concurrently. |
| **File Storage** | Direct filesystem writes to `/var/wes-vendor/uploads`. | **CRITICAL RISK**: `/var/wes-vendor/uploads` is inside the container's **ephemeral overlayfs** with **NO persistent volume mount**.<br>Contains 14 supplier quote attachments, 16 RFQs, 1 PO. Rebuild wipes these files. |
| **Email Service** | Resend API SDK in `app/email/resend.py`. | **Operational**: Domain `wenerbd.cloud` verified in `ap-northeast-1`. 20/3,000 monthly quota used (99.33% remaining). 100% deliverability on recent emails with full CC. |
| **Backups** | No backup scripts in repo. | **PARTIAL RISK**: Coolify runs daily backups at 03:00 UTC, but only targets the sibling database `wnere`. **`wes_vendor` is completely omitted from automated backups**. |

### 5.2 Production Container & Coolify Architecture
While the repository contains legacy non-containerized setup scripts (`scripts/vps_setup.sh`, `deploy.sh`), production actually operates on a modern containerized PaaS stack managed by Coolify:
- **Host System**: Debian 13 (trixie) on high-performance AMD EPYC 9354P hardware with 15 GiB RAM and 180 GiB free NVMe storage.
- **Coolify Control Plane**: Coolify v4.7.5 manages deployment triggers directly from GitHub commits on branch `vps-deployment`.
- **Build Pipeline**: Coolify executes BuildKit using Railpack 0.43.0, assembling the Python virtual environment at `/app/.venv` without requiring a manual Dockerfile.
- **Ingress & Edge Routing**: Traefik v3.6 (`coolify-proxy`) listens on ports 80/443, handles ACME TLS challenge certificates via Let's Encrypt for `procurement.wenerbd.cloud`, and routes traffic to the application container on port 3000.
- **Application Process**:
  ```bash
  /app/.venv/bin/gunicorn -k uvicorn.workers.UvicornWorker -w 2 --timeout 120 --bind 0.0.0.0:3000 app.main:app
  ```
  Two concurrent Uvicorn workers handle incoming asynchronous HTTP traffic.

### 5.3 Live Storage & Backup Architecture Deficiencies
Live server inspection uncovered two urgent operational storage risks that require remediation:
1. **Ephemeral `/uploads` Directory**:
   `docker inspect` on the application container confirms `HostConfig.Binds = None` and `Mounts = []`. All uploaded supplier quotation files (PDFs and JPGs in `/var/wes-vendor/uploads/quotations/`) reside on the ephemeral container filesystem (`overlayfs`). Redeploying or rebuilding the application container in Coolify will destroy these uploaded business records unless a persistent Docker volume or host bind-mount is configured.
2. **Missing Automated Database Backup**:
   Coolify's scheduled database backup job (`9r9fnvmrvhjsmrc5sho6djgv`, daily at 03:00 UTC) is configured with `databases_to_backup = 'wnere'` and `dump_all = false`. The procurement database `wes_vendor` is not included in the automated backup sequence.

### 5.4 CI/CD & Deployment Workflow
The verified continuous deployment lifecycle is:
1. Developer pushes commit to branch `vps-deployment` on GitHub.
2. Coolify webhook triggers on the VPS (`72.61.127.161`).
3. BuildKit / Railpack 0.43.0 builds a fresh container image tagged with the commit SHA.
4. Coolify starts the new container on port 3000 and updates Traefik routing dynamically.
5. Legacy scripts (`deploy.sh`, `vps_setup.sh`) in the repo are unused artifacts from an earlier deployment model.

### 5.7 Environment Variables, Secrets & Configuration Security
1. **Hardcoded Plaintext Passwords**:
   - `app/database.py:140-145`: Hardcodes administrative password `"pu55inboot$"` in source code and overwrites `admin@wenerbd.com` on every startup.
   - `scripts/vps_setup.sh:54-55`: Hardcodes pgAdmin credentials `management@wenerbd.com` / `wes_admin_2026` in the committed systemd setup script.
   - `local_setup.sh:31`: Hardcodes `SECRET_KEY=local_secret_key_123`.
2. **Tracked Scratch Scripts**:
   The `vps-deployment` branch contains tracked utility files in repository root: `replace.py`, `scratch.py`, `scratch_replace.py`, `scratch_out.txt`, and `homepage-sample.jpeg` (149 KB).

---

## Section F: Technical Debt & Risks Matrix

### 6.1 Critical Severity Items

#### F1.1 Hardcoded Admin Password & Destructive Demo User Wipe on Startup
- **Severity**: **CRITICAL**
- **File & Lines**: `app/database.py:140-181` (PostgreSQL) and `app/database.py:299-340` (SQLite)
- **Verbatim Code Evidence**:
  ```python
  # Configure admin credentials (username: muhts, password: pu55inboot$)
  admin_hash = hash_password("pu55inboot$")
  await conn.execute(
      text("UPDATE user_profiles SET username = 'muhts', password_hash = :admin_hash WHERE email = 'admin@wenerbd.com'"),
      {"admin_hash": admin_hash}
  )

  # Disassociate FK references on vendors and requisitions before deleting requested demo users
  await conn.execute(text("""
      DELETE FROM user_profiles WHERE email IN (
          'tanjila.akter@wenerbd.com', 'kamrul.hasan@wenerbd.com', 'mizanur.rahman@wenerbd.com'
      )
  """))
  ```
- **Architectural Impact**: Every time the application boots or restarts, it forcefully overwrites the administrative password to a known string committed in version control, destroying administrative password changes. Simultaneously, it permanently deletes user accounts (`tanjila.akter@wenerbd.com`, `kamrul.hasan@wenerbd.com`, `mizanur.rahman@wenerbd.com`) and cascades deletion to their audit logs and requisitions. This directly contradicts `scripts/seed.py:44-72`, which actively provisions those exact users.
- **Recommended Remediation**: Remove lines 140–181 and 299–340 from `app/database.py`. Administrative credentials and demo user data should only be seeded through an explicit, one-time CLI script (`scripts/seed.py`).

#### F1.2 Multi-Worker Concurrency Race Condition in Startup DDL Runner
- **Severity**: **CRITICAL**
- **File & Lines**: `scripts/vps_setup.sh:35`, `app/main.py:47-54`, `app/database.py:74-380`
- **Verbatim Code Evidence**:
  ```ini
  # scripts/vps_setup.sh:35
  ExecStart=/var/www/wes-vendor/venv/bin/gunicorn app.main:app -w 4 -k uvicorn.workers.UvicornWorker --bind 127.0.0.1:8000
  ```
  ```python
  # app/main.py:47-54
  @asynccontextmanager
  async def lifespan(app: FastAPI):
      await init_db()
      yield
  ```
- **Architectural Impact**: In production, Gunicorn launches 4 independent OS worker processes. Each process initializes FastAPI, executes `lifespan`, and calls `await init_db()`. All 4 processes concurrently query `information_schema.columns` and execute `ALTER TABLE ... ADD COLUMN` and `CREATE INDEX` statements against the same PostgreSQL database. This causes PostgreSQL table lock contention (`ShareUpdateExclusiveLock`), transient deadlocks, and process startup crashes.
- **Recommended Remediation**: Decouple DDL execution from the FastAPI application lifespan. Migrations must execute once as an isolated pre-start step before Gunicorn boots.

#### F1.3 Abandoned Alembic Migrations & In-App Schema Evolution
- **Severity**: **CRITICAL**
- **File & Lines**: `migrations/versions/` (empty directory), `migrations/env.py:35`, `app/database.py:74-380`
- **Architectural Impact**: `alembic.ini` and `migrations/` exist, but `migrations/versions/` contains zero migration scripts. Alembic was abandoned because `migrations/env.py` was not configured for async execution with SQLAlchemy 2.0. Database schema evolution was hacked directly into `app/database.py:init_db()` using 306 lines of raw SQL string checks. This eliminates schema versioning, makes rollbacks impossible, prevents CI schema validation, and creates high risk of drift between SQLite dev and PostgreSQL prod.
- **Recommended Remediation**: Reconfigure `migrations/env.py` to use `run_migrations_online` with async engine support (`connectable = async_engine_from_config(...)`). Generate an initial baseline migration matching the current 15 tables, and deprecate all manual DDL in `app/database.py`.

---

### 6.2 High Severity Items

#### F2.1 Duplicate Outbound Email Bug on Accepted Challan Generation
- **Severity**: **HIGH**
- **File & Lines**: `app/requisitions/routes_receiving.py:367-368`
- **Verbatim Code Evidence**:
  ```python
  await send_batch([payload])
  await send_batch([payload])
  ```
- **Architectural Impact**: When a QC receiver finalizes goods receipt and generates an Accepted Challan, lines 367 and 368 execute identical `send_batch([payload])` calls in immediate succession. Duplicate emails with heavy PDF attachments are dispatched to all management CC recipients, doubling Resend API quota consumption and causing confusion among operational staff.
- **Recommended Remediation**: Delete duplicate line 368 in `app/requisitions/routes_receiving.py`.

#### F2.2 Documented Negotiation Rejection Notification Not Implemented
- **Severity**: **HIGH**
- **File & Lines**: `LIFECYCLE.md:83-85`, `app/requisitions/routes_selection.py:26, 377-587`
- **Verbatim Code Evidence**:
  ```python
  # app/requisitions/routes_selection.py:26
  from app.email.resend import build_vendor_invitation, build_negotiation_invitation, build_rejection_notification, send_batch
  ```
- **Architectural Impact**: `LIFECYCLE.md:83-85` explicitly specifies that when management launches Round 2 negotiations:
  `Non-shortlisted suppliers -> rejection notification`.
  While `build_rejection_notification` is imported on line 26 of `routes_selection.py`, it is never called anywhere inside `start_negotiation()` (`lines 377-587`). Non-shortlisted suppliers are left without status updates, violating documented business workflow.
- **Recommended Remediation**: In `routes_selection.py:start_negotiation`, iterate through non-shortlisted `RequisitionVendor` links and dispatch `build_rejection_notification()` concurrently with the v2 invitation batch.

#### F2.3 Event-Loop Blocking Synchronous WeasyPrint Calls in Route Handlers
- **Severity**: **HIGH**
- **File & Lines**: `app/work_orders/service.py:313`, `app/reports/pdf_service.py:10`, `app/quotations/routes_vendor.py:101`, `app/requisitions/routes_receiving.py:346`
- **Verbatim Code Evidence**:
  ```python
  # app/work_orders/service.py:313
  pdf_bytes = HTML(string=html_content).write_pdf()
  ```
- **Architectural Impact**: WeasyPrint parses HTML/CSS, calculates layout geometries, and executes Cairo C-font rendering synchronously. In an async FastAPI route handler, executing `HTML(...).write_pdf()` synchronously halts the Python asyncio event loop for 200ms to 800ms per PDF render. Under concurrent load, all incoming HTTP requests stall.
- **Recommended Remediation**: Offload all WeasyPrint invocations to background threads:
  ```python
  pdf_bytes = await asyncio.to_thread(lambda: HTML(string=html_content).write_pdf())
  ```

#### F2.4 Monolithic Route Handlers with Inline HTML Email and PDF Strings
- **Severity**: **HIGH**
- **File & Lines**: `app/requisitions/routes_selection.py` (898 LOC), `app/requisitions/routes.py` (618 LOC), `app/cash_purchases/routes.py` (582 LOC), `app/quotations/routes_internal.py` (497 LOC)
- **Architectural Impact**: Massive multiline HTML email templates and CSS styles are hardcoded as raw Python f-strings inside route handler files (e.g. `routes_selection.py:482-519` and `routes_receiving.py:265-305`). This bloats route files, mixes presentation logic with HTTP request handling, prevents template inheritance, and makes layout adjustments error-prone.
- **Recommended Remediation**: Extract all inline HTML email and PDF templates into standalone Jinja2 templates under `app/templates/emails/` and `app/templates/pdfs/`, rendering them via `templates.get_template(...).render(...)`.

#### F2.5 Silent Error Swallowing in UI Flash Notification System
- **Severity**: **HIGH**
- **File & Lines**: `app/templates/base.html:289-300` vs `base.html:367-370`
- **Verbatim Code Evidence**:
  ```html
  <!-- app/templates/base.html:289-300 renders ONLY success -->
  {% if request.query_params.get("success") %}
  <div id="flash-success" class="fixed top-4 right-4 z-50 fade-in max-w-xs">
      <div class="bg-white border border-accent-200 text-accent-700 px-4 py-3 rounded-2xl shadow-xl flex items-center gap-3">
          <span class="text-sm font-medium">Operation Completed!</span>
      </div>
  </div>
  {% endif %}
  ```
  ```javascript
  // base.html:367-370 cleanup script expects flash-error:
  ['flash-success','flash-error'].forEach(function(id) {
      var el = document.getElementById(id);
      if (el) { ... }
  });
  ```
- **Architectural Impact**: `base.html` completely lacks an `{% if request.query_params.get("error") %}` block. Whenever backend routes redirect on failure (e.g. `work_orders/routes.py:306`: `redirect(f"/requisitions/{req_id}?error=Email+delivery+failed")`), the error query parameter appears in the browser URL bar, but zero alert banner is rendered on screen. Users believe operations completed without noticing underlying failures.
- **Recommended Remediation**: Add a styled red `flash-error` toast block to `base.html` following the `flash-success` pattern.

#### F2.6 Global Spinner Hijacking & AI-Agent Automation Interception
- **Severity**: **HIGH**
- **File & Lines**: `app/templates/components/apple_spinner.html:109-192`
- **Verbatim Code Evidence**:
  ```javascript
  // Intercept Screen Switches (Page Link Navigation)
  document.addEventListener('click', function(e) {
      var anchor = e.target.closest('a');
      if (!anchor) return;
      ...
      if (isRelative || isSameOrigin) {
          show('Loading page...', 'Screen Switch');
      }
  }, true);
  ```
- **Architectural Impact**: `apple_spinner.html` intercepts all internal `<a>` clicks and immediately injects a fullscreen blocking overlay `<div id="apple-pay-loader" class="fixed inset-0 z-[9999] ...">`. Automated testing suites, headless browser crawlers, and AI coding agents (Playwright, Puppeteer, Selenium) encounter `ElementClickInterceptedException` because clicks are blocked by the `z-[9999]` backdrop.
- **Recommended Remediation**: Limit the loader to explicit asynchronous operations (`fetch` / HTMX requests) and disable link click interception, or provide an opt-out attribute (e.g. `data-no-loader`) and suppress it in test/headless environments.

---

### 6.3 Medium Severity Items

#### F3.1 Concurrent Single-Session Query Execution Vulnerability on Dashboard
- **Severity**: **MEDIUM**
- **File & Lines**: `app/main.py:225-237`
- **Verbatim Code Evidence**:
  ```python
  completed_reqs_r, recent_req_r, audit_r = await asyncio.gather(
      db.execute(sa_select(Requisition, Decision)...),
      db.execute(recent_req_stmt),
      db.execute(audit_stmt),
  )
  ```
- **Architectural Impact**: SQLAlchemy `AsyncSession` is not thread-safe or concurrency-safe across multiple concurrent coroutines sharing the same underlying `asyncpg` connection. When multiple queries are executed simultaneously via `asyncio.gather` on the same session, `asyncpg` raises `InterfaceError: cannot perform operation: another operation is in progress`. In `app/main.py:264-279`, this error is caught by a blanket `except Exception:` block, silently masking the failure and defaulting all dashboard statistics to 0.
- **Recommended Remediation**: Execute the three queries sequentially using standard `await db.execute(...)` statements.

#### F3.2 Upload Directory Path Inconsistency & Local Filesystem Coupling
- **Severity**: **MEDIUM**
- **File & Lines**: `app/config.py:25` vs `scripts/vps_setup.sh:21`
- **Architectural Impact**: `app/config.py:25` defaults `upload_dir` to `/var/wes-vendor/uploads`. In contrast, `scripts/vps_setup.sh:21` configures permissions on `/var/www/wes-vendor/uploads`. If `UPLOAD_DIR` is not explicitly set in the production `.env`, uploads fail with `FileNotFoundError` or permission denied. Furthermore, storing media directly on local disk prevents scaling across multiple server instances.
- **Recommended Remediation**: Standardize the default upload directory path across all files to `/var/www/wes-vendor/uploads`. For multi-node architecture, abstract the storage driver to S3/MinIO/Cloudflare R2.

#### F3.3 JSON Line Items & Weak Integer Index Foreign Keys
- **Severity**: **MEDIUM**
- **File & Lines**: `app/requisitions/models.py:50, 146, 164`
- **Architectural Impact**: `Requisition.items` stores line items as unstructured JSON. However, `ShortlistedItem.item_index` and `ReceivedItem.item_index` reference line items using integer array indices (`item_index = Column(Integer)`). If a requisition's line items are modified or re-ordered, existing `ShortlistedItem` and `ReceivedItem` records silently point to wrong items or invalid indices.
- **Recommended Remediation**: Normalize line items into a dedicated `requisition_items` table with UUID primary keys and foreign key constraints.

#### F3.4 Global Exception Handler Returns Raw JSON on HTML Views
- **Severity**: **MEDIUM**
- **File & Lines**: `app/main.py:90-96`
- **Verbatim Code Evidence**:
  ```python
  @app.exception_handler(Exception)
  async def global_exception_handler(request: Request, exc: Exception):
      logger.exception("Unhandled error on %s: %s", request.url.path, exc)
      return JSONResponse(
          status_code=500,
          content={"detail": "Internal server error", "error": str(exc), "type": type(exc).__name__},
      )
  ```
- **Architectural Impact**: End users encountering an unhandled server error on an HTML page are served raw JSON exposing internal Python exception strings and class names instead of a styled user-friendly error page.
- **Recommended Remediation**: Inspect `request.headers.get("accept")`. If `text/html` is requested, render a styled `templates/errors/500.html` template.

#### F3.5 CSRF Protection Gap on Web Form Submissions
- **Severity**: **MEDIUM**
- **File & Lines**: All HTML forms across `app/templates/`
- **Architectural Impact**: While cookie authentication uses signed session cookies (`SessionMiddleware`), standard web forms do not generate or validate CSRF tokens. This leaves state-modifying POST endpoints vulnerable to Cross-Site Request Forgery if users visit malicious external sites while authenticated, unless strict `SameSite=Lax` or `SameSite=Strict` cookie policies are enforced.
- **Recommended Remediation**: Integrate CSRF protection middleware (e.g. `starlette-csrf`) and inject `csrf_token` into all form templates.

#### F3.6 Dead Code & Orphaned Endpoints
- **Severity**: **MEDIUM**
- **File & Lines**: `app/telemetry_db.py`, `app/auth/routes.py:83-85`, `app/decisions/routes.py:30-32`, `app/templates/components/forms.html:1-64`
- **Architectural Impact**:
  - `app/telemetry_db.py`: Defines `attach_db_telemetry(engine)` which is never imported or called anywhere in the codebase.
  - `app/auth/routes.py:83-85`: `/auth/seed-db` permanently returns HTTP 404.
  - `app/decisions/routes.py:30-32`: `/decisions` simply executes a 301 redirect to `/past-orders`.
  - Exactly 4 orphaned template files (totaling 174 lines) exist in the tree but are never rendered or included by any route or template:
    1. `app/templates/auth/signup.html` (41 lines): User self-registration form rendered by no endpoint (`/auth/signup` redirects to `/auth/login`).
    2. `app/templates/decisions/list.html` (55 lines): Decisions list table unrendered because `GET /decisions` issues a 301 redirect to `/past-orders`.
    3. `app/templates/components/flash.html` (14 lines): Legacy flash message markup superseded by inline alerts in `base.html`.
    4. `app/templates/components/forms.html` (64 lines): Unused form macro component never imported or included by any template.
- **Recommended Remediation**: Safely remove unused modules (`telemetry_db.py`), obsolete stub routes (`/auth/seed-db`), and all 4 orphaned templates (`signup.html`, `decisions/list.html`, `flash.html`, `forms.html`) to eliminate codebase noise and cognitive overhead.

---

### 6.4 Low Severity Items

#### F4.1 Committed Scratch and Developer Patch Files in Repository Root
- **Severity**: **LOW**
- **File & Lines**: `replace.py`, `scratch.py`, `scratch_replace.py`, `scratch_out.txt`, `homepage-sample.jpeg`
- **Architectural Impact**: Transient developer patch scripts and a 150 KB uncompressed image are tracked in the production Git branch `vps-deployment`.
- **Recommended Remediation**: Remove scratch files from Git tracking and add them to `.gitignore`.

#### F4.2 Dependency Discrepancy in `pyproject.toml`
- **Severity**: **LOW**
- **File & Lines**: `pyproject.toml:6-20` vs `requirements.txt:1-16`
- **Architectural Impact**: `pyproject.toml` omits `weasyprint>=61.0`, `bcrypt>=4.0.0`, and `psycopg2-binary`. Developers installing via `pip install -e .` encounter missing dependency errors at runtime.
- **Recommended Remediation**: Sync `dependencies` in `pyproject.toml` with `requirements.txt`.

#### F4.3 Accessibility Contrast Deficiencies & Missing Focus Traps
- **Severity**: **LOW**
- **File & Lines**: `app/templates/base.html`, `app/templates/users/list.html`
- **Architectural Impact**: Metadata text styled with `text-slate-400` yields a low contrast ratio (~2.5:1) against white backgrounds, failing WCAG 2.1 AA standards. Modal dialogs in user management do not trap keyboard focus or dismiss on the `Escape` key.
- **Recommended Remediation**: Upgrade low-contrast text to `text-slate-600` and add standard focus-trapping scripts to modal templates.

---

## Section G: Prioritized Recommended Improvements

The following improvements are systematically ordered by operational criticality:

| # | Problem | Proposed Solution | Concrete Architectural Benefit | Implementation Risk | Priority |
|---|---|---|---|---|---|
| 1 | Hardcoded admin password and user deletions in `init_db()` (`app/database.py:140-181`). | Remove credential mutations and delete queries from `app/database.py`. Restrict seeding to `scripts/seed.py`. | Eliminates password reset vulnerability on restarts; prevents deletion of seeded test/production accounts. | Low: Ensure administrative accounts exist in DB before removing reset. | **P0 (Immediate)** |
| 2 | Gunicorn 4 workers execute `init_db()` concurrently on startup (`app/main.py:50`). | Decouple DDL from application lifespan. Run migrations in a pre-start command before booting Gunicorn. | Eliminates PostgreSQL table lock contention and startup deadlocks. | Low: Requires updating `deploy.sh` to run migration script. | **P0 (Immediate)** |
| 3 | Duplicate Accepted Challan email dispatch on receiving (`routes_receiving.py:367-368`). | Delete duplicate `await send_batch([payload])` invocation on line 368. | Halves Resend quota usage on delivery finalization and eliminates recipient confusion. | Zero risk. | **P0 (Immediate)** |
| 4 | Missing negotiation rejection notifications for non-shortlisted suppliers (`routes_selection.py:377`). | In `routes_selection.py:start_negotiation`, invoke `build_rejection_notification()` for non-shortlisted suppliers. | Aligns platform with documented business workflow and informs suppliers of bid status. | Low: Verify email template formatting. | **P1 (High)** |
| 5 | Event-loop blocking WeasyPrint PDF calls in async routes (`app/work_orders/service.py:313`). | Wrap all `HTML(...).write_pdf()` invocations in `await asyncio.to_thread(...)`. | Prevents 200–800ms event loop stalls; maintains responsive HTTP latency under load. | Low: Ensure thread safety of WeasyPrint font configurations. | **P1 (High)** |
| 6 | Silent error swallowing in UI due to missing `flash-error` banner (`base.html:289`). | Add `flash-error` alert block to `base.html` matching `request.query_params.get("error")`. | Surfaced validation errors, permission denials, and delivery failures to end users. | Zero risk. | **P1 (High)** |
| 7 | Global spinner intercepts all internal `<a>` clicks, breaking AI agents (`apple_spinner.html:167`). | Remove link click interception from `apple_spinner.html`; limit spinner to async fetch/HTMX calls. | Unblocks automated Playwright/Puppeteer testing and AI agent automation. | Low: Verify manual navigation user experience. | **P1 (High)** |
| 8 | Alembic migrations abandoned in favor of raw SQL (`migrations/versions/`). | Reconfigure `migrations/env.py` for async SQLAlchemy 2.0; generate baseline migration `001_initial.py`. | Restores schema versioning, auditability, rollback capability, and CI validation. | Medium: Requires testing migration generation against SQLite and PostgreSQL. | **P1 (High)** |
| 9 | Concurrent queries on single `AsyncSession` via `asyncio.gather` on dashboard (`main.py:225`). | Replace `asyncio.gather` with sequential `await db.execute(...)` statements. | Prevents `InterfaceError` on PostgreSQL and stops dashboard stats zeroing out. | Zero risk. | **P2 (Medium)** |
| 10 | Client-side Tailwind CSS runtime compilation via CDN (`base.html:11`). | Pre-compile static Tailwind CSS using Tailwind CLI or PostCSS; link static stylesheet `/static/css/app.css`. | Eliminates 300–800ms client compile latency, eliminates FOUC, and removes external CDN dependency. | Low: Requires setting up a lightweight build step or standalone Tailwind binary. | **P2 (Medium)** |
| 11 | Global exception handler returns raw JSON on HTML pages (`app/main.py:90-96`). | Check `Accept` header in exception handler; render styled `500.html` template for browser requests. | Prevents exposing internal code stack traces and improves end-user UX during failures. | Low. | **P2 (Medium)** |
| 12 | Developer scratch files tracked in Git root (`replace.py`, `scratch.py`, etc.). | Delete scratch files from repository and add them to `.gitignore`. | Cleans repository root, avoids deployment of dead code, and reduces confusion. | Zero risk. | **P3 (Low)** |

---

## Section H: Phased Implementation Roadmap

```
  ┌────────────────────────────────────────────────────────────────────────┐
  │ Phase 1: Security, Startup Sanitization & Concurrency (Week 1)        │
  │ - Eliminate hardcoded passwords & destructive deletions in init_db()   │
  │ - Decouple DDL from lifespan; add pre-start migration hook in deploy   │
  │ - Add admin seed check in deploy.sh to prevent fresh VPS lockout       │
  │ - Remove duplicate Accepted Challan email dispatch line               │
  └───────────────────────────────────┬────────────────────────────────────┘
                                      │
                                      ▼
  ┌────────────────────────────────────────────────────────────────────────┐
  │ Phase 2: Schema Migration Modernization & Alembic Async (Week 2)       │
  │ - Reactivate Alembic with async SQLAlchemy 2.0 engine support          │
  │ - Generate baseline migration (001_baseline_schema.py) for 15 tables   │
  │ - Preserve native_enum=False for continuous SQLite test compatibility  │
  │ - Deprecate raw ALTER TABLE statements in app/database.py             │
  └───────────────────────────────────┬────────────────────────────────────┘
                                      │
                                      ▼
  ┌────────────────────────────────────────────────────────────────────────┐
  │ Phase 3: High-Priority Defect Remediation & Async Perf (Week 3)        │
  │ - Offload WeasyPrint to asyncio.to_thread with asyncio.Semaphore(2)    │
  │ - Implement documented negotiation rejection email dispatch            │
  │ - Sequentialize dashboard queries to prevent asyncpg InterfaceError   │
  │ - Extract inline HTML email strings to Jinja2 template files          │
  └───────────────────────────────────┬────────────────────────────────────┘
                                      │
                                      ▼
  ┌────────────────────────────────────────────────────────────────────────┐
  │ Phase 4: Frontend Build Pipeline & UX / AI-Agent Hardening (Week 4)   │
  │ - Add flash-error toast banner in base.html                            │
  │ - Tame AppleLoader global link click hijacking in apple_spinner.html   │
  │ - Compile static CSS via Tailwind CLI with dynamic class safelist      │
  │ - Add styled 404 and 500 error templates                               │
  └───────────────────────────────────┬────────────────────────────────────┘
                                      │
                                      ▼
  ┌────────────────────────────────────────────────────────────────────────┐
  │ Phase 5: Documentation Synchronization & Repository Hygiene (Week 5)  │
  │ - Synchronize README.md, ARCHITECTURE.md, LIFECYCLE.md, CHECKPOINT.md  │
  │ - Sync pyproject.toml dependencies with requirements.txt               │
  │ - Remove scratch.py, replace.py, scratch_out.txt from Git tracking    │
  │ - Setup minimal GitHub Actions workflow for pytest and ruff            │
  └────────────────────────────────────────────────────────────────────────┘
```

### 8.1 Phase 1: Critical Security, Startup Sanitization & Concurrency Stabilization
- **Objectives**: Eliminate credential exposure, stop demo user deletion, prevent multi-worker startup race conditions, establish admin user seeding safeguards on fresh VPS deployments, and fix duplicate email dispatch.
- **Affected Files**:
  - `app/database.py:140-181`, `299-340`
  - `app/main.py:46-63`
  - `app/requisitions/routes_receiving.py:367-368`
  - `deploy.sh`
  - `scripts/seed.py`
- **Dependencies**: None.
- **Architectural Benefits**: Prevents unintended password resets on server reboot, stops data destruction of seeded accounts, and ensures worker processes boot cleanly without PostgreSQL DDL lock contention.
- **Potential Regression Risks & Implementation Safeguards**:
  - Existing deployments relying on startup credential resets must ensure the admin account exists in PostgreSQL prior to deployment.
  - *Fresh VPS Deployment Prerequisite*: Removing auto-seeding from `init_db()` while `/auth/signup` is permanently disabled (HTTP 303 redirect) creates a severe administrative lockout hazard if `scripts/seed.py` is not executed. As a mandatory prerequisite, `deploy.sh` or the VPS provisioning workflow must execute a verification probe (`SELECT COUNT(*) FROM user_profiles`) and trigger `python scripts/seed.py` if the user table is empty before launching Uvicorn worker processes.
- **Verification Procedure**:
  - Run `./.venv/bin/pytest` -> 115 tests pass.
  - Verify line 368 deletion via `git diff app/requisitions/routes_receiving.py`.
  - Boot FastAPI application twice; confirm `admin@wenerbd.com` credentials remain unchanged.
  - Verify empty DB boots with seed check in `deploy.sh`, confirming administrative access is provisioned safely.

### 8.2 Phase 2: Schema Migration Modernization & Alembic Async Reactivation
- **Objectives**: Restore standard Alembic schema migrations and eliminate manual raw SQL DDL from runtime startup code.
- **Affected Files**:
  - `migrations/env.py`
  - `migrations/versions/001_baseline_schema.py` (new)
  - `app/database.py:74-380`
  - `Makefile`
- **Dependencies**: Completion of Phase 1.
- **Architectural Benefits**: Introduces version-controlled, auditable schema migrations with rollback support, eliminating runtime schema drift between environments.
- **Potential Regression Risks & Implementation Safeguards**:
  - Dialect discrepancies between PostgreSQL and SQLite types (e.g. `UUID` vs `VARCHAR(36)`).
  - *Enum Cross-Database Compatibility Safeguard*: `RequisitionStatus` currently uses `native_enum=False` (persisted as `VARCHAR(50)`). If an Alembic migration autogenerates PostgreSQL native `ENUM` types, it will break compatibility with SQLite test fixtures unless dialect-specific branches are used. Remediate by strictly maintaining `native_enum=False` across all SQLAlchemy model definitions and Alembic migration scripts to ensure continuous cross-database testability.
- **Verification Procedure**:
  - Run `alembic upgrade head` on a fresh SQLite and PostgreSQL database.
  - Verify all 15 tables are created with proper indexes and unique constraints.
  - Execute test suite (`./.venv/bin/pytest`).

### 8.3 Phase 3: High-Priority Defect Remediation & Async Performance Optimization
- **Objectives**: Eliminate event loop stalls during PDF rendering via bounded thread offloading, dispatch missing negotiation rejection notices, and eliminate dashboard query collisions.
- **Affected Files**:
  - `app/work_orders/service.py:313`
  - `app/reports/pdf_service.py:10`
  - `app/quotations/routes_vendor.py:101`
  - `app/requisitions/routes_receiving.py:346`
  - `app/requisitions/routes_selection.py:377-587`
  - `app/main.py:225-237`
  - `app/templates/emails/` (new template directory)
- **Dependencies**: Completion of Phase 1.
- **Architectural Benefits**: Reduces API latency under concurrent load, completes the documented negotiation workflow, and stabilizes dashboard statistics.
- **Potential Regression Risks & Implementation Safeguards**:
  - Ensure thread-safe access to Jinja2 template rendering environments when offloaded to `asyncio.to_thread`.
  - *WeasyPrint Concurrency & Memory Pressure Safeguard*: Offloading WeasyPrint to `asyncio.to_thread` delegates work to Python's unbounded `ThreadPoolExecutor`. Under burst traffic (e.g. batch download of multiple work orders and challans), rendering 10+ PDFs concurrently would cause severe RAM spikes (50–100MB per render) on a 2GB VPS, triggering the Linux Out-Of-Memory (OOM) killer. Remediate by wrapping all PDF rendering invocations in an explicit `asyncio.Semaphore(2)` (or configurable concurrency limit) to cap simultaneous WeasyPrint rendering threads and protect host memory.
- **Verification Procedure**:
  - Trigger simultaneous PDF downloads while pinging `GET /health` to confirm zero event loop blocking.
  - Stress-test concurrent PDF renders with 10 parallel requests; verify memory usage stays bounded by the semaphore limit without worker crashes.
  - Execute negotiation trigger test; verify non-shortlisted vendor receives rejection payload.

### 8.4 Phase 4: Frontend Build Pipeline, UI/UX Hardening & AI-Agent Compatibility
- **Objectives**: Surface application error notifications, eliminate client-side Tailwind compilation overhead with dynamic class safelisting, unblock AI agent browser interactions, and provide styled error views.
- **Affected Files**:
  - `app/templates/base.html:289-300`
  - `app/templates/public_base.html`
  - `app/templates/components/apple_spinner.html:167-192`
  - `app/templates/errors/500.html` (new)
  - `app/templates/errors/404.html` (new)
  - `app/main.py:90-96`
  - `tailwind.config.js` (new)
- **Dependencies**: Completion of Phase 3.
- **Architectural Benefits**: Eliminates client-side compilation delays, stops layout shifts, surfaces validation feedback, and enables headless browser automation.
- **Potential Regression Risks & Implementation Safeguards**:
  - *Tailwind Pre-compilation Dynamic Class Purging Safeguard*: Several Jinja2 templates (e.g. `status_badge.html`, `users/list.html`) construct Tailwind classes dynamically via string concatenation (e.g. `bg-brand-50`, `text-accent-700`, `bg-warn-100`). Standard Tailwind CSS tree-shaking will purge these dynamically assembled classes from the pre-compiled CSS bundle. Remediate by configuring `tailwind.config.js` with an explicit `safelist` pattern covering all dynamic badge and role color variants (e.g. `/^(bg|text|border)-(brand|navy|accent|warn|danger)-(50|100|200|500|600|700|800)$/`).
- **Verification Procedure**:
  - Trigger error redirects (e.g. `/?error=Test+Message`); verify red banner appears.
  - Run automated headless script clicking internal navigation links; confirm zero `ElementClickInterceptedException` errors.
  - Inspect generated CSS bundle to verify safelisted dynamic classes are present and badges render with full styling.

### 8.5 Phase 5: Documentation Synchronization, Packaging & Repository Hygiene
- **Objectives**: Synchronize repository documentation with actual codebase reality, harmonize dependencies, clean scratch files, and establish basic CI automation.
- **Affected Files**:
  - `README.md`, `ARCHITECTURE.md`, `CHECKPOINT.md`, `LIFECYCLE.md`
  - `pyproject.toml`
  - `replace.py`, `scratch.py`, `scratch_replace.py`, `scratch_out.txt`, `homepage-sample.jpeg` (deletion)
  - `.github/workflows/ci.yml` (new)
- **Dependencies**: Completion of Phases 1 through 4.
- **Architectural Benefits**: Provides a clean developer onboarding experience, accurate architectural documentation, and automated regression guards on pull requests.
- **Potential Regression Risks**: None.
- **Verification Procedure**:
  - Run `pip install -e .` in a fresh virtual environment; verify all dependencies resolve.
  - Verify `git status` shows clean repository root.

---

## Section I: Live Server Reconnaissance & Verified Infrastructure Data

Following the initial static codebase inspection, live, read-only reconnaissance was conducted on the production server (`72.61.127.161`) to resolve all previously unverified assumptions with empirical runtime data.

### 9.1 Verification Matrix: Previously Unverified Assumptions

| # | Focus Area | Previous Status | Verified Live Runtime Reality |
|---|---|---|---|
| **1** | **Host OS & Metrics** | *Unverified* | **Debian GNU/Linux 13 (trixie)**, Kernel `6.12.111+deb13-amd64` x86_64.<br>• CPU: AMD EPYC 9354P 32-Core Processor (4 vCPUs allocated, load: `0.56, 0.37, 0.34`).<br>• RAM: 15 GiB total (2.6 GiB used, 7.0 GiB free, 13 GiB available, 0B swap).<br>• Disk: 197 GiB NVMe (`/dev/sda1`), 9.4 GiB used, 180 GiB available (5% utilization).<br>• Host Uptime: 30+ days continuous. |
| **2** | **PostgreSQL Volume & State** | *Unverified* | **PostgreSQL 18.6** in Alpine Docker container (`dppdqhkepjxmfeo7z6j9x41m`).<br>• Database: `wes_vendor` owned by `wes_vendor_app`, size: **8,974 kB (~8.8 MB)**.<br>• Schema: Exactly 15 tables, 0 Alembic migration table (confirming startup raw DDL).<br>• Live Rows: 120 audit logs, 60 vendor links, 26 quotations, 21 active vendors, 12 requisitions (5 in progress, 2 negotiating, 2 work order issued, 1 draft, 1 awarded, 1 cancelled), 7 user profiles, 4 categories, 3 decisions, 2 work orders, 1 system settings row. |
| **3** | **Coolify / PaaS Layer** | *Unverified* | **Coolify 4.7.5 actively orchestrates the production environment**.<br>• Traefik v3.6 (`coolify-proxy`) terminates SSL for `procurement.wenerbd.cloud` and reverse-proxies to container port 3000.<br>• Builder: Railpack v0.43.0 via BuildKit deploying commit `dfd9a40` on branch `vps-deployment`.<br>• Runtime: Gunicorn with 2 Uvicorn workers (`gunicorn -k uvicorn.workers.UvicornWorker -w 2 --timeout 120 --bind 0.0.0.0:3000 app.main:app`).<br>• `scripts/vps_setup.sh` and `deploy.sh` are legacy non-containerized setup scripts not used in production. |
| **4** | **Resend Email Health & Quotas** | *Unverified* | **Resend Mail Service is Operational** (`/resend-health`).<br>• Domain: `wenerbd.cloud` in `ap-northeast-1` region, **Verified**.<br>• Monthly Quota: 20 / 3,000 consumed (2,980 emails left, 99.33% available).<br>• Daily Quota: 0 / 100 consumed today (100% available). Rate limit: 10 req/s.<br>• Delivery Status: 100% of recent 20 emails delivered with full CC recipients (`mahmudtarek1971@gmail.com`, `tmtnazir@gmail.com`, `2222718@iub.edu.bd`, `factorygm.wener@gmail.com`). |
| **5** | **Storage & Backup Architecture** | *Unverified* | **CRITICAL ARCHITECTURAL DEFICIENCIES DISCOVERED**:<br>• *Uploads Storage*: `/var/wes-vendor/uploads` is stored on the container's **ephemeral overlayfs** (`HostConfig.Binds = None`, `Mounts = []`). Holds 14 vendor quotation PDFs/JPGs, 16 RFQ PDFs, and 1 PO PDF. Any container rebuild without volume binding will destroy uploaded vendor documents.<br>• *Database Backups*: Coolify runs daily automated pg_dump at 03:00 UTC (`9r9fnvmrvhjsmrc5sho6djgv`), but `databases_to_backup = 'wnere'` with `dump_all = false`. **`wes_vendor` is completely excluded from automated backups!** |

### 9.2 Empirical Runtime Discrepancies & Live Findings

1. **Multi-Worker DDL Race Condition Confirmed in Live Logs**:
   Inspection of `docker logs` on the running application container revealed active transaction aborts during startup:
   ```text
   Index creation skipped: (sqlalchemy.dialects.postgresql.asyncpg.Error) current transaction is aborted, commands ignored until end of transaction block
   [SQL: CREATE INDEX IF NOT EXISTS idx_requisitions_status ON requisitions(status)]
   ...
   Index creation skipped: ...
   [INFO] Application startup complete.
   ```
   Because multiple Gunicorn workers concurrently execute `init_db()`, one worker acquires DDL locks while the other encounters transaction aborts, resulting in skipped index creation.

2. **SQLAlchemy Cartesian Product Query Warning**:
   Live container logs captured recurring SQL execution warnings:
   ```text
   SAWarning: SELECT statement has a cartesian product between FROM element(s) "cash_purchases" and FROM element "anon_1". Apply join condition(s) between each element to resolve.
   ```
   This originates from an unjoined query in the dashboard statistics or cash purchase summary route.

3. **Active Live Data Safety Priority**:
   Prior to implementing new feature modules or refactoring, two critical operational risks must be safeguarded:
   - Persisting `/var/wes-vendor/uploads` via a Docker volume bind mount in Coolify.
   - Adding `wes_vendor` to Coolify's daily database backup configuration (`databases_to_backup = 'wnere,wes_vendor'` or `dump_all = true`).

---
*Report Compiled and Authenticated by the Architectural Reconnaissance Team.*  
*Repository: `wes-vendor` | Date: 2026-11-15 | Verification: 115 Passed Unit/Integration Tests + Live VPS Reconnaissance.*
