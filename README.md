<!-- docs:start -->
# Compliance

Inspection and compliance management system with a FastAPI backend, relational
domain model, evidence attachments, archive/restore workflows, role-based
authorization, and AI-assisted site-history analysis.

This is a portfolio-grade production deployment baseline. It is designed for
local demos, technical review, and controlled internal deployments with
database-backed API design, traceable operations, and human-reviewed AI output.
It is not a compliance-certified or regulated-data platform by itself; real
client deployments still require organization-specific security, privacy,
retention, monitoring, and legal review.

[![CI](https://github.com/elliottbache/compliance/actions/workflows/ci.yaml/badge.svg)](https://github.com/elliottbache/compliance/actions/workflows/ci.yaml)
[![codecov](https://codecov.io/github/elliottbache/compliance/graph/badge.svg?token=kNwbaexX4N)](https://codecov.io/github/elliottbache/compliance)
[![Release](https://img.shields.io/github/v/release/elliottbache/compliance)](https://github.com/elliottbache/compliance/releases)
[![License: PolyForm Noncommercial 1.0.0](https://img.shields.io/badge/license-PolyForm_NC_1.0.0-525252?style=flat-square)](https://polyformproject.org/licenses/noncommercial/1.0.0/)

![Python](https://img.shields.io/badge/Python-3.12-blue?logo=python&logoColor=white)
![FastAPI](https://img.shields.io/badge/FastAPI-0.140-blue?logo=fastapi&logoColor=white)
![SQLAlchemy](https://img.shields.io/badge/SQLAlchemy-2.0-blue)
![PostgreSQL](https://img.shields.io/badge/PostgreSQL-16-blue?logo=postgresql&logoColor=white)
![Pydantic](https://img.shields.io/badge/Pydantic-v2-blue)
![Alembic](https://img.shields.io/badge/Alembic-migrations-blue)
![Anthropic](https://img.shields.io/badge/AI-Anthropic-blue)
![React](https://img.shields.io/badge/React-19-blue?logo=react&logoColor=white)
![TypeScript](https://img.shields.io/badge/TypeScript-5.7-blue?logo=typescript&logoColor=white)
![Vite](https://img.shields.io/badge/Vite-6-blue?logo=vite&logoColor=white)
![Docker](https://img.shields.io/badge/Docker-Compose-blue?logo=docker&logoColor=white)
![pytest](https://img.shields.io/badge/tests-pytest-blue?logo=pytest&logoColor=white)
![ruff](https://img.shields.io/badge/lint-ruff-blue)
![Sphinx](https://img.shields.io/badge/docs-Sphinx-blue?logo=sphinx&logoColor=white)

## What This Project Demonstrates

- FastAPI route design with typed Pydantic request and response schemas.
- SQLAlchemy 2.0 ORM modeling for a compliance inspection domain.
- Alembic migration history for schema changes.
- Service-layer business logic separated from route handlers.
- Structured conflict handling for missing parents, uniqueness conflicts,
  archive state, upload problems, and AI failures.
- Evidence attachment metadata, upload, download, archive, and restore flows.
- Archive/restore behavior for main domain records.
- JWT-based authentication with role-based authorization.
- Hierarchical roles: `admin > inspector > reviewer > viewer`.
- Persistent audit events for traceable business and security actions.
- AI site-history analysis with deterministic mock mode and optional Anthropic
  mode.
- BOE document parsing and freshness-gated RAG clause synchronization.
- Backend, service, database, auth, and LLM tests with pytest.
- A small React/Vite frontend that exercises the demo workflow.

## Current Status

The backend is the strongest part of the project. It has broad route, service,
database, auth, and LLM test coverage. The frontend is intentionally lightweight
and exists to demonstrate site history, attachment loading, AI analysis, and
Markdown generation. Production Docker, Caddy reverse proxy, audit logging,
backup/restore scripts, malware scanning, and an operator runbook are included.
Several user-lifecycle and monitoring features are documented as deferred
post-1.0 work rather than hidden assumptions.

AI output is always treated as a draft for human review. It should not be used
as an official compliance decision.

## Backend Scalability Engineering

An independent scalability extension of the original professional Compliance application investigates how a Python/FastAPI and PostgreSQL backend could support a multinational Testing, Inspection and Certification (TIC) organization. The study covers workload modelling, load testing, database performance, concurrency, storage scalability, reliability, resilience and high availability, with architectural decisions driven by measured bottlenecks.

The first phase targets self-managed infrastructure, followed by a planned AWS deployment and scaling study.

**Current status:** Workload modelling, system requirements, baseline architecture and benchmarking methodology are defined. The medium-scale synthetic dataset has been independently validated with exact population counts and relationship means, no validation errors or warnings, maximum cumulative probability differences below 6.2 percentage points and mean attachment-size deviation below 0.5%. These are dataset-validation results, not application performance measurements.

[Reproduce the scalability experiments](scalability/README.md) (installation, dataset preparation, validation and evidence).

### Workload and Data Volume

The synthetic workload uses the publicly reported workforce of [SGS](https://www.sgs.com/en/our-company/about-sgs) as a scale reference, assuming 7,500 active users generating one API request per minute. No internal SGS traffic or client data is used.

| Target | Medium business | Large business | Multinational |
| --- | ---: | ---: | ---: |
| Employees | 150 | 4,000 | 100,000 |
| Time regions | 1 | 2 | 3 |
| Sustained requests/s (indefinite) | 0.5625 | 7.5 | 125 |
| Extended peak requests/s (10–15 min target) | 1.125 | 15 | 250 |
| Burst requests/s (60 s) | 2.8125 | 37.5 | 625 |
| Clients | 2,250 | 60,000 | 1,500,000 |
| Sites | 2,475 | 66,000 | 1,650,000 |
| Users | 128 | 3,400 | 85,000 |
| Inspectors (subset of users) | 75 | 2,000 | 50,000 |
| Regulations | 150 | 4,000 | 100,000 |
| Rules | 4,500 | 120,000 | 3,000,000 |
| Certifications | 34,650 | 924,000 | 23,100,000 |
| Findings | 346,500 | 9,240,000 | 231,000,000 |
| Attachments | 693,000 | 18,480,000 | 462,000,000 |
| **Total modelled entities** | **1,083,600** | **28,896,000** | **722,400,000** |
| Logical attachment storage | 3.465 TB | 92.4 TB | 2.31 PB |
| Annual attachment growth | 495 GB | 13.2 TB | 330 TB |
| Sustained payload bandwidth | 1.8 Mbps | 24 Mbps | 400 Mbps |
| Extended peak payload bandwidth | 3.6 Mbps | 48 Mbps | 800 Mbps |
| Burst payload bandwidth | 9 Mbps | 120 Mbps | 2 Gbps |

Request mix: 41% list browsing, 41% related-data retrieval, 7% writes, 6% attachment uploads, 2% attachment downloads, 2% AI analyses and 1% authentication.

Retained-data volumes scale proportionally with workforce, assuming seven years of retention. Request rates also reflect one active time region at a time, retaining the conservative rounding in the multinational reference model. The synthetic attachment distribution has a 5 MB mean and 100 MB maximum. Storage estimates exclude redundancy and overhead; bandwidth combines upload and download payloads. The original modelled entity total counts inspectors rather than all users and excludes supporting tables; it is not a physical database row count.

### Baseline Architecture and Benchmarking Scope

The documented baseline uses FastAPI, SQLAlchemy, PostgreSQL/pgvector, React/Vite, Caddy, host attachment storage, ClamAV and Anthropic/Ollama. The designated pre-scaling baseline is `v1.1.0`.

**Incremental scaling methodology.** At each stage, the existing architecture is benchmarked before introducing changes. Request rates and dataset sizes are varied independently to isolate bottlenecks. Architectural improvements are driven by measurements and evaluated through controlled before-and-after comparisons. Isolated operation tests support baseline characterization and architectural improvements; mixed workload tests are reserved for the end of each stage. The mixed workload runs all seven categories concurrently at the request proportions specified above.

### Benchmarking Strategy and Test Overview

**Isolated operation tests** exercise one request category at a time across the complete application to identify bottlenecks and evaluate architectural improvements. **End-of-stage tests** exercise the integrated application under mixed workloads: endurance at every stage, and failure injection at the large and multinational stages.

| Test class | Test | Stages | Workload | Demand / duration | Configurations per stage |
| --- | --- | --- | --- | --- | ---: |
| Isolated operation | Sustained | All | Individual | 1×; 5 or 10 min | 7 |
| Isolated operation | Extended peak | All | Individual | 2×; 10 min | 7 |
| Isolated operation | Burst | All | Individual | 5×; 60 s | 7 |
| End-of-stage | Endurance | All | Mixed | 1× with 5× bursts; 1–8 h | 1 |
| End-of-stage | Resilience | Large | Mixed | 1×; 5–60 min faults | 7 |
| End-of-stage | Resilience and high availability | Multinational | Mixed | 1×; 10–120 min faults | 7 |

Multipliers refer to the applicable sustained rate. Durations refer to measurement at the stated demand or the injected fault, excluding warm-up, stabilization, recovery and draining. There are **80 mandatory configurations**: 22 medium, 29 large and 29 multinational (63 isolated operation, three endurance and 14 failure injection). Repeated runs and optional diagnostics are additional.

**Requirements applicability**

| Requirement | Isolated: sustained | Isolated: peak | Isolated: burst | End-of-stage: endurance | End-of-stage: failure injection |
| --- | :---: | :---: | :---: | :---: | :---: |
| Prescribed submission rate | ✓ | ✓ | ✓ | ✓ | ✓ |
| Steady-load latency | ✓ | ✓ | ✓ | ✓ | † |
| Burst latency | — | — | ✓ | ✓ | — |
| Error-rate requirements | ✓ | ✓ | ✓ | ✓ | † |
| Stabilization | ✓ | ✓ | ✓ | ✓ | ✓ |
| Extended-peak recovery | — | ✓ | — | — | — |
| 60 s burst responsiveness recovery | — | — | ✓ | ✓ | — |
| 20 min AI backlog recovery | — | — | † | ✓ | — |
| Latency drift ≤ 5% | — | — | — | ✓ | — |
| Memory growth ≤ 1 MB/h/service | — | — | — | ✓ | — |
| Failure interruption limits | — | — | — | — | ✓ |
| Fault isolation | — | — | — | — | ✓ |
| Failure-specific recovery deadlines | — | — | — | — | ✓ |
| Manual intervention restrictions | — | — | — | — | ✓ |
| Correctness and security | ✓ | ✓ | ✓ | ✓ | ✓ |
| Targeted correctness verification | ✓ | ✓ | ✓ | — | — |
| Comprehensive global reconciliation | — | — | — | ✓ | ✓ |

✓ = applicable; † = conditionally applicable; — = not a dedicated acceptance criterion for this test. All requirements apply to the relevant operation categories. Failure injection uses normal latency and reliability targets subject to permitted interruption and degradation allowances; fault-related results are assessed separately. Resource consumption remains monitored during faults, but endurance growth limits do not apply during the injected failure. AI backlog recovery applies only to AI workloads; extended-peak recovery has no separate deadline. Reliability conclusions depend on sample size. Correctness and security apply throughout.

### Common Testing Principles

**General principles**

- **Representative demand:** Open-loop submission is independent of response times. For rate `r` requests/s, intervals are uniformly jittered between `0.5/r` and `1.5/r` seconds. Individual categories use prescribed stage rates, even when sparse. Attachment sizes are sampled independently of arrival intervals.
- **Measurement:** Actual submission rate, completed throughput, per-category p50/p95 latency, errors and data volumes are recorded. Acceptance and completion latency are distinguished when required. Requests belong to their submission phase, even when completed later. Phase percentiles use all applicable observations. Sparse results or generator limitations may make a test inconclusive.
- **Controlled comparisons:** Workload, dataset and environment are comparable across before/after tests. Rates and dataset sizes may also be varied independently to isolate limitations. Reproducibility and correctness procedures are described below.

### Performance and Reliability Targets

| Operation | Steady p50 | Steady p95 | Burst p50 | Burst p95 |
| --- | ---: | ---: | ---: | ---: |
| List browsing | 150 ms | 450 ms | 450 ms | 1.35 s |
| Record creation and updates | 100 ms | 300 ms | 300 ms | 900 ms |
| Related-data retrieval and authentication | 300 ms | 1 s | 1 s | 3.33 s |
| Attachment upload/download (5 MB) | 2 s | 5 s | 5 s | 12.5 s |
| Attachment upload/download (100 MB) | 8 s | 16 s | 16 s | 32 s |
| AI request acceptance | 100 ms | 300 ms | 300 ms | 900 ms |
| AI analysis completion | 60 s | 5 min | 5 min | 12 min |

Steady targets apply to sustained and extended peak loads. Each operation category is evaluated separately, including categories with identical latency targets. Success-rate targets are 99.99% per non-AI category and 99.9% for completed AI analyses, including during bursts. Normal API and AI acceptance responsiveness must recover within 60 seconds after a burst; the AI backlog must return to pre-burst levels within 20 minutes.

### Isolated Operation Tests

Seven individual categories under three profiles give 21 configurations per stage (63 overall), not a fixed number of executions. Testing progresses from sustained to extended peak to burst. Relevant tests are repeated after improvements; a clear failure can end a test early.

| Profile | Demand | Measurement after stabilization |
| --- | ---: | --- |
| Sustained | 1× | 5 min; 10 min for AI completion |
| Extended peak | 2× | Sustained reference, 10 min peak, then recovery |
| Short burst | 5× | Sustained reference, 60 s burst, then recovery |

- **Stabilization:** Prescribed submission rate and corresponding throughput are achieved, with no persistent upward trend in latency or memory. The observation period is 5 min (10 min for AI completion), with a timeout of twice the applicable period. The same criteria apply to formal validation.
- **Recovery:** Sustained demand continues after a peak or burst. Normal latency, throughput and error requirements establish recovery; the pre-event latency need not be reproduced. Burst deadlines remain 60 s for normal API and AI acceptance responsiveness and 20 min for the AI backlog to return to normal. Sparse observations may make a deadline inconclusive. Peak recovery has no separate deadline. Final draining stops new requests and lets accepted work settle for reconciliation.

### End-of-stage Endurance Tests

One mixed workload per stage runs under sustained demand with repeated 60-second bursts at 5× the sustained rate. Individual endurance runs, separate short mixed tests (including the 10 min mixed extended peak), sustained overload and unusually large queries or transfers are optional diagnostics.

| Planned measurement | Medium | Large | Multinational |
| --- | ---: | ---: | ---: |
| Mixed workload | 8 h | 1 h 7 min | 1 h |

- **Duration:** 1–8 h, targeting 30,000 total mixed submissions at the sustained rate, excluding stabilization and draining. This is not a per-category sample target. Under an independent-outcomes model, 29,956 evaluated outcomes with zero failures per category support a 99.99% lower reliability bound at one-sided 95% confidence.
- **Bursts:** The mandatory first burst starts 10 min after stabilization; subsequent bursts begin with probability 1/240 per eligible minute. Recovery may be interrupted, but bursts do not overlap. Interrupted recoveries and already missed deadlines are recorded; final recovery is assessed normally.
- **Endurance:** Compare first and final 10 min of steady-period p50/p95 latency (maximum 5% increase, with absolute targets still applicable). Persistent memory growth is limited to 1 MB/h per service, estimated by regression over the final 10 min of steady measurement (21 samples at 30 s intervals). Burst and recovery intervals are excluded from drift/growth assessment but not reliability counts.
- **Reliability:** Each non-AI category is assessed separately in isolated operation and end-of-stage endurance tests. Fewer than 30,000 evaluated outcomes permit up to two unexpected failures as preliminary screening; at or above 30,000, the observed error rate must not exceed 0.01%. All failures are investigated. Sample counts, observed rates and one-sided confidence bounds accompany formal results; sparse samples or correlated errors limit inference. Simulated AI outcomes cannot establish real-provider reliability.
- **Integrity:** Comprehensive applicable state and file verification follows draining, outside the measurement period.

### Resilience and High Availability

The three stages progressively extend the engineering scope:

- **Medium:** Scalability, with mandatory correctness, security, normal-operation reliability and safe error handling.
- **Large:** Scalability and resilience, including controlled degradation, data integrity and recovery under component failures.
- **Multinational:** Scalability, resilience and high availability, with automatic application recovery and bounded interruption even when an internal component remains unavailable.

Seven isolated failures are evaluated under sustained mixed traffic at the large and multinational stages. These are acceptance targets, not measured results.

| Failure scenario | Large: fault | Large: max. interruption | Large: recovery | Large: total | Multinational: fault | Multinational: max. interruption | Multinational: recovery | Multinational: total |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| AI API unavailable | 20 | 0† | 30‡ | 50 | 20 | 0† | 30‡ | 50 |
| AI API returns 5xx | 20 | 0† | 30‡ | 50 | 20 | 0† | 30‡ | 50 |
| Database unavailable | 10 | 11 | 1 | 11 | 20 | 2 | 5§ | 20 |
| One FastAPI worker down | 5 | 1 | 1 | 6 | 10 | 0 | 1 | 11 |
| Storage full | 60 | 61 | 1 | 61 | 120 | 5 | 1 | 121 |
| Storage unavailable | 10 | 11 | 1 | 11 | 20 | 1 | 1 | 21 |
| ClamAV unavailable | 20 | 20† | 10‡ | 30 | 40 | 10† | 20‡ | 60 |
| **Total measurement** | | | | **219** | | | | **333** |

All durations are in minutes. Recovery is a fixed acceptance deadline after component restoration except where indicated. Total measurement is the fault duration plus the applicable post-restoration recovery window, excluding warm-up, stabilization, final draining and correctness verification.

† Request acceptance interruption. ‡ Backlog clearance deadline. § Multinational database performance must recover within five minutes of service resumption, during the injected fault; no additional post-restoration recovery window is allocated.

**Common failure requirements**

- **Recovery:** Immediate recovery is assumed to finish in 60 seconds. The multinational database must recover normal performance within five minutes after service resumes.
- **Latency:** Worker failures at either scale and multinational storage failures permit at most a 10% latency increase over the corresponding latency measured during the final successful stabilization window, after the interruption. Unaffected operations retain normal targets subject to the worker-failure allowance.
- **Error handling:** Normal error-rate targets exclude only permitted interruptions for affected operations. Fault-induced failed requests must return a controlled error within one second.
- **Data integrity and security:** Data integrity and authorization requirements apply throughout.
- **Manual intervention:** Manual application recovery is allowed at the large stage except for AI provider failures, and is not allowed at the multinational stage. Removing the injected component fault is distinct from manual application recovery.
- **Resource consumption:** Endurance resource-growth limits are suspended during failures, but resource use and outstanding work are monitored.

**Deferred processing requirements**

- **AI analysis:** AI requests must continue to be accepted normally during provider outages. The backlog must return to its normal level within 30 minutes of provider restoration. External AI completion remains provider-dependent.
- **Attachment scanning:** During ClamAV outages, uploads must meet normal acceptance targets outside the permitted interruption. Unscanned attachments remain quarantined. The scanning backlog must return to its normal level within 10 minutes (large) or 20 minutes (multinational) after restoration.

### End-of-stage Failure Injection Tests

Each of the seven faults is introduced separately under sustained mixed demand (7.5 requests/s at the large stage and 125 requests/s at the multinational stage), without peaks or bursts. Demand remains constant from warm-up through stabilization, fault injection and any post-restoration recovery window.

1. Warm up and apply the common stabilization criteria. Use the entire final successful stabilization window as the pre-failure reference for latency, throughput, errors, resource use and applicable backlog levels.
2. Inject one fault immediately after stabilization and maintain it for the duration in the failure scenario table above. Assess interruption, degradation, isolation and applicable recovery deadlines while the component remains unavailable.
3. Restore the component and continue sustained demand for the full prescribed recovery window, where applicable. Record actual recovery time; missing a deadline fails the test. Insufficient observations yield an inconclusive comparison unless a violation has already been established. For the multinational database scenario, service must resume within two minutes and normal performance within five minutes of resumption, while the component remains unavailable for 20 minutes. Restoring it must not introduce another interruption.
4. Stop submissions at the end of the fixed measurement window, drain accepted work, reconcile persisted state and restore the environment before the next scenario.

Deliberate failure results are separate from normal-operation reliability.

### Workload Specifications

All categories use seeded selection where randomness is required and the same open-loop timing rules. Payload values, filter combinations, selection rules and correctness checks are defined in the technical case study.

| Category | Workload design |
| --- | --- |
| List browsing (41%) | Cycle through GET collections for attachments, clients, certifications, certifiers, findings, rules, regulations and sites. Retrieve the last five available pages (100 records/page) where supported, without optional filters; use default archive behaviour. |
| Related-data retrieval (41%) | 80% filtered collection requests cycling through eligible endpoints, 20% site histories. Randomly select compatible predefined filter pairs and consistent IDs from preselected data-rich sites; exclude archived records; retrieve small collections and site histories without pagination, and paginate large collections where supported. Baseline API limitations are retained. |
| Record creation and updates (7%) | 80% inserts, 20% updates; cycle through supported non-attachment operations weighted by corresponding entity counts, normalized separately. Select valid initial parent records and update IDs randomly. |
| Attachment uploads (6%) | Pregenerated valid representative files at logarithmically spaced sizes; choose the nearest size for the sampled format and target size. Random valid record associations, typical metadata and ClamAV scanning for all uploads. |
| Attachment downloads (2%) | Randomly select initial attachments using the upload format and size distributions; allow repeated downloads and transfer complete files. |
| AI analysis (2%) | Select sites with substantial inspection history; repeated analyses permitted. Fixed configuration, site ID input and RAG enabled. |
| Authentication (1%) | Random users with replacement: 80% inspectors, 15% reviewers, 5% viewers; 95% valid and 5% invalid credentials. Expected rejections are not unexpected failures. |

**Attachment payloads:** PDF 20%, JPEG 30%, PNG 30%, TXT 10%, DOCX 10% for both transfer directions. The realized size distribution is checked against the 5 MB mean and 100 MB maximum. Reused base content may influence caching, block-level deduplication and scanning costs; this is a methodological limitation.

**AI provider model**

- A preset simulated provider is calibrated with small, medium and large analysis inputs (inspection and regulatory context size). Real-provider calibration is limited to 100 requests and USD 10, whichever is reached first; response contents, latency distributions and token consumption remain to be established.
- The model assumes Scale-tier quotas of 10,000 requests/min, 10 million input tokens/min and 2 million output tokens/min, and a USD 200,000 monthly spend cap. Multinational demand is 150/300/750 analyses/min at sustained/peak/burst rates, respectively. Request-rate headroom is substantial; token throughput and expenditure remain to be validated. Quotas are modelling assumptions, not verified account entitlements.
- The model assumes a 10-minute per-call timeout and 99.3% provider success per call (0.7% simulated HTTP 500, 504 and 529 failures; relative frequencies pending). HTTP 429 errors are not routinely injected, but unexpected rate limits remain part of error handling. Queueing and retries count toward completion latency. The end-to-end AI success target remains 99.9%; simulation cannot establish actual provider reliability.

**Mixed workload:** Each request category is selected randomly according to the agreed proportions, without batches or dependencies on previous responses. All operations share the dataset. Explicit target and parent IDs come from the initial dataset, although new records can naturally appear in query results. Protected requests use independently pregenerated valid JWTs with the minimum authorized role and appropriate assignment permissions; the administrator role is used only when required. Concurrent modifications to the same record are permitted. Each category is evaluated separately.

### Synthetic Dataset Design

The synthetic dataset represents seven years of retained inspection history. The user population is approximately 85% of employees, including inspectors, reviewers, viewers and one administrator. The authentication traffic mix is independent of the population mix. The physical database includes supporting tables beyond the original entity model.

| Physical sizing target | Medium | Large | Multinational |
| --- | ---: | ---: | ---: |
| Certifiers | 10 | 50 | 200 |
| Finding–attachment links | 1,039,500 | 27,720,000 | 693,000,000 |
| Historical audit events | 1,181,250 | 31,500,000 | 787,500,000 |
| RAG documents | 150 | 4,000 | 100,000 |
| RAG clauses and embeddings (each) | 15,000 | 400,000 | 10,000,000 |
| Estimated physical database | 0.679 GB | 18.099 GB | 452.479 GB |
| Estimated database excluding historical audits | 0.452 GB | 12.051 GB | 301.279 GB |

The preliminary sizing estimates use a small row-size sample and an overhead multiplier. Extrapolation from the measured medium database (0.763 GB) gives full-database projections of 20.136 GB (large) and 503.195 GB (multinational), or 305.047 GB for multinational excluding historical audits. These are projections, not measurements of larger datasets. WAL, temporary data and maintenance space are separate.

**Relationships and record contents.** Variable relationship counts follow bounded, shifted negative binomial distributions (shape 2), with calibrated means and aggregate counts. Sites per client use a predominantly single-site population with a multi-site tail. On average, each site has 14 certifications, each certification has 10 findings and 20 attachments, and each attachment links to 1.5 distinct findings within its certification (at most five, limited by available findings). Each regulation has 30 rules and one RAG document with 100 clauses on average; each clause has one embedding. Regulation–certifier relationships are realized through certifications. Data use representative constraint-valid filler, a fixed reference date, uniform certification dates across seven years and deterministic archive rules; they do not attempt to reproduce real inspection narratives.

**Record selection.** Site-history and AI requests randomly select from the top 10% of active sites ranked by total certification, finding and attachment counts. Related reads use predefined compatible filter combinations; writes select valid initial non-archived records and respect business relationships and permissions. Updates change editable values without changing keys or parents. Unusually large unpaginated queries are candidates for optional diagnostic stress tests rather than a separate mandatory workload suite.

**Attachment storage and AI simulation.** The generator creates 160 valid base files (five formats, 32 logarithmically spaced sizes per format, 0.1–100 MB), maps sampled sizes to available payloads and records actual sizes and SHA-256 hashes. In real-storage tests files persist. In simulated permanent storage, actual HTTP transfers, validation, authorization, associations, auditing and antivirus scanning remain active, but uploaded files do not accumulate permanently after processing; downloads serve expected generated payloads. Working space for temporary files and quarantine remains necessary. The AI workload uses synthetic stored vectors of the actual dimension and normalization, real local query embeddings, vector retrieval and prompt assembly. Only the external provider behaviour is simulated; a small realistic dataset supports its calibration.

### Correctness and Reproducibility

Every request undergoes lightweight response checks. Isolated operation tests investigate unexpected errors and apply the relevant detailed checks below; end-of-stage tests apply all applicable checks and global reconciliation. Independent SQL and storage verification uses the dataset manifest or initial snapshot and a load-generator ledger, not the application service queries under test. Expensive post-test checks run after accepted work drains and before restoration.

| Workload | Verification |
| --- | --- |
| List and related-data reads | Schema, uniqueness, filters, ordering, archive/authorization and relationship checks; exact expected responses in relevant individual read-only tests. Mixed tests omit exact historical comparisons because concurrent writes change data and offsets. |
| Writes | Committed records, values, counts, business relationships, applicable audit events and absence of partial or duplicate changes. Final field values account for overlapping updates and ambiguous timeouts; multi-field changes must be consistent with complete operations. |
| Uploads and downloads | Metadata, associations, scan results, expected SHA-256 hashes of downloads when attachment verification applies (including all end-of-stage downloads) and cleanup. Real storage additionally verifies persisted bytes and absence of orphan files or metadata. |
| AI and authentication | Accepted jobs and final outcomes, site associations, schemas, provider failure handling, expected login outcomes and independent JWT verification. |
| Global integrity | At stage completion, reuse workload-specific checks to reconcile database and storage state, counts, relationships, audits and unfinished work. Confirmed security or integrity violations automatically fail the test. |

Independent seeds control database and file generation, record and user selection, arrival jitter, mixed category selection, burst scheduling and provider simulation. The manifest identifies configuration, generator version, seeds, reference date, actual sizes, counts, distributions and payload hashes. Initial database and storage state are restored, residual work cleared and applicable caches reset before stabilization for each independent run. The generator uses bounded SQLAlchemy Core batch inserts against the application schema and operates only on a designated test database. It independently validates initial counts, relationships, distributions and artifact integrity; the reproducibility README documents generation, validation and confirmed cleanup.

### Benchmarking and Observability Tools

Initial measurements establish whether the application meets its requirements. Additional instrumentation, diagnostics and automation are introduced when justified by observed limitations.

| Function | Initial approach |
| --- | --- |
| Load generation | Locust with custom open-loop scheduling, configurable profiles and reproducible request selection. |
| Application performance | Target/actual submission rate, completed throughput, p50/p95 latency, errors and request/response sizes. |
| PostgreSQL | Database size and active/total connections. |
| Host and containers | CPU, memory, disk space, disk read/write throughput and network throughput. |
| Load generator | Resource consumption and potential interference with the application. |
| Logging | Existing application/component warnings and errors; timestamped benchmark events. |
| Results and visualization | CSV/JSON exports, Locust graphs and Python plots where useful. |
| Execution and evaluation | Manually initiated tests, comparison to acceptance criteria, automated independent verification, manual fault injection where practical. |

Isolated operation tests retain evidence relevant to bottlenecks, decisions and improvements; end-of-stage tests retain the measurements needed to demonstrate compliance. Comparable experimental conditions, achieved submission rates and load-generator resource consumption support measurement validity. Results are inconclusive if a generator limitation prevents prescribed demand or benchmarking interference cannot be distinguished from application behaviour.

### Experimental Scope and Methodological Limitations

Initial experiments target a single Intel Core i5-1235U laptop (10 cores, 12 logical processors, 16 GiB RAM, 512 GB NVMe SSD) using Docker and WSL2 (8 GiB configured memory, 4 GiB swap), with a co-located load generator, a maximum 150 GB experimental dataset and approximately 50 GB initial disk headroom.

- **Medium and large:** full modelled database counts, with physical attachment volume reduced to fit the budget.
- **Multinational isolated operation tests:** relevant counts and dependencies maximized within available capacity, retaining full counts where feasible.
- **Multinational integrated tests:** up to 100 GB database and 50 GB attachment data. Historical audit rows are omitted to preserve space for operational records (historical audit queries are outside the workload); new audit events are retained. The full projected non-audit database exceeds the 100 GB allocation; explicit experiment-specific counts are selected within the available capacity and growth allowance. Additional smaller datasets help reveal nonlinear trends.

| Limitation | Implication |
| --- | --- |
| Hypothetical workload and synthetic history | Demand, retention and data distributions are assumptions, not measurements of a TIC organization. |
| Reduced physical database and omitted historical audit rows | Size trends do not prove full-scale performance or reproduce historical audit-table/index effects. |
| Reduced attachment volume and simulated permanent storage | Cannot establish full storage I/O, durability or file-count scalability. Performance is not extrapolated to 2.31 PB. |
| Reused payloads and synthetic embeddings | May affect caching, deduplication and scanning; do not establish semantic retrieval quality. |
| Simulated provider | Cannot establish live-provider capacity, cost or reliability; calibration is limited. |
| Shared host and local networking | Generator and services compete for resources; geographically distributed clients are not represented. |
| Finite tests, sparse samples and isolated failures | Cannot prove indefinite capacity, rare-event reliability or resilience to all combinations of failures. |
| Simplified mixed-read and final-state update verification | Transient inconsistencies or overwritten incorrect updates may escape detection. |
| Targeted verification in isolated operation tests | Unrelated regressions may not be discovered until stage completion; discarded intermediate states cannot be verified retrospectively. |
| Mixed extended-peak coverage | Standard mixed tests do not establish simultaneous 10 min peak capacity; the profile remains an optional diagnostic. |
| Seeded workloads | Intended submissions are reproducible, not exact concurrent execution or commit order. |

The full case study contains the detailed distributions, workload rules, verification coverage and limitations. Initial dataset validation is distinct from application benchmark reconciliation.

### Case Study

- [Full technical case study (PDF)](docs/scalability/case_study.pdf)
- [Executive summary (PDF)](docs/scalability/executive_summary.pdf)



## Demo

### Installation

![Installation demo](docs/demo.gif)

### Usage

![Usage demo](docs/browser_demo.gif)

Demo screenshots live in `examples/demo/results/`:

![Load history](examples/demo/results/load_history.png)

![Load attachments](examples/demo/results/load_attachments1.png)

![Load attachments detail](examples/demo/results/load_attachments2.png)

Sample generated Markdown:

```text
examples/demo/results/site-71-analysis.md
```

## Repository Layout

```text
backend/
├── migrations/              Alembic migration history
├── src/compliance/
│   ├── api/                 FastAPI app, route modules, dependencies
│   ├── auth/                JWT, password, current-user, and role helpers
│   ├── db/                  SQLAlchemy models and DB session access
│   ├── llm/                 AI provider adapters and structured output schemas
│   ├── services/            Business logic and query composition
│   └── schemas.py           Cross-service output schemas
└── tests/                   Backend test suite

frontend/                    React + TypeScript + Vite demo UI
docs/                        Sphinx documentation
examples/demo/               Seed data, fake evidence files, screenshots
docker/                      Backend/frontend Dockerfiles and env template
docker-compose.yaml          Local Postgres + backend + frontend stack
docker-compose.prod.yaml     Staging/production Compose stack using /etc/compliance/.env
```

For a route-by-route overview of backend request flow, see
[Backend Code Flow](docs/backend-flow.md).

## Domain Model

The core records are:

- `Client`: organization that owns one or more sites.
- `Site`: physical location that receives inspections or certifications.
- `Certifier`: organization accrediting a certification.
- `Regulation`: compliance framework being checked.
- `Rule`: individual requirement within a regulation.
- `Certification`: inspection/certification event for one site.
- `Finding`: issue or observation tied to a certification and rule.
- `Attachment`: evidence file metadata and optional stored file.
- `FindingAttachment`: link between findings and supporting attachments.
- `User`: authenticated application user with a role and active status.
- `AuditEvent`: persistent audit trail record for important backend actions.
- `RagDocument`: versioned source metadata used by the retrieval pipeline.
- `RagClause`: an ordered, citation-aware clause extracted from a RAG document.
- `RagClauseEmbedding`: the current model, fingerprint, and pgvector embedding
  stored for a RAG clause.

The system is centered around site history. A site history response gathers the
site, certifications, findings, rules, regulations, certifiers, clients, and
linked attachment context needed to review previous inspections before a new
visit.

Audit events store both a nullable user foreign key and an actor email snapshot.
The foreign key supports joins to active user data, while the email snapshot
keeps the audit trail readable when accounts are disabled, changed, or absent
for unauthenticated security events.

## API Surface

The backend exposes route groups for:

- `/auth`: OAuth2 password login and bearer-token creation.
- `/users`: list users and create users.
- `/clients`: list, create, archive, and restore clients.
- `/sites`: list, create, archive, restore, load history, load attachments, and
  request AI analysis.
- `/certifiers`: list, create, archive, and restore certifiers.
- `/regulations`: list, create, archive, and restore regulations.
- `/rules`: list, create, archive, and restore rules.
- `/certifications`: list, create, archive, and restore certifications.
- `/findings`: list, create, archive, and restore findings.
- `/attachments`: list metadata, create metadata, upload files, download files,
  archive, and restore attachments.
- `/audit-events`: admin-only audit event listing with actor, action, target,
  and date-range filters.
- `/health/live`: liveness probe for the running API process.
- `/health/ready`: readiness probe for database reachability, migration state,
  model/migration drift, and attachment storage availability.

FastAPI interactive docs are available locally at:

```text
http://localhost:8000/docs
```

## Health Checks

The backend exposes two operational health endpoints:

- `/health/live`: confirms the FastAPI process can answer HTTP requests. Docker
  Compose uses this endpoint for the backend container healthcheck because it
  does not depend on PostgreSQL, migrations, attachment storage, or external
  services.
- `/health/ready`: confirms the app is ready to serve real traffic. It checks
  database reachability, Alembic migration state, SQLAlchemy model/migration
  drift, and attachment storage availability.

Use `/health/live` for process/container liveness checks. Use `/health/ready`
after migrations and startup, before tutorial data loading, after production or
staging upgrades, and when debugging whether the backend can safely handle API
requests. Do not use `/health/ready` as a replacement for running migrations;
it is a verification step after the expected migration flow.

## Authentication And Authorization

Authentication uses FastAPI's OAuth2 password flow and signed JWT bearer tokens.
The token subject is the user's email address. Current-user resolution loads the
credential-bearing database user internally, then returns a public `UserOut`
schema so route handlers do not receive `hashed_password`.

User schemas are intentionally separated:

- `UserCreate`: input for creating users; includes `full_name`, `email`,
  plaintext `password`, `role`, and `is_active`.
- `UserOut`: public user data returned to API callers and route dependencies.
- `UserInDB`: internal credential-bearing schema; includes `hashed_password` and
  should stay inside authentication code.

Roles are hierarchical:

```text
admin > inspector > reviewer > viewer
```

Authorization dependencies use a minimum role:

```python
Depends(require_role(Role.ADMIN))
```

That means a route requiring `Role.REVIEWER` allows reviewers, inspectors, and
admins, but rejects viewers.

Current protected behavior:

- Read/list endpoints require at least `Role.VIEWER`.
- Creating users, clients, sites, certifiers, regulations, rules, and
  certifications requires `Role.ADMIN`.
- Archiving and restoring clients, sites, certifiers, regulations, rules, and
  certifications requires `Role.ADMIN`.
- Creating, uploading, archiving, and restoring attachments requires at least
  `Role.INSPECTOR` and verifies that the certification belongs to the current
  inspector.
- Creating, archiving, and restoring findings requires at least
  `Role.INSPECTOR` and verifies that the certification belongs to the current
  inspector.
- Requesting site analysis requires at least `Role.REVIEWER`.
- User passwords are accepted only at creation time and stored as hashes.

Production note: the authentication layer is functional, but production
deployments still need a password reset/change workflow, password policy, login
throttling or lockout, and operational procedures for rotating secrets.

## Archive Policy

Main domain records support archive and restore through `archived_at` and
`archive_reason`.

- List endpoints exclude archived records by default.
- List endpoints expose `include_archived=true`.
- Exact detail/history endpoints may return archived records where that is
  useful for audit-trail access.
- Archive and restore operations are idempotent.
- Archive and restore do not cascade to child records.
- Child visibility is handled by read queries where implemented.
- `FindingAttachment` rows are link rows and are not archived independently.

## Attachments

Attachment records can be created before a file is uploaded. In that state,
`file_path` is `null`, and the frontend displays missing file path/upload date
values as `--`.

The upload/download flow is intentionally split:

1. Create attachment metadata.
2. Upload a file for an attachment.
3. Download the stored file by attachment ID.
4. Archive or restore the attachment metadata when needed.

Downloads use the attachment display name plus the stored file extension. When
no display name is available, the browser-facing filename falls back to
`attachment_{id}`, for example `attachment_50.txt`.

Uploads reject unsupported MIME types, detected content types, or extensions
with HTTP 415.

Upload form metadata is validated before the service layer runs. A missing or
non-positive attachment ID returns HTTP 422.

When malware scanning is enabled, uploads are streamed to ClamAV before they
are persisted. Infected uploads return HTTP 415, scanner outages return HTTP
503, and invalid scanner responses return HTTP 400.

Local demo files should be copied into:

```text
backend/storage/attachments/
```

## AI Site Analysis

The site-analysis service can run in three modes:

- `AI_MODE=mock`: deterministic offline analysis for demos and tests.
- `AI_MODE=anthropic`: live Anthropic-backed analysis with structured response
  validation.
- `AI_MODE=local`: live Ollama-backed analysis with structured response
  validation.

Live AI modes require `AI_MODEL`. Use an Anthropic model name when
`AI_MODE=anthropic`, or a locally installed Ollama model name when
`AI_MODE=local`.

The live provider adapters:

- sends a schema-constrained site-history request;
- validates the response against Pydantic `SiteAnalysis` models;
- checks evidence references against source records;
- separates provider/API failures from terminal model stop reasons;
- supports one schema-repair attempt for invalid JSON or invalid structured
  output;
- raises typed errors for refusal, max-token, context-window, tool-use, and
  pause-turn stop reasons.

AI analysis is a review aid only. Generated Markdown should be checked by a
person and traced back to source records before any operational decision.

## BOE RAG Document Ingestion

The RAG ingestion workflow fetches consolidated Spanish legislation from the
BOE API, converts the document hierarchy into retrieval-ready clauses, and
persists the document and clauses in the application database.

Run these commands from the repository root after installing the backend and
applying its database migrations.

Fetch and parse one BOE document:

```bash
python -m compliance.cli rag parse-boe --boe-id BOE-A-2018-16673
```

The parsed JSON is written to `backend/storage/rag/parsed_boes/`. The command
refuses to replace an existing file unless `--overwrite` is supplied:

```bash
python -m compliance.cli rag parse-boe --boe-id BOE-A-2018-16673 --overwrite
```

Import every parsed BOE JSON file into the configured database:

```bash
python -m compliance.cli rag import-documents
```

The import workflow requires a reachable Ollama server and a pulled embedding
model configured through `RAG_EMBEDDING_MODEL`.

The database importer:

- creates a `RagDocument` for a new BOE source;
- skips an existing document when its stored date is newer than or equal to
  the incoming date;
- updates an existing document only when the incoming version is newer;
- extracts clauses and synchronizes `RagClause` rows in the same transaction;
- preserves clause IDs when unchanged clauses move or a clause is edited at
  the same tree position;
- inserts new clauses and deletes clauses removed from the newer source;
- generates embeddings only for clauses whose embedding is missing or whose
  input hash or model is stale;
- backfills missing or stale embeddings even when document freshness skips
  the incoming source; and
- rolls back document, clause, and embedding changes if the import fails.

Freshness uses `updated_at`, then `effective_date`, then the current UTC date
when neither source date is available. The command reports document, clause,
and embedding created, updated, skipped, deleted, and unchanged totals.

Use a different parsed-document directory when needed:

```bash
python -m compliance.cli rag import-documents --input-dir /path/to/parsed_boes
```

Clause JSON can also be generated without writing to the database. This is a
debug/export workflow and is not required before `import-documents`:

```bash
python -m compliance.cli rag extract-clauses
```

By default, clause JSON is written to `backend/storage/rag/clauses/`. Custom
input and output directories are supported:

```bash
python -m compliance.cli rag extract-clauses --input-dir /path/to/parsed_boes --output-dir /path/to/clauses
```

## Docker Quickstart And Tutorial

Use this path when you want to install the project quickly, confirm the stack
works, and run the demo tutorial. Docker Compose starts PostgreSQL, the backend,
and the frontend together.

Clone the repo:

```bash
git clone https://github.com/elliottbache/compliance.git
cd compliance
```

Create a Docker environment file:

```bash
cp docker/.env.example docker/.env
```

`docker-compose.yaml` reads `docker/.env` directly for both the PostgreSQL and
backend containers. Keep `POSTGRES_HOST=postgres` in this file because the
backend reaches PostgreSQL over the Compose service network. Local Docker
development uses a Docker named PostgreSQL volume and repo-local demo
attachments. It does not start ClamAV by default; keep malware scanning
disabled unless you add a scanner service yourself.

For offline demos, keep:

```ini
AI_MODE=mock
AI_MODEL=claude-haiku-4-5-20251001
AI_LOG_PROMPTS=true
ANTHROPIC_API_KEY=
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_TIMEOUT_SECONDS=300
OLLAMA_NUM_CTX=4096
OLLAMA_TEMPERATURE=0.2
SECRET_KEY=replace_with_a_long_random_secret_for_local_auth
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30

# Local development keeps ClamAV scanning disabled by default.
MALWARE_SCANNING_ENABLED=false
MALWARE_SCANNER_HOST=clamav
MALWARE_SCANNER_PORT=3310
```

For live Anthropic analysis, set:

```ini
AI_MODE=anthropic
AI_MODEL=claude-haiku-4-5-20251001
AI_LOG_PROMPTS=true
ANTHROPIC_API_KEY=your_anthropic_api_key_here
SECRET_KEY=replace_with_a_long_random_secret_for_local_auth
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
```

For local Ollama-backed analysis, set:

```ini
AI_MODE=local
AI_MODEL=qwen3:4b
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_TIMEOUT_SECONDS=300
OLLAMA_NUM_CTX=4096
OLLAMA_TEMPERATURE=0.2
RAG_EMBEDDING_MODEL=
```

Start the stack:

```bash
docker compose up -d --build
```

Check that the API process is live and dependencies are ready:

```bash
curl -f http://localhost:8000/health/live
curl -f http://localhost:8000/health/ready
```

Docker Compose uses `/health/live` for the backend container healthcheck. Use
`/health/ready` as the workflow check before loading tutorial data or relying on
the API.

Open:

```text
Frontend: http://localhost:5173
Backend:  http://localhost:8000
Docs:     http://localhost:8000/docs
```

If your user is not in the Docker group:

```bash
sudo usermod -aG docker "$USER"
newgrp docker
```

### Tutorial Data

The demo dataset centers on:

```text
Site ID: 71
```

Copy fake attachment files into backend runtime storage:

```bash
mkdir -p backend/storage/attachments
cp examples/demo/attachments/* backend/storage/attachments/
```

With Docker Compose running, apply migrations:

```bash
docker compose run --rm backend python -m alembic -c backend/alembic.ini upgrade head
```

Then load the seed data:

```bash
docker compose exec -T postgres sh -c 'psql -U "$POSTGRES_USER" -d "$POSTGRES_DB"' < examples/demo/seed_demo_data.sql
```

Then open the frontend and run:

```text
Load History
Load Attachments
Run AI Analysis
Generate Markdown
Download Markdown
```

The seed file is for quickstart/tutorial use only. It truncates demo tables
before inserting records, so do not run it against a database containing real
data.

See [Demo Documentation](examples/demo/README.md) for more detail.

## Local Development

Use this path for day-to-day backend and frontend work without Docker. It
assumes PostgreSQL is installed and running on the host machine.

### Backend

Create a local backend environment file:

```bash
cp backend/.env.example backend/.env
```

Default local values:

```ini
APP_ENV=development
POSTGRES_USER=postgres
POSTGRES_PASSWORD=postgres
POSTGRES_DB=compliance_dev
POSTGRES_HOST=localhost
POSTGRES_PORT=5432
ATTACHMENTS_DIR=~/.local/share/compliance/attachments
CORS_ORIGINS=http://localhost:5173
AI_MODE=mock
AI_LOG_PROMPTS=true
ANTHROPIC_API_KEY=
SECRET_KEY=replace_with_a_long_random_secret_for_local_auth
ALGORITHM=HS256
ACCESS_TOKEN_EXPIRE_MINUTES=30
```

Install the project and development dependencies:

```bash
sudo apt-get install libmagic1
python -m pip install -U pip
pip install -e .[dev]
```

Start local PostgreSQL and create the development database. On Ubuntu/WSL with
the distro PostgreSQL package, one common setup is:

```bash
sudo service postgresql start
sudo -u postgres psql -c "ALTER USER postgres WITH PASSWORD 'postgres';"
sudo mkdir -p /var/backups/compliance/development/db
sudo chown -R "$USER":"$USER" /var/backups/compliance/development
sudo -u postgres createdb -O postgres compliance_dev
```

If you already have an older `compliance_db` development database, rename it or
copy it to `compliance_dev` before continuing. The backend runs from the host
during local development, so `backend/.env` should keep
`POSTGRES_HOST=localhost`.

To rename the old host development database in place:

```bash
sudo service postgresql start
sudo -u postgres psql -d postgres -c "SELECT pg_terminate_backend(pid) FROM pg_stat_activity WHERE datname = 'compliance_db' AND pid <> pg_backend_pid();"
sudo -u postgres psql -d postgres -c "ALTER DATABASE compliance_db RENAME TO compliance_dev;"
```

To keep the old database and copy it instead:

```bash
mkdir -p /tmp/compliance-db-move
sudo -u postgres pg_dump -d compliance_db -Fc > /tmp/compliance-db-move/compliance_db.dump
sudo -u postgres dropdb --if-exists compliance_dev
sudo -u postgres createdb -O postgres compliance_dev
sudo -u postgres pg_restore -d compliance_dev --clean --if-exists /tmp/compliance-db-move/compliance_db.dump
```

To create a staging database from development on the same host:

```bash
mkdir -p /tmp/compliance-db-move
sudo -u postgres pg_dump -d compliance_dev -Fc > /tmp/compliance-db-move/compliance_dev.dump
sudo -u postgres dropdb --if-exists compliance_staging
sudo -u postgres createdb -O postgres compliance_staging
sudo -u postgres pg_restore -d compliance_staging --clean --if-exists /tmp/compliance-db-move/compliance_dev.dump
```

After confirming the copied databases work, remove the temporary dumps:

```bash
rm -rf /tmp/compliance-db-move
```

Run migrations from the repository root:

```bash
alembic -c backend/alembic.ini upgrade head
```

The RAG embedding migration requires the PostgreSQL `vector` extension. Docker
Compose uses the pgvector PostgreSQL image and needs no extra database package.
For host-based PostgreSQL, install pgvector for PostgreSQL 16 before applying
the migration; see the [official pgvector installation guide](https://github.com/pgvector/pgvector#installation).

Check the applied migration revision when needed:

```bash
alembic -c backend/alembic.ini current
alembic -c backend/alembic.ini heads
```

When changing the database schema during development:

1. Update the SQLAlchemy models.
2. Generate an Alembic migration:

   ```bash
   alembic -c backend/alembic.ini revision --autogenerate -m "describe schema change"
   ```

3. Review the generated migration before running it. Confirm that it contains
   only intentional table, column, index, constraint, and data changes.
4. Apply the migration locally:

   ```bash
   alembic -c backend/alembic.ini upgrade head
   ```

5. Run the relevant backend tests:

   ```bash
   pytest --no-cov
   ```

Start the backend:

```bash
fastapi dev backend/src/compliance/api/main.py
```

During development startup, the backend verifies database connectivity, applies
existing migrations to `head`, and fails if Alembic detects model drift that
requires a new reviewed migration.

### Frontend

```bash
cd frontend
npm install
cp .env.example .env
npm run dev
```

`frontend/.env` should normally contain:

```ini
VITE_API_BASE_URL=http://localhost:8000
```

Open:

```text
http://localhost:5173
```

## Staging And Production Docker Deployment

Use this path for staging or production Docker deployments, not for routine
local development. Staging and production deployments should use strong secrets,
persistent storage, backups, and an explicit migration step.

For copy/paste operational procedures, see
[Production Runbook](docs/production-runbook.md).

Recommended staging/production filesystem layout:

```text
/opt/compliance/
├── docker-compose.yml         Production Compose file copied from docker-compose.prod.yaml
├── app/                       Repo checkout or release bundle
└── scripts/                   Deployment, backup, and maintenance scripts

/etc/compliance/
└── .env                       Real deployment env vars, not committed to git

/var/lib/compliance/
├── attachments/               Host attachment storage mounted into the backend
├── caddy/                     Caddy certificates, state, and config cache
├── ollama/                    Optional local AI model storage
└── postgres/                  Host PostgreSQL data storage mounted into postgres

/var/backups/compliance/
├── db/
└── attachments/

/var/log/compliance/
└── backend/
```

The checked-in `docker-compose.prod.yaml` is ready to run from the repository
root. If you copy it to `/opt/compliance/docker-compose.yml` while keeping the
repo under `/opt/compliance/app`, update the service build contexts in that copy
from `.` to `./app`, or keep the Compose file inside `/opt/compliance/app` and
run it from there.

Create the host directories:

```bash
sudo mkdir -p /opt/compliance
sudo mkdir -p /etc/compliance
sudo mkdir -p /var/lib/compliance/attachments
sudo mkdir -p /var/lib/compliance/caddy/data
sudo mkdir -p /var/lib/compliance/caddy/config
sudo mkdir -p /var/lib/compliance/ollama
sudo mkdir -p /var/lib/compliance/postgres
sudo mkdir -p /var/backups/compliance/db
sudo mkdir -p /var/backups/compliance/attachments
sudo mkdir -p /var/log/compliance/backend
```

Give the deployment user ownership of those paths:

```bash
sudo chown -R "$USER":"$USER" /opt/compliance
sudo chown -R "$USER":"$USER" /etc/compliance
sudo chown -R "$USER":"$USER" /var/lib/compliance
sudo chown -R "$USER":"$USER" /var/backups/compliance
sudo chown -R "$USER":"$USER" /var/log/compliance
```

`/etc/compliance/.env` contains secrets. Keep it out of the repository and lock
it down after creating or editing it:

```bash
chmod 600 /etc/compliance/.env
```

Create the deployment environment file on the target host:

```bash
sudo cp docker/.env.production.example /etc/compliance/.env
chmod 600 /etc/compliance/.env
```

Before deploying, replace all placeholder and deployment-specific values in
`/etc/compliance/.env`, especially:

```ini
APP_ENV=production
COMPLIANCE_HOSTNAME=your-production-hostname.example
POSTGRES_PASSWORD=replace_with_a_strong_database_password
POSTGRES_HOST=postgres
ATTACHMENTS_DIR=/app/data/attachments
CORS_ORIGINS=https://your-production-hostname.example
SECRET_KEY=replace_with_a_long_random_secret
AI_MODE=anthropic
AI_MODEL=claude-haiku-4-5-20251001
AI_LOG_PROMPTS=false
LOG_TO_FILE=false
ANTHROPIC_API_KEY=replace_with_provider_key
OLLAMA_BASE_URL=http://ollama:11434
MALWARE_SCANNING_ENABLED=true
MALWARE_SCANNER_HOST=clamav
MALWARE_SCANNER_PORT=3310
```

For production deployments that use local Ollama-backed AI instead of
Anthropic, set:

```ini
AI_MODE=local
AI_MODEL=qwen3:4b
AI_LOG_PROMPTS=false
LOG_TO_FILE=false
ANTHROPIC_API_KEY=
OLLAMA_BASE_URL=http://ollama:11434
```

For staging and production, use `docker-compose.prod.yaml` on separate servers.
Each server keeps its own `/etc/compliance/.env`, persistent data, backups, and
logs. Because staging and production do not share a host, the Compose file can
use the same host paths in both environments without collisions:

```text
/etc/compliance/.env
/var/lib/compliance/postgres
/var/lib/compliance/attachments
/var/backups/compliance/db
/var/backups/compliance/attachments
/var/log/compliance/backend
```

On the staging server, set `APP_ENV=staging`, staging-specific secrets, and the
staging frontend origin in `/etc/compliance/.env`:

```ini
APP_ENV=staging
COMPLIANCE_HOSTNAME=your-staging-hostname.example
POSTGRES_HOST=postgres
ATTACHMENTS_DIR=/app/data/attachments
CORS_ORIGINS=https://your-staging-hostname.example
AI_MODE=anthropic
AI_MODEL=claude-haiku-4-5-20251001
AI_LOG_PROMPTS=false
LOG_TO_FILE=false
ANTHROPIC_API_KEY=replace_with_staging_provider_key
MALWARE_SCANNING_ENABLED=true
MALWARE_SCANNER_HOST=clamav
MALWARE_SCANNER_PORT=3310
```

The staging/production Compose file runs a private `clamav` service for
attachment malware scanning:

```yaml
clamav:
  image: clamav/clamav:1.4-debian
  expose:
    - "3310"
```

Production containers use Docker's `local` log driver with rotation configured
in `docker-compose.prod.yaml`. The backend sets `LOG_TO_FILE=false` in
production Compose so operational logs go to stdout/stderr and are available
through `docker compose logs` instead of being duplicated inside the container
filesystem.

The service uses `expose`, not `ports`, so ClamAV port `3310` is reachable on
the private Compose network but is not published on the host. Keep
`MALWARE_SCANNER_HOST=clamav` in the environment file for staging and
production Compose deployments.

If you run ClamAV on the host instead of using the Compose service, install the
required system packages and set `MALWARE_SCANNER_HOST` to a hostname or address
reachable from the backend container:

```bash
sudo apt-get install libmagic1
sudo apt update && sudo apt install clamav-daemon -y
```

Do not publish ClamAV port `3310` to the public internet.

`docker-compose.prod.yaml` reads `/etc/compliance/.env` through each service's
`env_file` setting. Do not rely on `docker compose --env-file` for deployment
secrets because each service declares its own `env_file`. On the staging server,
`/etc/compliance/.env` should contain `APP_ENV=staging`; on the production
server, it should contain `APP_ENV=production`.

The frontend container in `docker-compose.prod.yaml` is the public Caddy reverse
proxy. It serves the built Vite frontend over HTTPS for `COMPLIANCE_HOSTNAME`
and forwards `/api/*` requests to FastAPI on the private Docker network. Caddy
strips the `/api` prefix before proxying, so the backend keeps its existing
route paths such as `/clients`, `/auth/token`, and `/health/live`.

Production Compose publishes only Caddy's ports `80` and `443`. PostgreSQL and
FastAPI use Docker `expose`, so they are reachable by other Compose services
but are not published on the host. Use `docker compose exec` for database or
backend maintenance instead of connecting to host ports.

Caddy uses `tls internal`, which creates a local Caddy certificate authority.
Client machines may need to trust the root certificate stored under the Caddy
data volume, for example
`/var/lib/compliance/caddy/data/caddy/pki/authorities/local/root.crt`, to avoid
browser certificate warnings on the internal hostname.

To make the service reachable by client machines on the LAN, configure the
deployment server and local network to agree on the same hostname. For example,
to keep the internal name `compliance.internal`, set:

```ini
COMPLIANCE_HOSTNAME=compliance.internal
CORS_ORIGINS=https://compliance.internal
```

Then add an internal DNS record that points the hostname to the deployment
server's actual LAN IP. Find the server's LAN IP on the deployment server with:

```bash
hostname -I
```

For example, if the deployment server's LAN IP is `192.168.1.50`, create this
DNS record:

```text
compliance.internal A 192.168.1.50
```

Use the real server IP from the client network, not the example value above. If
the server's LAN IP is `10.0.10.15`, the record should be:

```text
compliance.internal A 10.0.10.15
```

The exact place to add this record depends on the client network. Common
options are the router's local DNS settings, Pi-hole, AdGuard Home, Windows
Server DNS, or `dnsmasq`. Client machines should be able to resolve the name
without editing each browser or workstation hosts file:

```bash
nslookup compliance.internal
```

Also allow inbound `80/tcp` and `443/tcp` to the deployment server in the
server firewall or network firewall. Docker publishes only those Caddy ports;
backend and PostgreSQL ports remain private to the Compose network.

The staging/production Compose file mounts host attachment storage at
`/app/data/attachments` inside the backend container:

```yaml
/var/lib/compliance/attachments:/app/data/attachments
```

Keep `ATTACHMENTS_DIR=/app/data/attachments` in deployment environment files;
the host path belongs in the Compose file, not in the application env file.
When using `docker-compose.prod.yaml`, do not put host-mode values such as
`POSTGRES_HOST=localhost` or `ATTACHMENTS_DIR=/var/lib/compliance/attachments`
in `/etc/compliance/.env`; those values are only appropriate for a backend
process running directly on the host.

The same Compose file mounts PostgreSQL data from the host:

```yaml
/var/lib/compliance/postgres:/var/lib/compliance/postgres/data
```

Production Compose can also run Ollama for local AI analysis. Ollama is behind
the optional `local-ai` profile, so normal Anthropic deployments do not start
or download local model infrastructure. When `AI_MODE=local`, keep
`OLLAMA_BASE_URL=http://ollama:11434`; the backend reaches Ollama through the
private Compose network. Do not publish Ollama port `11434` to the public
internet.

Ollama model data is stored on the deployment host:

```yaml
/var/lib/compliance/ollama:/root/.ollama
```

Pull the configured model before starting or restarting a local-AI deployment:

```bash
docker compose -f docker-compose.prod.yaml --profile local-ai up -d ollama
docker compose -f docker-compose.prod.yaml --profile local-ai run --rm ollama-init
docker compose -f docker-compose.prod.yaml --profile local-ai up -d --build
```

For Anthropic deployments, omit the profile:

```bash
docker compose -f docker-compose.prod.yaml up -d --build
```

For live Anthropic analysis, set `AI_MODE=anthropic`, provide `AI_MODEL`, and
provide `ANTHROPIC_API_KEY`. For local Ollama analysis, set `AI_MODE=local`
and provide `AI_MODEL`. Only enable live AI mode when the deployment owner has
approved the data flow for the selected provider. Be sure to contact Anthropic
to enable a Zero Data Retention agreement if you handle sensitive client data
with Anthropic. If handling health data, make sure to sign a Business Associate
Agreement.

When `APP_ENV` is `staging` or `production`, the backend rejects unsafe
development defaults at startup. The PostgreSQL password must not be
`postgres`, `AI_MODE` must not be `mock`, `AI_MODEL` must be set, `AI_LOG_PROMPTS` must be `false`,
`ATTACHMENTS_DIR` must not resolve to the current working directory or the
default local user storage path, and `CORS_ORIGINS` must not be localhost or `*`.

### First-Time Install Procedure

First-time installation is an operator workflow: create the server directories,
place the app under `/opt/compliance/app`, configure `/etc/compliance/.env`, run
migrations, create the first admin, start the stack, and verify health through
Caddy. Use the [Production Runbook](docs/production-runbook.md) for the exact
commands.

### Upgrade Procedure

Upgrades should follow a backup-first sequence: back up the database and
attachments, update the source or release bundle, run Alembic migrations,
rebuild/restart the containers, and require `/api/health/ready` to pass through
Caddy. Do not run first-admin bootstrap during routine upgrades. Use the
[Production Runbook](docs/production-runbook.md) for the exact commands.

For image-only maintenance, such as refreshing base images or third-party
service images, use the runbook's rebuild/update procedure. The baseline flow is
to back up first, run `docker compose -f docker-compose.prod.yaml pull`, rebuild
application images with `docker compose -f docker-compose.prod.yaml build --pull`,
restart with `docker compose -f docker-compose.prod.yaml up -d`, and require
`/api/health/ready` plus recent container logs to look healthy before closing the
maintenance window.

### Vulnerability Scanning

The `Security Scan` GitHub Actions workflow provides the baseline dependency and
container vulnerability checks. It runs on relevant dependency, Docker, and
workflow changes, runs weekly, and can be started manually from GitHub Actions.

The workflow checks:

- Python dependencies with `pip-audit`.
- Frontend dependencies with `npm audit --audit-level=high`.
- Repository filesystem dependencies and OS packages with Trivy.
- Built backend and frontend Docker images with Trivy.

High or critical findings fail the workflow. Review and resolve failed scans
before promoting a production release or running the image update procedure.

Startup checks verify that the database is at Alembic head and that SQLAlchemy models match the migration history. Staging and production startup fails if those
checks fail; run the explicit migration command after taking backups.
Development startup may apply existing migrations automatically, but model
changes still require a generated and reviewed migration.

The first-admin bootstrap command prompts for the password twice without
echoing it to the terminal. If an active admin user already exists, it exits
successfully without creating another admin.

Do not load tutorial seed data into a production database.

### Backup And Restore Scripts

Production backups should be automatic, copied off the application server, and
periodically restore-tested. Manual external-drive copies can be useful as an
extra layer, but they should not be the only backup process.

Use this baseline protocol:

1. Run database and attachment backups daily.
2. Copy the resulting files to off-server storage.
3. Keep a retention window, such as 7-14 daily backups, 4-8 weekly backups, and
   6-12 monthly backups.
4. Encrypt backups before storing them with a third party.
5. Restore-test backups into staging or a temporary environment at least
   monthly.
6. Monitor backup failures instead of relying on manual log checks.

The backup scripts live in `scripts/`. If you deploy from the repository under
`/opt/compliance/app`, no extra installation step is needed beyond making sure
the scripts are executable:

```bash
cd /opt/compliance/app
chmod +x scripts/backup-db.sh scripts/backup-attachments.sh
chmod +x scripts/restore-db.sh scripts/restore-attachments.sh
chmod +x scripts/prune-backups.sh scripts/restore-test.sh
```

For Docker staging/production deployments, the server needs Docker Compose,
`tar`, and access to `/etc/compliance/.env`, `/var/lib/compliance`, and
`/var/backups/compliance`. For host-mode database backups, install PostgreSQL
client tools on the host:

```bash
sudo apt update
sudo apt install postgresql-client tar
```

Create the backup directories if they do not already exist:

```bash
sudo mkdir -p /var/backups/compliance/db
sudo mkdir -p /var/backups/compliance/attachments
```

Deployment backup scripts default to the staging/production Docker layout:

```bash
scripts/backup-db.sh
scripts/backup-attachments.sh
```

These read `/etc/compliance/.env`, use `docker-compose.prod.yaml`, write database
backups under `/var/backups/compliance/db`, and write attachment backups under
`/var/backups/compliance/attachments`.

Check the planned actions before running a real backup:

```bash
scripts/backup-db.sh --dry-run
scripts/backup-attachments.sh --dry-run
```

Then run the backups and confirm files were created:

```bash
scripts/backup-db.sh
scripts/backup-attachments.sh
ls -lh /var/backups/compliance/db
ls -lh /var/backups/compliance/attachments
```

Prune old local backup files after confirming the retention window:

```bash
scripts/prune-backups.sh --keep-days 30 --dry-run
scripts/prune-backups.sh --keep-days 30
```

Restore commands are destructive and require `--confirm-restore`:

```bash
scripts/restore-db.sh --file /var/backups/compliance/db/compliance-db-compliance_prod-20260101T120000Z.dump --confirm-restore
scripts/restore-attachments.sh --file /var/backups/compliance/attachments/compliance-attachments-20260101T120000Z.tar.gz --confirm-restore
```

Attachment restore moves the current attachment directory aside to a
timestamped `.pre-restore.*` directory before extracting the archive.

Before a real restore, use `--dry-run` with the exact backup files you intend to
restore:

```bash
scripts/restore-db.sh --file /var/backups/compliance/db/compliance-db-compliance_prod-20260101T120000Z.dump --confirm-restore --dry-run
scripts/restore-attachments.sh --file /var/backups/compliance/attachments/compliance-attachments-20260101T120000Z.tar.gz --confirm-restore --dry-run
```

To verify that backups actually work, restore a recent backup into staging or a
temporary environment and check:

```bash
curl -f https://your-staging-hostname.example/api/health/live
curl -f https://your-staging-hostname.example/api/health/ready
```

Also confirm that representative database records and uploaded attachments are
available through the application. A backup that has not been restore-tested is
only an assumption.

The repository includes production systemd timer examples under `ops/systemd/`.
They run daily local backups, prune local backups older than 30 days by
default, and run a weekly restore smoke test:

```bash
cd /opt/compliance/app
sudo cp ops/systemd/compliance-backup.service /etc/systemd/system/
sudo cp ops/systemd/compliance-backup.timer /etc/systemd/system/
sudo cp ops/systemd/compliance-restore-test.service /etc/systemd/system/
sudo cp ops/systemd/compliance-restore-test.timer /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable --now compliance-backup.timer
sudo systemctl enable --now compliance-restore-test.timer
systemctl list-timers 'compliance-*'
```

The smoke test validates that the newest PostgreSQL dump and attachment archive
are readable without overwriting production data:

```bash
scripts/restore-test.sh
scripts/restore-test.sh --dry-run
```

This smoke test is not a substitute for a full restore into staging or a
temporary environment. Run a full restore test at least monthly, and after
changing backup, restore, schema, or storage behavior.

If systemd timers are not available, a cron entry for the deployment user can
run the same scripts and append logs:

```cron
15 2 * * * cd /opt/compliance/app && scripts/backup-db.sh >> /var/log/compliance/backup.log 2>&1
30 2 * * * cd /opt/compliance/app && scripts/backup-attachments.sh >> /var/log/compliance/backup.log 2>&1
45 2 * * * cd /opt/compliance/app && scripts/prune-backups.sh >> /var/log/compliance/backup.log 2>&1
30 3 * * 1 cd /opt/compliance/app && scripts/restore-test.sh >> /var/log/compliance/restore-test.log 2>&1
```

Local backups protect against application mistakes, but not server loss or disk
failure. Copy `/var/backups/compliance` to off-server storage after each backup.
For example, if `rclone` is configured with a remote named `backups`:

```bash
rclone sync /var/backups/compliance backups:compliance-backups/production
```

Use an encrypted backup tool such as `restic` or `borg` when storing sensitive
data with a third party, and configure failure notifications with email,
systemd timer status, or an external heartbeat service.

For host-based development databases, use host mode with the backend env file:

```bash
scripts/backup-db.sh --mode host --env-file backend/.env --output-dir /tmp
scripts/backup-attachments.sh --mode host --env-file backend/.env --output-dir /tmp
scripts/restore-db.sh --mode host --env-file backend/.env --file /tmp/compliance-db-compliance_dev-20260101T120000Z.dump --confirm-restore
scripts/restore-attachments.sh --mode host --env-file backend/.env --file /tmp/compliance-attachments-20260101T120000Z.tar.gz --confirm-restore
```

Use `--dry-run` on any backup or restore script to print the planned actions
without changing files or databases.

## Configuration

### Runtime Environment

```ini
APP_ENV=development
```

`APP_ENV` must be one of `development`, `staging`, or `production`.
Development allows local defaults for quick setup. Staging and production
enable startup validation that rejects unsafe defaults for database password,
AI mode, attachment storage, and the CORS origins.

Environment files are the source of truth for runtime settings:

- `backend/.env`: host-based local backend development. Use
  `POSTGRES_HOST=localhost`, `POSTGRES_DB=compliance_dev`, and
  `ATTACHMENTS_DIR=~/.local/share/compliance/attachments`.
- `docker/.env`: local Docker Compose development with `docker-compose.yaml`.
  Use `POSTGRES_HOST=postgres` and `ATTACHMENTS_DIR=/app/data/attachments`.
- `/etc/compliance/.env`: staging and production deployments with
  `docker-compose.prod.yaml`. Use `APP_ENV=staging` on the staging server or
  `APP_ENV=production` on the production server. Use `POSTGRES_HOST=postgres`
  and `ATTACHMENTS_DIR=/app/data/attachments`. Set `COMPLIANCE_HOSTNAME` to
  the internal DNS name or server name that users will open in their browsers.

The Compose files intentionally keep secrets and deployment values out of
`environment` blocks. `docker-compose.yaml` points services at `docker/.env`;
`docker-compose.prod.yaml` points services at `/etc/compliance/.env`.

### Database

The backend uses `DATABASE_URL` when it is set:

```ini
DATABASE_URL=postgresql+psycopg2://user:password@host:5432/database
```

If `DATABASE_URL` is not set, it builds the SQLAlchemy URL from:

```ini
POSTGRES_USER
POSTGRES_PASSWORD
POSTGRES_DB
POSTGRES_HOST
POSTGRES_PORT
```

Environment variables supplied by Docker or the shell take precedence over
values loaded from the backend `.env` fallback. For Docker deployments, keep the
PostgreSQL settings in the Compose env file used by both the `postgres` and
`backend` services.

### Attachment Storage

```ini
ATTACHMENTS_DIR=/path/to/attachments
```

Uploaded attachment files are stored under `ATTACHMENTS_DIR`. For host-based
local development, use `~/.local/share/compliance/attachments`. For local Docker,
staging, and production, set `ATTACHMENTS_DIR=/app/data/attachments` because
that is the path inside the backend container. The host-side persistent directory
or volume is configured in the relevant Compose file and should be included in
backup and restore procedures.

### ClamAV Malware Scanning

```ini
# Local development keeps scanning disabled unless clamd is installed and reachable.
MALWARE_SCANNING_ENABLED=false

# Staging/production Compose uses the private clamav service name.
# Host-based local development usually uses localhost.
MALWARE_SCANNER_HOST=clamav
MALWARE_SCANNER_PORT=3310
```

Host-based development with malware scanning enabled requires ClamAV and
libmagic system packages:

```bash
sudo apt-get install libmagic1
sudo apt update && sudo apt install clamav-daemon -y
```

For staging and production Docker deployments, keep
`MALWARE_SCANNER_HOST=clamav` because the backend contacts ClamAV over the
private Compose network. For host-based development, use
`MALWARE_SCANNER_HOST=localhost` after starting `clamd`.

### CORS

```ini
CORS_ORIGINS=http://localhost:5173
```

`CORS_ORIGINS` defines the frontend origins allowed to call the backend. Use a
comma-separated list if more than one origin is needed. Local development
normally uses the Vite origin shown above. Staging and production must use
`https://` plus `COMPLIANCE_HOSTNAME`, not localhost or `*`.

### Auth

JWT settings are read from environment variables:

```ini
SECRET_KEY
ALGORITHM
ACCESS_TOKEN_EXPIRE_MINUTES
```

`ALGORITHM` defaults to `HS256`; `ACCESS_TOKEN_EXPIRE_MINUTES` defaults to `30`.
`SECRET_KEY` is required for token creation and decoding.

### Logging

```ini
LOG_TO_FILE=true
```

`LOG_TO_FILE=true` keeps a rotating app log file in the OS state directory for
local runs. Production Docker Compose overrides this to `false` so backend logs
go only to stdout/stderr and are rotated by Docker's configured log driver.

### AI

```ini
AI_MODE=mock
AI_MODEL=claude-haiku-4-5-20251001
AI_LOG_PROMPTS=true
ANTHROPIC_API_KEY=
OLLAMA_BASE_URL=http://localhost:11434
OLLAMA_TIMEOUT_SECONDS=300
OLLAMA_NUM_CTX=4096
OLLAMA_TEMPERATURE=0.2
```

Use `AI_MODE=anthropic` with an Anthropic model in `AI_MODEL` and a valid
`ANTHROPIC_API_KEY` for live Anthropic calls. Use `AI_MODE=local` with a local
Ollama model in `AI_MODEL` for local provider calls. Mock mode is the safer
default for local demos and automated tests.
`AI_LOG_PROMPTS=true` is acceptable in development for prompt debugging, but
staging and production must keep `AI_LOG_PROMPTS=false`.

For host-based development, `OLLAMA_BASE_URL=http://localhost:11434` points to
an Ollama process running on the host. For Docker staging/production with the
`local-ai` profile, use `OLLAMA_BASE_URL=http://ollama:11434`.

## Testing And Quality

Backend tests:

```bash
pytest --no-cov
```

Targeted backend examples:

```bash
pytest --no-cov backend/tests/auth
pytest --no-cov backend/tests/services
pytest --no-cov backend/tests/db
pytest --no-cov backend/tests/llm
```

### RAG Evaluations

RAG retrieval mechanics are tested independently from LLM response quality.
Normal pytest runs cover query construction and aggregation with deterministic
inputs. To exercise the production cosine-distance query against a disposable
PostgreSQL/pgvector database, run the explicitly marked integration test:

```bash
pytest --no-cov -m pgvector_integration backend/tests/services/test_rag_embedding_services.py
```

The integration fixture starts pgvector on localhost port `55432`, inserts fixed
vectors, runs the retrieval assertions, and removes the database and data on
exit. It is excluded from normal pytest and CI runs and requires Docker.

The existing LLM response evaluations remain self-contained. Each case supplies
known-good clauses from the shared synthetic corpus, so running
`backend/tests/llm/run_site_analysis_evals.py` evaluates prompt and model output
without invoking embeddings, retrieval, or a database.
The `rag_context_utilization` case requires the response to use a distinctive
fact found only in its supplied clause, verifying that the model takes the RAG
context into account.

Python linting:

```bash
ruff check backend/src backend/tests
```

Frontend checks:

```bash
cd frontend
npm run build
npm run test
npm run test:e2e
```

Project-level pytest configuration includes coverage settings for CI. During
local focused development, `--no-cov` is useful to avoid unrelated coverage
failures while iterating on a small area.

Remove generated caches and local build artifacts with:

```bash
make clean
```

This cleans Python caches, coverage output, Sphinx build output, frontend build
and Playwright artifacts, and Windows `Zone.Identifier` metadata.

## Documentation

Sphinx documentation can be built with:

```bash
sphinx-build -b html docs docs/_build/html
```

`docs/intro.md` includes this README between the `docs:start` and `docs:end`
markers, so README changes also feed the generated documentation.

GitHub Pages deployment is configured in `.github/workflows/pages.yaml`.

## Anthropic Error Policy

Live Anthropic analysis uses `AnthropicAIProvider` to send a structured-output
request to Anthropic and validate the response against a Pydantic schema. The
module still exposes `compliance.llm.anthropic_api.call_model` as a compatibility
wrapper for existing callers. The adapter separates transport/API retry behavior
from model stop-reason handling so operational failures, schema failures, and
provider stop states remain distinguishable.

### Some Anthropic errors
```text
Exception (Python Base)
├── anthropic.APIConnectionError           # Network-layer errors (no HTTP response received)
│   └── anthropic.APITimeoutError          # Subclass for request or connection timeouts
│
└── anthropic.APIError                     # API-layer base exception
    └── anthropic.APIStatusError           # Server returned a non-2xx status code
        ├── anthropic.BadRequestError       # HTTP 400
        ├── anthropic.AuthenticationError   # HTTP 401
        ├── anthropic.PermissionDeniedError # HTTP 403
        ├── anthropic.NotFoundError         # HTTP 404
        ├── anthropic.ConflictError         # HTTP 409
        ├── anthropic.RateLimitError        # HTTP 429
        ├── anthropic.InternalServerError   # HTTP 500-504 - Backend Cluster Crash
        ├── anthropic.OverloadedError       # HTTP 529 - Heavy Traffic Spike
        └── Generic APIStatusError Fallbacks
            ├── HTTP 402                    # Payment Required / Billing Error
            ├── HTTP 408                    # Request Timeout (Gateway Proxy)
            ├── HTTP 413                    # Payload Too Large (> 32 MB)
            └── HTTP 422                    # Unprocessable Entity Data
```

### Retry Policy

The retry decorator only retries Anthropic API/transport exceptions:

- `APIConnectionError`
- `APITimeoutError`
- `APIStatusError`

Retry limits are selected by status code:

- `408`, `429`, and `>=500`: retry up to 6 attempts.
- `400`, `401`, `402`, `403`, `404`, `413`, and `422`: stop after 1 attempt.
- Other API statuses, such as `409`: stop after 2 attempts.
- Connection and timeout errors: retry up to 6 attempts.

Model stop reasons are not treated as transport errors. They are converted into
typed application errors so callers and logs can distinguish why generation
stopped.

### Stop-Reason Errors

The adapter raises `LLMStopReasonError` subclasses for terminal stop reasons:

- `LLMMaxTokensError`: Anthropic returned `max_tokens`.
- `LLMToolUseError`: Anthropic requested tool use, which is not implemented by
  this adapter.
- `LLMPauseTurnError`: Anthropic returned `pause_turn`; continuation is not
  currently implemented.
- `LLMRefusalError`: Anthropic refused the request for safety reasons.
- `LLMContextWindowExceededError`: the model context window was exceeded.
- `LLMTokenBudgetExceededError`: local continuation handling exceeded the
  adapter token budget.

These errors are intentionally separate from Anthropic `APIStatusError`
failures. A refusal, a context-window problem, and a transient provider fault
need different operator responses.

### Typical Flow Patterns

Successful first response:

1. Build the system prompt, user message, and JSON schema.
2. Send the request to Anthropic.
3. Receive `stop_reason="end_turn"` with text content.
4. Parse the JSON and validate it against the requested Pydantic model.
5. Return the validated model.

Empty `end_turn` continuation:

1. Anthropic returns `stop_reason="end_turn"` with no content.
2. The adapter appends a user message asking the model to continue.
3. The next response is parsed and validated normally.
4. If the local token budget is exhausted, `LLMTokenBudgetExceededError` is
   raised.

Schema repair flow:

1. Anthropic returns text that is invalid JSON or fails Pydantic validation.
2. The adapter logs the failed response.
3. The adapter appends corrective context asking for valid structured output.
4. One repair attempt is allowed.
5. If validation fails again, the original JSON/Pydantic error is raised.

Transient API failure:

1. Anthropic raises a connection, timeout, rate-limit, or server-side status
   error.
2. Tenacity retries according to the status-code policy.
3. If all attempts fail, the original Anthropic exception is raised.

Terminal model stop:

1. Anthropic returns a stop reason such as `refusal`, `max_tokens`, `tool_use`,
   `pause_turn`, or `model_context_window_exceeded`.
2. The adapter raises the matching `LLMStopReasonError` subclass.
3. The caller can decide whether the issue needs prompt changes, smaller input,
   tool support, user review, or a durable failure record.

## Known Post-1.0 Deferred Work

v1.0.0 includes the production deployment baseline: Docker Compose, Caddy,
persistent data paths, ClamAV malware scanning, structured and redacted
logging, Docker log rotation, backup/restore scripts, scheduled backup and
restore-smoke timers, security scan guidance, the audit trail, and an operator
runbook.

The items below are intentionally deferred from the first production release.
They should be planned before broader, higher-volume, or more regulated
deployments.

### User Lifecycle

- Add a self-service password change endpoint and frontend flow.
- Add an admin password reset endpoint and frontend flow. The runbook's manual
  database-backed procedure is the current fallback.
- Add an admin disable-user endpoint and frontend flow. The runbook's manual
  procedure is the current fallback.
- Add password policy enforcement plus login throttling or lockout.

### Audit And Governance

- Add a frontend audit viewer for the admin-only `/audit-events` endpoint.
- Add audit retention, export, and deletion policies.
- Define data classification for personal, client, regulatory, and confidential
  data.
- Document client approval for Anthropic-backed AI analysis, because outbound
  Claude API calls leave the client's server. Local AI remains available through
  the optional Ollama production profile.
- Expand redaction and minimization policies for AI requests and generated
  outputs.

### Operations

- Add deployment automation around the explicit backup-first migration step.
- Add release artifact checksums and a documented release verification step.
- Add orphaned attachment cleanup tooling.
- Split runtime and migration database privileges where the deployment requires
  stricter least-privilege controls.
- Add richer monitoring, metrics, alerting, tracing, and external error
  reporting.

### Feature Ideas

- Add regulation comparison and versioning workflows.
- Convert generated Markdown reports to PDF.
- Improve frontend workflows for selecting and uploading attachments.
- Add richer user administration screens.
- Add a clearer AI review queue with evidence-level accept/reject decisions.
- Add upload replacement/delete button.

## Version History

### v1.1.0 - Regulatory RAG integration

- Integrated Retrieval-Augmented Generation (RAG) into AI-assisted site analysis.
- Added automated BOE regulatory document ingestion, hierarchical parsing,
  and citation-aware clause extraction.
- Added PostgreSQL/pgvector persistence for regulatory documents, clauses,
  and vector embeddings.
- Implemented freshness-based document synchronization and incremental
  embedding generation using content hashes.
- Added configurable local embedding generation through Ollama.
- Implemented semantic retrieval using cosine distance and aggregation
  of relevant regulatory clauses for AI analysis.
- Added RAG database migrations and updated Docker Compose for pgvector support.
- Expanded pytest coverage, pgvector integration tests, and LLM evaluations
  for regulatory context utilization.
- Extended documentation for RAG ingestion, configuration, and evaluation.
  
### v1.0.0 - Production deployment baseline

- Added production Docker Compose with backend, frontend/Caddy reverse proxy,
  PostgreSQL, ClamAV, and optional Ollama local-AI services.
- Added production Caddy HTTPS reverse proxy support for
  `compliance.internal` or another internal hostname.
- Added persistent production paths for PostgreSQL data, attachments, Caddy
  state, Ollama models, logs, and backups.
- Added production backup/restore scripts, scheduled backup units, retention
  policy, and restore-smoke-test guidance.
- Added a production runbook covering install, configure, first admin,
  migrations, start, stop, restart, backup, restore, upgrade, secret rotation,
  health checks, and debugging failed uploads or logins.
- Added structured/redacted logging guidance and Docker log rotation.
- Added dependency pinning, image rebuild/update guidance, and vulnerability
  scanning workflow coverage.
- Documented deferred post-1.0 work for user lifecycle, governance, and
  operations.

### v0.4.0 - Audit trail baseline

- Added persistent `AuditEvent` records with controlled action and target-type
  enums.
- Added admin-only `/audit-events` listing with actor, action, target, and
  date-range filters.
- Recorded audit events for key finding, certification, attachment, user,
  authentication, authorization, and AI-analysis workflows.
- Updated attachment downloads to use a stable fallback filename when
  attachment metadata has no display name.
- Aligned API schema exports with service schemas to avoid duplicate Pydantic
  model classes.

### v0.3.0 - Production deployment readiness

- Added staging and production Docker deployment documentation and environment
  guidance.
- Added backup and restore scripts for PostgreSQL data and attachment storage.
- Added local, disabled, and Anthropic AI mode configuration guidance.
- Hardened staging restore deployment checks.

### v0.2.0 - Authentication and authorization

- Added JWT authentication and role-based authorization.
- Added hierarchical roles with minimum-role route dependencies.
- Split public user schemas from credential-bearing user schemas.
- Added password-backed user creation with hashed password storage.
- Added admin authorization to user management and administrative create,
  archive, and restore routes.
- Added inspector authorization checks for finding and attachment workflows that
  belong to assigned certifications.
- Added reviewer authorization for site analysis.
- Updated the frontend API layer to request bearer-token credentials and retry
  protected requests after authentication.
- Expanded and reorganized auth tests around `authentication.py` and
  `authorization.py`.
- Added user creation fields for role and active status.
- Updated route and service tests for protected user, finding, attachment, and
  administrative workflows.

### v0.1.1 - Anthropic API reliability patch

- Improved retry/error handling for Anthropic API failures.
- Separated transient provider errors from terminal request/configuration
  failures.

### v0.1.0 - Backend MVP

- FastAPI backend for clients, sites, certifications, findings, attachments,
  rules, regulations, and certifiers.
- Added site history, attachment context, archive/restore basics, and
  AI-assisted site analysis preview.

## Author

Elliott Bache

## License

PolyForm Noncommercial License 1.0.0. See `LICENSE`.
<!-- docs:end -->
