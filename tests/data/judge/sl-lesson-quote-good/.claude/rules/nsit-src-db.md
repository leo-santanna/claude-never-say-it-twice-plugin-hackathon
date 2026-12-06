---
paths: ["src/db/**"]
---
# Rules for src/db/** (managed by never-say-it-twice)

- All SQL in src/db/ must go through the sql tagged template from src/db/query.js. Why: Raw SQL strings caused an injection bug last year. Source: user, 2026-12-06 [r0002]
