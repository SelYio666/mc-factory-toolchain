# MC-Factory Toolchain

MC-Factory Toolchain is a Python 3.11+ toolkit for planning, dispatching, validating, reviewing, and exporting Minecraft 1.21.1 NeoForge content.

This repository contains the v13.2 toolchain, the small validator modules it needs, an example batch, and one exported reference pack. Runtime state, local logs, model handoff records, caches, and machine-specific paths are intentionally excluded.

## Features

- Generate repeatable content plans from templates
- Schedule dependent work in waves with route and approval gates
- Keep a local SQLite state machine for each batch
- Validate enemy, boss, chapter, VFX, character, weapon, skill, and animation answers
- Apply balance ranges from the included reference table
- Review and export accepted content into mod data
- Produce, verify, and replay a SHA-256 release receipt
- Run and normalize NeoForge GameTest, JUnit, JSON, and log results into release evidence
- Generate a minimal NeoForge 1.21.1 ModDevGradle project with a smoke GameTest
- Run the offline test suite without external AI services

## Requirements

- Python 3.11 or newer
- `jsonschema` and `Pillow`
- JDK 21 is optional and only needed for Java-side checks
- Foreman and model routing are optional and only needed for live dispatch or AI review

Install the Python dependencies with:

```powershell
python -m pip install -r requirements.txt
```

## Quick start

Run the tests from the repository root:

```powershell
python -B -X utf8 -m unittest discover -s tools -p "test*.py"
```

Preview the example batch:

```powershell
python -B -X utf8 tools\wave_runner.py examples\pack-volt1 preview
```

Generate a new batch:

```powershell
python -B -X utf8 tools\batch_templates.py VOLT-02 "雷暴高塔" work\volt-02 --enemies 2 --vfx 2
```

For a complete production run, review the generated plan first. Pass `--approve` only after that review.

```powershell
python -B -X utf8 tools\produce.py VOLT-02 "雷暴高塔" volt --approve --source-audit D:\Minecraft\sources\volt.zip --no-game
```

After export, save the review evidence in a receipt and verify it before publishing the mod.

```powershell
python -B -X utf8 tools\run_gametest.py --input work\volt-02\run\latest.log --output work\volt-02\run\GAME_TEST_REPORT.json -- gradle runGameTestServer
python -B -X utf8 tools\release_receipt.py create work\volt-02 work\volt-02\RELEASE_RECEIPT.json --export-dir work\volt-02\export --gamecheck work\volt-02\run\GAME_TEST_REPORT.json --require-gamecheck-pass
python -B -X utf8 tools\release_receipt.py verify work\volt-02\RELEASE_RECEIPT.json
```

The live `send`, `collect`, and `review` operations require the external Foreman setup described in `docs\OPERATIONS.md`. Runtime paths are read from `FACTORY_*` environment variables. Add `--source-audit <directory-or-zip>` to an export when the batch uses external PMX or VMD sources.

## Layout

| Path | Purpose |
| --- | --- |
| `tools/` | Planning, dispatch, validation, review, export, project generation, and tests |
| `vendor/mc_factory/` | Minimal validator modules used by `tools/checks.py` |
| `assets/balance.json` | Reference enemy balance table used by range checks |
| `examples/pack-volt1/` | Reproducible plan and answer fixtures |
| `examples/export-volt1/` | Reference exported mod data and particle textures |
| `docs/OPERATIONS.md` | Live-operation setup, release receipts, and safety notes |
| `docs/release_receipt.schema.json` | JSON Schema for portable release receipts |
| `docs/gametest_report.schema.json` | JSON Schema for normalized GameTest evidence |
| `docs/model_manifest.schema.json` | JSON Schema for PMX and VMD model manifests |
| `docs/REFERENCE_PROJECTS.md` | Reusable upstream projects and license boundaries |

## Privacy and generated state

Batch databases, logs, prompts, model answers from live runs, and local caches should stay outside version control. The default `.gitignore` covers these files. Example fixtures included here are static test inputs and outputs selected for redistribution.

## License

The original project code is released under the MIT License. Third-party files retain their own notices. See `LICENSE` and the notices under `examples/export-volt1/`.
