# Twiggy Genie — Scripts

This directory is reserved for operational, developer, and data-processing scripts introduced in future phases (such as dataset validation and idempotent database seeding).

## Phase 01 Status

No scripts are implemented in Phase 01. This README documents the directory's intended boundary.

## Guidelines for Future Scripts

- Keep scripts explicit, idempotent, and safe to re-run.
- Never hardcode credentials or embed local absolute paths.
- Load configuration from environment variables or CLI flags.
- Treat raw dataset archives under `data/` as read-only inputs.
