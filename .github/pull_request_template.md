## Summary

<!-- What does this change do and why? -->

## Related issue

<!-- Closes #... or links to the relevant milestone task. -->

## Changes

<!-- Bullet the important implementation changes. -->

## Test evidence

```text
pytest
ruff check .
mypy app
lint-imports
```

## Checklist

- [ ] Tests were added or updated and pass.
- [ ] No existing test was weakened, skipped or deleted.
- [ ] `ruff check .`, `mypy app` and `lint-imports` pass.
- [ ] No invoice contents, secrets, credentials or personal data are included.
- [ ] Policy thresholds and severities remain in `policy/policy.yaml`.
- [ ] Audit events are written where the change touches a pipeline stage or human action.
- [ ] `docs/MILESTONES.md` and `docs/ASSUMPTIONS.md` are updated where needed.
