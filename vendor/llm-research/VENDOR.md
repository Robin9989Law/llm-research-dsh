# Vendored upstream: llm-research

- Source: https://github.com/Robin9989Law/llm-research
- Revision: ff6a962923dc2e025ae1f7f4b5b08377b895ce24
- Upstream version: 0.13.1
- Vendored on: 2026-12-05

This directory contains the upstream skill manuals, references, templates, Python audit
CLIs, dashboard collector/server/assets, rule texts, and third-party license notices.
It is included so the DSH plugin can expose the same staged research workflow without
requiring a separate clone.

Licenses: see `THIRD_PARTY_LICENSES/`; upstream MIT notice is also mirrored under
`docs/antigravity/licenses/nature-skills-MIT-notices.txt`.

The Python audit tools are read-only unless an upstream command explicitly writes
(e.g. `--write-macros`); the DSH wrapper blocks the known write/record-holdout flags.
