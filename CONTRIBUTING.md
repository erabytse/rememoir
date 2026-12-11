# Contributing

Thanks for helping. Rememoir stays small on purpose: please open an issue before a large change.

1. Fork, then `git checkout -b feat/short-name`
2. `pip install -e ".[dev]"`
3. Add a test for any behaviour change. Tests must not use the network.
4. `pytest && ruff check .`
5. Update `CHANGELOG.md` under "Unreleased", then open a pull request.

Style: type hints, docstrings on public methods, no new runtime dependency in the core.
Security issues: please report privately through GitHub's "Report a vulnerability" (Security tab), not in a public issue.
