---
---

# snflwr.ai Documentation

Welcome to the snflwr.ai documentation. This K-12 education platform provides AI tutoring with safety filtering, parental consent and student data controls. For what is and is not legally settled, see [Current Status](./CURRENT_STATUS.md).

## Documentation Structure

### [Architecture](./architecture/)
Technical architecture, API reference, and system design documents.
- [System Architecture Overview](./architecture/ARCHITECTURE.md)
- [API Reference](./architecture/API_REFERENCE.md)
- [API Examples](./architecture/API_EXAMPLES.md)
- [Open WebUI Integration](./architecture/OPENWEBUI_INTEGRATION.md)

### [Compliance](./compliance/)
Parental consent, required notices and security controls. These describe the software, not a legal review.
- [COPPA Consent Mechanism](./compliance/COPPA_CONSENT_MECHANISM.md)
- [Security Controls](./compliance/SECURITY_COMPLIANCE.md)
- [Who Can See a Child's Data](./compliance/PARENT_DASHBOARD_SECURITY.md)

### [Deployment](./deployment/)
Production deployment guides and operational documentation.
- [Production Deployment Guide](./deployment/PRODUCTION_DEPLOYMENT_GUIDE.md)
- [Production Deployment Checklist](./deployment/PRODUCTION_DEPLOYMENT_CHECKLIST.md)
- [HTTPS Deployment Guide](./deployment/HTTPS_DEPLOYMENT_GUIDE.md)
- [PostgreSQL Deployment](./deployment/POSTGRESQL_DEPLOYMENT.md)
- [Scaling Guide](./deployment/SCALING_GUIDE.md)
- [Monitoring Guide](./deployment/MONITORING_GUIDE.md)
- [Incident Response Runbook](./deployment/INCIDENT_RESPONSE_RUNBOOK.md)

### [Guides](./guides/)
Setup and configuration guides.
- [Quick Start](./guides/QUICKSTART.md)
- [Setup for Developers](./guides/SETUP.md)
- [Admin Bootstrap](./guides/ADMIN_BOOTSTRAP.md)
- [Keys and Passwords](./guides/SECRETS_MANAGEMENT_GUIDE.md)
- [Email Setup](./guides/SMTP_SETUP_GUIDE.md)
- [Backups and Restore](./guides/DR_RUNBOOK.md)
- [Speaking to the Tutor](./guides/VOICE_INPUT.md)
- [Students' Own Settings](./guides/STUDENT_SETTINGS.md)
- [Upgrading](./guides/UPGRADING.md)
- [Database Guide](./guides/DATABASE_GUIDE.md)
- [Troubleshooting Guide](./guides/TROUBLESHOOTING_GUIDE.md)

### Status
- **[Current Status (canonical)](./CURRENT_STATUS.md)** — the single source of truth for launch-readiness

### [Safety](./safety/)
Content safety and filtering documentation.
- [Request Flow & Safety Pipeline](./architecture/REQUEST_FLOW_AND_SAFETY.md) — how every turn is gated (canonical)
- [What Changes With a Child's Age](./safety/GRADE_BASED_FILTERING.md)
- [Safety Limitations](./safety/SAFETY_LIMITATIONS.md)
- [Manual Safety Test Checklist](./safety/MANUAL_SAFETY_TEST_CHECKLIST.md)

## Quick Links

- **Getting Started**: [Quick Start Guide](./guides/QUICKSTART.md)
- **Production Deploy**: [Production Deployment Guide](./deployment/PRODUCTION_DEPLOYMENT_GUIDE.md)
- **API Reference**: [API Reference](./architecture/API_REFERENCE.md)
- **Compliance**: [Current Status](./CURRENT_STATUS.md)
