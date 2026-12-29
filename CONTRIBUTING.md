# Contributing

1. Fork the repository and create a focused feature branch.
2. Keep OAuth credentials, encryption keys, MCP endpoint URLs, and upload URLs out of commits and issue reports.
3. Add or update tests for behavior changes.
4. Run ruff check . and pytest before opening a pull request.
5. Describe configuration changes and migration requirements in the pull request.

The service is designed for a single self-hosted operator by default. Changes that introduce multi-user access, public sign-up, or arbitrary file access need a security review.
