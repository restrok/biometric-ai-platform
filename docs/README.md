# Biometric AI Platform Documentation

Welcome to the documentation for the **Biometric AI Platform**!

## 📚 Documentation Index

### 📐 Architecture & System Design
- [System Architecture & Multi-Agent Overview](architecture/system-overview.md) — Multi-agent topology, agent mandates, and control flow.
- [Database Architecture & Storage Guidelines](architecture/database-design.md) — Hybrid Lakehouse (Firestore OLTP vs BigQuery OLAP) & ETL pipelines.
- [SRE Standards & Observability](architecture/sre-and-observability.md) — SRE dry-run guardrails, FinOps cost auditing, and tracing.

### 🛠️ Developer Guides
- [Getting Started Guide](guides/getting-started.md) — Local setup, environment configuration, and running the service.
- [Developer Guide](guides/developer-guide.md) — Codebase structure, standards, and testing workflows.
- [External Agent API Guide](guides/external-agent-api-guide.md) — REST API endpoints and multi-tenant header specs.
- [Engineering Standards](guides/engineering-standards.md) — Platform coding principles and agent guardrails.

### 🏛️ Architecture Decision Records & Improvement Loop
- [Platform Architecture (`ARCHITECTURE.md`)](../ARCHITECTURE.md) — Current MCP-First + Android PWA architecture and Mermaid diagram.
- [ADR Index](adr/README.md) — Accepted Architecture Decision Records (`0001`–`0009`).
- [AI Improvement Loop State](ai-loop/STATE.md) — Current loop phase, active task, and backlog.
- [AI Improvement Log (Bitácora)](ai-loop/BITACORA.md) — Measurable history and evaluator scores for every loop.
- [Rollback Strategy & Runbook](ai-loop/ROLLBACK.md) — Git revert, Docker `rollback-prev` snapshot, and smoke-gated homelab deploys.

### 📜 Archive & Historical Plans
- [Historical Plans & Roadmaps](archive/plans/) — Archive of feature designs, milestone plans, and roadmaps.
