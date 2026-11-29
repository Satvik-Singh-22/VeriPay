# Security policy

## Supported versions

VeriPay is at an early development stage. Security fixes are applied to the latest `0.1.x`
release and the `main` branch.

## Reporting a vulnerability

Please do **not** open a public issue for a security problem.

Use GitHub's private vulnerability reporting for this repository:

1. Open the repository's **Security** tab.
2. Choose **Report a vulnerability**.
3. Include the affected version or commit, a reproduction, and the impact.

If private reporting is unavailable, contact the repository owner directly through GitHub.

## What to include

- A description of the issue and its impact.
- Steps to reproduce, with secrets and invoice contents removed.
- The affected version, commit, database and deployment mode.
- Any suggested fix or mitigation.

## Scope

Security-sensitive areas include, but are not limited to:

- authentication and authorisation;
- invoice file handling and upload limits;
- database access and migrations;
- policy loading and version publishing;
- audit-event integrity;
- accidental payment-release behaviour.

## Data handling

Never include real invoice contents, personal data, credentials, API keys or database dumps in a
report. Use synthetic data from `fixtures/` where possible.
