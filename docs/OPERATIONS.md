# Live operations

The offline planner, validators, and tests work without external services. Live dispatch requires the local Foreman command and the route configuration used by your environment.

## Optional configuration

- `FACTORY_FOREMAN` points to the Foreman executable or wrapper used by `wave_runner.py` and `ai_review.py`.
- `FACTORY_WORKSHOP` points to the Minecraft workshop project when Java-side checks are enabled.
- `FACTORY_MOD` points to the target mod project when Java-side checks are enabled.
- `FACTORY_FLIPBOOKS` points to the optional TsubuNova Flipbooks archive when flipbook import is enabled.

Keep credentials in the environment or a local secret manager. Do not put them in plans, prompts, logs, or committed files.

## Batch lifecycle

1. Generate a plan.
2. Review the plan fingerprint.
3. Approve the fingerprint manually.
4. Send or submit local results.
5. Collect and review results.
6. Export only accepted content.

The live commands intentionally require explicit approval and do not automatically retry or switch routes.
