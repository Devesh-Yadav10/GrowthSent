# GrowthSent documentation

The open-source repository provides a local development workspace with optional integrations. It is not a turnkey public mail host. The hosted service has a separate release and operational lifecycle.

Run shell commands from the repository root unless a guide says otherwise. Use a fresh, disposable workspace and synthetic data for development and testing. Never use actual customer mail or production credentials in examples.

## Getting started

| Guide | Purpose |
| --- | --- |
| [Repository quickstart](../README.md#quickstart) | Install dependencies and start the local workspace |
| [Local dashboard](getting-started/DASHBOARD_LOCAL.md) | Projects, support desk, widget configuration and mail UI |
| [Contribution guide](../CONTRIBUTING.md) | First contribution, tests and pull requests |
| [Staging recipe](../staging/README.md) | Disposable visitor-to-owner support handoff |

## Mail

| Guide | Purpose |
| --- | --- |
| [Mail backend](mail/MAIL_BACKEND.md) | Loopback SMTP, local capture worker and HTTP contract |
| [Mail productivity](mail/MAIL_PRODUCTIVITY.md) | Contacts, templates, signatures, search and labels |
| [Content policy](mail/MAIL_CONTENT_POLICY.md) | Attachment and MIME handling limits |
| [Domain ownership and DNS](mail/MAIL_DOMAIN_DNS.md) | Verification and routing diagnostics |
| [Mail UI acceptance](../tests/MAIL_UI_ACCEPTANCE.md) | Frontend test workflows and manual checks |

## Optional integrations

These integrations require separate authorization and configuration; they are not needed to contribute to the local application.

| Guide | Purpose |
| --- | --- |
| [MCP installer](integrations/MCP_INSTALLER.md) | Inspect plans and install the widget after explicit approval |
| [MongoDB storage](integrations/ATLAS_SUPPORT.md) | Storage mode, design and limits |
| [Atlas Search](integrations/ATLAS_SEARCH.md) | Optional search indexes and configuration |
| [Clerk authentication](integrations/CLERK_AUTH.md) | Optional founder authentication |
| [Clerk publishable-key integration](integrations/CLERK_LIVE.md) | Dashboard identity-provider setup |
| [AWS foundation](integrations/AWS_FREE.md) | Optional control-plane checks and budget planning |

## Operations

| Guide | Purpose |
| --- | --- |
| [Local storage recovery](operations/RECOVERY.md) | Initialization, migration, backup and restore |
| [Hosted deployment](operations/DEPLOYMENT.md) | Deployment architecture and rollback guidance |
| [Support release checklist](operations/SUPPORT_RELEASE_CHECKLIST.md) | Integration checks and go/no-go gates |

## Historical verification

These records preserve evidence from earlier development snapshots. They are not present-day test results or production guarantees.

- [Local hardening release](archive/HARDENING_RELEASE.md)
- [Mail QA evidence](archive/MAIL_QA.md)
- [Professional mailbox release](archive/PROFESSIONAL_MAIL_RELEASE.md)

## Community

- [Contributing](../CONTRIBUTING.md)
- [Code of Conduct](../CODE_OF_CONDUCT.md)
- [Security Policy](../SECURITY.md)
- [MIT License](../LICENSE)
