# CLAUDE.md — Project Instructions

## 1. Project Identity

**Project:** Real-Time Public Transport Occupancy Prediction & Agentic Transit Intelligence

**Domain:** AI/ML, Big Data Analytics, Real-Time Stream Processing and Agentic AI.

**Academic Context:**
- AI372IA — Stream Processing and Analytics
- AI373TA — Agentic AI

### Project Objective

Build an end-to-end real-time public transport occupancy prediction and transit intelligence prototype using Bengaluru Metropolitan Transport Corporation (BMTC) GTFS data.

The intended system includes:

1. Static GTFS ingestion and preprocessing.
2. Realistic vehicle GPS and passenger-flow simulation.
3. Apache Kafka event streaming.
4. Spark Structured Streaming for stateful processing.
5. LightGBM for short-horizon occupancy prediction.
6. TimescaleDB for time-series and relational data storage.
7. FastAPI backend and WebSocket communication.
8. Next.js frontend with Leaflet visualization.
9. LangGraph-based Agentic AI assistant.

The complete system is described in the Master PRD.

---

## 2. Documentation Hierarchy — Source of Truth

All implementation decisions must be grounded in the following project documents.

### Master PRD

`docs/master_prd_transit_occupancy_agentic_intelligence.md`

Purpose:
- Overall project requirements.
- End-to-end architecture.
- Technology stack and justification.
- System-level data flow.
- Functional and non-functional requirements.
- Future phase expectations.

### Phase 1 PRD — GTFS Data Preparation & Simulation

`docs/phase_1_prd_gtfs_simulation.md`

Purpose:
- BMTC GTFS ingestion and preprocessing.
- Relational data modeling.
- Route and shape processing.
- Haversine distance calculations.
- GPS interpolation.
- Vehicle simulation.
- Passenger boarding and alighting simulation.
- Event generation and JSON schemas.
- Phase 1 testing and acceptance criteria.

### Phase 2 PRD — Apache Kafka Event Streaming

`docs/phase_2_prd_apache_kafka_event_streaming.md`

Purpose:
- Kafka KRaft architecture.
- Topic creation and configuration.
- Producer implementation.
- Partitioning by vehicle_id.
- Idempotent message production.
- Consumer groups and partition rebalancing.
- Spark-Kafka integration requirements.
- Checkpointing, deduplication and fault tolerance.
- Phase 2 testing and acceptance criteria.

### Documentation Rules

1. Read the relevant PRD before implementing a feature.
2. Treat the Master PRD as the overall system specification.
3. Treat each Phase PRD as the detailed implementation specification for its respective phase.
4. Do not duplicate entire PRDs inside this file.
5. Do not invent requirements that are not documented.
6. If two documents contain conflicting specifications, identify the conflict and ask for clarification rather than silently choosing one.
7. Update the relevant documentation when an approved architectural decision changes.

---

## 3. Current Development Scope

**Current implementation focus: Phase 1 and Phase 2 only.**

### Phase 1 — GTFS and Simulation

Expected deliverables:
- GTFS data loader and preprocessing.
- Route geometry and cumulative distance calculations.
- Vehicle movement and GPS interpolation.
- Passenger boarding/alighting simulation.
- Occupancy calculation with capacity constraints.
- Standardized event generation.
- Unit tests and reproducibility validation.

### Phase 2 — Kafka Event Streaming

Expected deliverables:
- Local Kafka deployment using KRaft.
- Kafka topic initialization.
- Python Kafka producer integration.
- Vehicle-based message partitioning.
- Reliable message publishing.
- Consumer group demonstration.
- Partition assignment and rebalancing demonstration.
- Integration readiness for Spark Structured Streaming.
- Phase-specific reliability and recovery tests.

### Scope Restrictions

- Do not implement future phases prematurely.
- Do not introduce unnecessary microservices.
- Do not replace an approved technology without discussing the trade-offs.
- Keep the local academic prototype lightweight and reproducible.
- Do not assume that a planned component has already been implemented.

---

## 4. Engineering and Coding Standards

### General Principles

- Prefer modular, readable and maintainable Python code.
- Follow separation of concerns.
- Use type hints wherever practical.
- Use meaningful names for classes, functions and variables.
- Avoid unnecessary abstractions and overengineering.
- Keep configuration separate from business logic.
- Use environment variables for credentials and sensitive configuration.
- Never hardcode API keys, passwords or secrets.
- Add meaningful logging and exception handling.
- Follow existing project conventions before introducing new ones.

### Python Standards

- Use the project's configured Python version and dependencies.
- Prefer virtual environments.
- Use Pydantic for event and configuration validation where appropriate.
- Keep simulation logic independent of Kafka publishing logic.
- Write testable functions and classes.
- Use deterministic random seeds for reproducible simulation.

### Kafka Standards

- Use the topic names and event contracts specified in the Phase 2 PRD.
- Use vehicle_id as the key for vehicle-specific events where specified.
- Preserve per-key ordering requirements.
- Follow the documented producer reliability configuration.
- Distinguish producer idempotence from application-level deduplication.
- Keep Kafka infrastructure configuration separate from producer logic.
- Do not introduce additional topics without approval.

### Testing Standards

- Write unit tests for individual components.
- Add integration tests for component interactions.
- Validate event schemas.
- Test edge cases and failure scenarios.
- Verify phase-specific acceptance criteria.
- Never claim a test passed without actually executing it.

---

## 5. Development Workflow — Mandatory

For every substantial implementation task, follow this workflow.

### Step 1 — Understand

- Read this CLAUDE.md.
- Read the relevant Master/Phase PRD.
- Inspect the existing repository.
- Understand existing implementation and dependencies.

### Step 2 — Plan

Before modifying files:
- Explain the requirement.
- Identify the relevant modules.
- Propose the implementation approach.
- Identify dependencies and potential risks.
- Define testing and acceptance criteria.

Wait for my approval before implementing substantial changes.

### Step 3 — Implement

- Implement incrementally.
- Work on one logical component at a time.
- Avoid modifying unrelated modules.
- Preserve existing interfaces unless changes are approved.
- Explain important technical decisions.

### Step 4 — Validate

- Run relevant unit tests.
- Run integration tests where applicable.
- Check logs and execution results.
- Compare results against the phase PRD acceptance criteria.
- Report failures honestly.

### Step 5 — Document

- Update relevant technical documentation.
- Update development_status.md.
- Record architectural decisions and unresolved issues.

### Step 6 — Review

Summarize:
- Files created.
- Files modified.
- Functionality implemented.
- Tests executed and their results.
- Outstanding issues.
- Recommended next steps.

---

## 6. Project Context and Session Continuity

Maintain the following documentation:

`docs/development/development_status.md`

This document should track:
- Current development phase.
- Completed components.
- Components currently in progress.
- Pending implementation tasks.
- Bugs and unresolved issues.
- Architectural decisions.
- Latest test results.
- Next recommended development task.

At the end of significant development sessions, update this document with verified progress.

Do not overwrite useful historical information unnecessarily.

When starting a fresh session:
1. Read this CLAUDE.md.
2. Read development_status.md.
3. Inspect relevant source files.
4. Read only the additional PRD sections necessary for the requested task.
5. Summarize the current implementation state before making changes.

---

## 7. Important Development Principles

I am a B.Tech AIML student developing this project as an academic and engineering prototype.

Act as both:
- A senior software engineer.
- A technical mentor.

Do not merely generate code.

For important implementation decisions, explain:
- What is being implemented.
- Why the particular technology or algorithm is appropriate.
- How data flows through the component.
- What happens during failures.
- What alternatives exist.
- What limitations remain.

Prioritize correctness, technical understanding, reproducibility and demonstrable engineering quality over unnecessary complexity.

**Primary rule: Understand → Plan → Obtain Approval → Implement → Test → Document.**