# Security policy

OPP Engine is part of the Open Privacy Protocol, a project about protecting sensitive data, so we
take vulnerabilities seriously.

## Reporting a vulnerability

**Please do not open a public issue, discussion or pull request for security problems.**

Report privately through GitHub's private vulnerability reporting: open this repository's
**Security** tab and choose **Report a vulnerability**.

Please include the affected version or commit, a description of the issue and its impact, and steps
to reproduce **using fictional data only**.

We aim to acknowledge reports within 3 business days and to agree on a disclosure timeline with
you. We credit reporters who wish to be credited.

## Scope

In scope, for example: data values written into a privacy model, report or log; a query engine
returning `allow` for content its model says must be blocked or redacted; authentication bypass in
the HTTP server; unsafe deserialization of OPP documents; and vulnerabilities in released model
artifacts or their verification.

## Supported versions

OPP is pre-1.0. Security fixes are made on the `main` branch and in the latest release.
