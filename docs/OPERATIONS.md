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

`produce.py` stops after writing a new plan until it receives `--approve`. The game step checks both free disk space and available memory when the host exposes a memory probe. The export command can enforce the source asset licence manifest by passing `--asset-root` and `--asset-manifest` together. A private asset, unknown licence, missing origin, unsafe path, or hash mismatch stops the export before the output directory is created. Pass `--source-audit` for a PMX or VMD package. The audit records file hashes and rejects unsafe paths, duplicate names, and missing texture references.

The live commands intentionally require explicit approval and do not automatically retry or switch routes.
