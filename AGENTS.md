# Repository Guidelines

## Project Status & Structure

This directory is currently empty: no source code, tests, assets, dependency manifests, or Git metadata are present. Treat the conventions below as guidance for establishing the project, not descriptions of existing tooling.

When adding the initial implementation, keep application code in `src/`, automated tests in `tests/`, development utilities in `scripts/`, and supporting documentation in `docs/`. Introduce directories only when needed. Document the actual layout and application entry point in `README.md`.

## Build, Test, and Development Commands

No build, test, or local development commands are configured yet. When selecting the toolchain, add reproducible setup instructions and exact commands to `README.md` for:

- Installing dependencies from the committed manifest and lockfile.
- Running the application locally.
- Running automated tests and formatting or lint checks.
- Building distributable artifacts, if applicable.

Do not document commands as supported until their configuration exists and they have been verified.

## Coding Style & Naming Conventions

Follow the chosen language's standard conventions and configure its formatter and linter early. Keep indentation consistent within each language; avoid mixing tabs and spaces. Use descriptive module, function, and variable names. Keep modules focused and avoid unrelated formatting changes.

## Testing Guidelines

No testing framework or coverage threshold is established. Add tests alongside new behavior and regression tests for bug fixes. Use descriptive test names that identify the behavior and expected outcome. Keep tests deterministic and document how to run them without private credentials.

## Commit & Pull Request Guidelines

No Git history is available to establish a commit convention. Use concise, imperative commit subjects, such as `Add local development setup`. Keep commits focused.

Pull requests should explain the change, its purpose, and verification performed. Link relevant issues and include screenshots for visible interface changes. State any setup changes or untested behavior explicitly.

## Security & Configuration

Keep secrets, local environment files, generated artifacts, and downloaded models out of version control. Provide placeholder configuration examples and document required environment variables when configuration is introduced.
