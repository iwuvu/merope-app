# Merope one-command developer workflow (CLAUDE.md §4). Install just: `winget install Casey.Just` / `brew install just`
# or run it without installing: `uvx --from rust-just just <recipe>`.

set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]
set dotenv-load := true

py := if os_family() == "windows" { ".venv/Scripts/python.exe" } else { ".venv/bin/python" }
pnpm := "corepack pnpm"

# list recipes
default:
    @just --list

# install every toolchain dependency, sync all three lockfiles, create .env
bootstrap:
    {{ if os_family() == "windows" { "powershell -NoProfile -ExecutionPolicy Bypass -File scripts/bootstrap.ps1" } else { "bash scripts/bootstrap.sh" } }}

# regenerate types from protocol/*.schema.json (python, typescript)
proto:
    {{pnpm}} --filter @merope/shell proto
    uvx --from datamodel-code-generator datamodel-codegen --input protocol/merope-rpc.schema.json --input-file-type jsonschema --output merope/rpc/types_gen.py --output-model-type typing.TypedDict --target-python-version 3.10

# OS permissions + toolchain
preflight:
    {{py}} -m merope.preflight

# build the Rust motor daemon
build-motor:
    cargo build -p merope-motor

# run the Halo shell (spawns Orchestrator + Motor)
dev:
    {{pnpm}} --filter @merope/shell tauri dev

# run the Orchestrator alone (for the shell's dev server / mock testing)
orch:
    {{py}} -m merope.orchestrator

# discovery pipeline for an app: just discover WhatsApp
discover target:
    {{py}} -m merope.discovery.discover "{{target}}"

# refresh the local MCP registry index
sync-registries:
    {{py}} -m merope.discovery.sync

# all tests: python (one module per process; the full run segfaults in one process), rust, web
test: test-py test-rust test-web

test-py:
    {{py}} scripts/run_tests.py

test-rust:
    cargo test --workspace

test-web:
    {{pnpm}} --filter @merope/shell test

# lint + typecheck everything new
lint:
    {{py}} -m ruff check merope/rpc merope/tiers merope/rea merope/discovery merope/synth merope/preflight.py merope/orchestrator.py merope/plat/daemon.py tests/test_tiers_gate.py tests/test_tiers_router.py tests/test_rea.py tests/test_orchestrator.py tests/test_protocol.py
    {{py}} -m mypy --ignore-missing-imports --follow-imports=silent merope/rpc merope/tiers merope/rea merope/discovery merope/synth merope/preflight.py merope/orchestrator.py merope/plat/daemon.py
    cargo clippy --workspace -- -D warnings
    {{pnpm}} --filter @merope/shell typecheck
    {{pnpm}} --filter @merope/shell lint

# validate schemas and the builtin skills
check-schemas:
    uvx check-jsonschema --check-metaschema protocol/merope-rpc.schema.json protocol/skill.schema.json
    uvx check-jsonschema --schemafile protocol/skill.schema.json skills/builtin/*.skill.yaml

# verify lockfiles are in sync (fails if a manifest changed without relocking)
locks:
    uv lock --check
    cargo metadata --locked --format-version 1 > {{ if os_family() == "windows" { "$null" } else { "/dev/null" } }}
    {{pnpm}} install --frozen-lockfile

# production build of the shell + sidecars
build:
    cargo build --release -p merope-motor
    {{pnpm}} --filter @merope/shell tauri build

# full gate before shipping: schemas, locks, lint, tests
check: check-schemas locks lint test

# bump VERSION and cut a release (CHANGELOG.md + CHANGELOG_ONBOARDING.json must be updated first)
release version:
    {{py}} scripts/bump_version.py {{version}}
    gh workflow run release-merope.yml -f version=v{{version}}
