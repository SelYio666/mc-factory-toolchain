# Live operations

The offline planner, validators, and tests work without external services. Live dispatch requires the local Foreman command and the route configuration used by your environment.

## Optional configuration

The open-source checkout uses folders under `work/` when these variables are unset. Set them when connecting the toolchain to a real project.

- `FACTORY_FOREMAN` points to the Foreman directory that contains `foreman.mjs`.
- `FACTORY_WORKSHOP` points to the Minecraft workshop directory with JDK, Gradle, and caches.
- `FACTORY_MOD` points to the target mod project.
- `FACTORY_MOD_SRC` points to `EnemyCatalog.java` when Java-side export checks are enabled. If it is unset, the path is derived from `FACTORY_MOD`.
- `FACTORY_FLIPBOOKS` points to the optional TsubuNova Flipbooks archive.

A PowerShell setup can look like this.

```powershell
$env:FACTORY_FOREMAN = 'D:\tools\foreman'
$env:FACTORY_WORKSHOP = 'D:\Minecraft\MC-Workshop'
$env:FACTORY_MOD = 'D:\Minecraft\MC-Factory'
$env:FACTORY_MOD_SRC = 'D:\Minecraft\MC-Factory\src\main\java\local\mccast\EnemyCatalog.java'
$env:FACTORY_FLIPBOOKS = 'D:\Minecraft\vendor\TsubuNova-Flipbooks.zip'
```

Keep credentials in the environment or a local secret manager. Do not put them in plans, prompts, logs, or committed files.

## Batch lifecycle

1. Generate a plan.
2. Review the plan fingerprint.
3. Approve the fingerprint manually.
4. Send or submit local results.
5. Collect and review results.
6. Export only accepted content.
7. Create and verify a release receipt.

`produce.py` stops after writing a new plan until it receives `--approve`. The game step checks both free disk space and available memory when the host exposes a memory probe. The export command can enforce the source asset licence manifest by passing `--asset-root` and `--asset-manifest` together. A private asset, unknown licence, missing origin, unsafe path, or hash mismatch stops the export before the output directory is created. Pass `--source-audit` for a PMX or VMD package. The audit records file hashes and rejects unsafe paths, duplicate names, and missing texture references.

## PMX and VMD model manifest

Use `model_manifest.py` after the source audit when a package needs a compact, machine-readable inventory. The bridge reuses the audit hashes and safety checks, then parses PMX counts for vertices, triangles, materials, morphs, bones, IK constraints, rigid bodies, and joints. VMD files report motion records, animation tracks, and frame bounds. PMD files are recorded as unsupported so they cannot silently pass a strict manifest check.

```powershell
python -B -X utf8 tools\model_manifest.py `
  D:\Minecraft\sources\character-pack.zip `
  --output work\character-pack\model_manifest.json `
  --strict
```

`--strict` returns code `2` for unsafe paths, duplicate files or names, missing textures, unsupported PMD files, and parse errors. The portable format is described in [`model_manifest.schema.json`](model_manifest.schema.json).

The live commands intentionally require explicit approval and do not automatically retry or switch routes.

Answer checks accept `[check:enemy]`, `[check:boss]`, `[check:chapter]`, `[check:vfx]`, `[check:character]`, `[check:weapon]`, `[check:skill]`, and `[check:animation]` prefixes. The last four use the repository schemas for character, weapon, skill, and animation reports.

## NeoForge project template

Generate a fresh NeoForge 1.21.1 project without copying the upstream MDK source tree into this repository. The generator creates ModDevGradle configuration, Java 21 settings, data and GameTest run configurations, mod metadata, a smoke GameTest, and a small README. It refuses to write into an existing directory.

```powershell
python -B -X utf8 tools\neoforge_template.py .\work\sunmint-mod `
  --mod-id sunmint `
  --mod-name "Sun Mint" `
  --group-id local.sunmint `
  --version 0.1.0 `
  --license MIT

Set-Location .\work\sunmint-mod
gradle runGameTestServer
gradle build
```

The default versions are Minecraft 1.21.1, NeoForge 21.1.268, ModDevGradle 2.0.151, Parchment mappings 2024.11.17, and Java 21. Pass the version options when a project needs a different compatible set. The generated project deliberately omits the Gradle wrapper binary. Run `gradle wrapper` inside the generated project when you want to pin a wrapper distribution.

## GameTest evidence

Use `gametest_report.py` to normalize the result formats commonly produced by NeoForge, Gradle test tasks, and local GameTest runs. The command accepts JUnit XML, JSON result files, and logs containing explicit `[GameTest] PASS`, `[GameTest] FAIL`, or `[GameTest] SKIP` markers. It writes a normalized summary with SHA-256 hashes for the input sources.

```powershell
python -B -X utf8 tools\gametest_report.py `
  run\TEST-gametest.xml run\latest.log `
  --output run\GAME_TEST_REPORT.json

# Run the external task and normalize the evidence even when Gradle fails.
python -B -X utf8 tools\run_gametest.py `
  --input run\latest.log `
  --output run\GAME_TEST_REPORT.json `
  -- gradle runGameTestServer

python -B -X utf8 tools\release_receipt.py create `
  work\volt-02 `
  work\volt-02\RELEASE_RECEIPT.json `
  --export-dir work\volt-02\export `
  --gamecheck work\volt-02\run\GAME_TEST_REPORT.json `
  --require-gamecheck-pass
```

A failed test makes the report command exit with code `1`, so it can be used as a CI gate. The `run_gametest.py` wrapper executes the command with an argument list, then reads the configured evidence files and writes the normalized report. A failed external command still gets a report attempt, and its non-zero exit code is preserved. A report containing only skipped tests has status `SKIP` and exits successfully for workflows that allow an unavailable optional suite. The portable report format is described in [`gametest_report.schema.json`](gametest_report.schema.json).

## Release receipts

A release receipt records the plan, accepted reviewer answers, prompt files, reviewer job IDs, model and credit metadata, optional export and game-check reports, and SHA-256 hashes for every recorded artifact. It makes a release review reproducible after the batch has left the active workspace.

Create a receipt after the batch has been approved and exported.

```powershell
python -B -X utf8 tools\release_receipt.py create `
  work\volt-02 `
  work\volt-02\RELEASE_RECEIPT.json `
  --export-dir work\volt-02\export `
  --prompt work\volt-02\prompts\review.txt `
  --reviewer-job job-example-1234 `
  --model claude-opus-5.5 `
  --credits 1.5 `
  --environment '{"jdk":"21","minecraft":"1.21.1","neoforge":"21.1.268","mod_commit":"<commit>"}'
```

Use `verify` when you want both the receipt content hash and every referenced artifact checked. Use `replay` when you want the artifact replay result from a saved receipt.

```powershell
python -B -X utf8 tools\release_receipt.py verify work\volt-02\RELEASE_RECEIPT.json
python -B -X utf8 tools\release_receipt.py replay work\volt-02\RELEASE_RECEIPT.json

# These wrappers are equivalent for automation.
python -B -X utf8 tools\verify_receipt.py work\volt-02\RELEASE_RECEIPT.json
python -B -X utf8 tools\replay_receipt.py work\volt-02\RELEASE_RECEIPT.json
```

The portable format is described in [`release_receipt.schema.json`](release_receipt.schema.json). Paths in a receipt are absolute paths captured on the machine that created it. Copying a receipt to another machine requires copying the referenced artifacts to the same paths or adapting the paths and regenerating the receipt. A changed artifact or changed receipt content causes verification to fail.

Pass `--require-gamecheck-pass` when a release must have a successful GameTest report. The flag requires `--gamecheck` and checks the report JSON before writing the receipt. `PASS` is accepted. `FAIL`, `SKIP`, malformed JSON, and a missing `status` field stop receipt creation. Omitting the flag keeps the previous behavior and records the report without enforcing its status.
