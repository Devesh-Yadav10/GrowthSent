# Security policy

GrowthSent handles project-scoped conversations, mailbox contents, attachments, authentication and integration grants. We take reports that could compromise those boundaries seriously.

## Scope and supported versions

GrowthSent is under active development. Reports against the current `main` branch are most useful. Historical snapshots, experimental forks and the `legacy-seo` branch are not actively maintained by this project. Include the affected commit or version if known. This policy makes no guarantee of support for a particular historical release.

## Report a vulnerability privately

Email [kunal.raha@growthsent.com](mailto:kunal.raha@growthsent.com) with a subject such as **GrowthSent security report**. Do not disclose exploitable security details, credentials, private records or identifying data in public issues, pull requests, or comments.

A useful report contains:

- The affected component (for example, local support desk, mail API, or MCP installer) and version.
- A short explanation of the expected security boundary and observed behavior.
- Minimal, repeatable steps using a disposable local environment and synthetic data.
- The potential impact and any suggestions for mitigation, if known.

Redact sensitive values from logs, screenshots and request examples. Never send passwords, API keys, session tokens, install grants, personal messages or customer data. A description with harmless placeholders is enough to begin triage.

The maintainer will assess reports as availability permits and may ask for clarification; there is no guaranteed response time, reward or bug bounty. Please coordinate any public disclosure with the maintainer and give reasonable time to address a confirmed issue.

## Testing boundaries

You may review the public source code and reproduce suspected issues against your own local, isolated installation. This policy does not authorize probing or testing the hosted service, real user accounts, customer domains, or third-party infrastructure. Obtain explicit authorization before any live security testing. Do not attempt to access, alter or retain other people's data, bypass production protections, disrupt service, or send real mail as part of a test.

For ordinary bugs and feature ideas that do not expose security weaknesses, use the [issue tracker](https://github.com/kunalraha-ai/GrowthSent/issues).
