# Vendored upstream: llm-research

- Source: https://github.com/Robin9989Law/llm-research
- Revision: 623493843eeed568a43cdb65c0037907dafc8dc0
- Upstream version: 0.13.2
- Vendored on: 2026-12-05 (updated from ff6a962 / 0.13.1)

This directory contains the upstream skill manuals, references, templates, Python audit
CLIs, dashboard collector/server/assets, rule texts, and third-party license notices.
It is included so the DSH plugin can expose the same staged research workflow without
requiring a separate clone.

Licenses: see `THIRD_PARTY_LICENSES/`; upstream MIT notice is also mirrored under
`docs/antigravity/licenses/nature-skills-MIT-notices.txt`.

The Python audit tools are read-only unless an upstream command explicitly writes
(e.g. `--write-macros`); the DSH wrapper blocks the known write/record-holdout flags,
and the five audit CLIs are patched with `allow_abbrev=False` on their top-level and
subcommand parsers so abbreviated dangerous flags cannot be resolved.
