# Asta plugins

Installable plugins, discoverable via `.claude-plugin/marketplace.json`:

- **`asta-tools/`** — research skills (paper search, literature reports, experiments, etc.) and shared permission hooks. Install this one to use Asta.
- **`asta-flows/`** — multi-step research workflow built on top of Asta (`asta-flows`). **Requires `asta-tools`.**
- **`asta-flows/`** — autonomous research planning built on top of Asta (`asta-flows`). **Requires `asta-tools`.**- 
- **`asta-dev/`** — skills for working on Asta itself (`improve-skills`, `research-challenge`). **Requires `asta-tools`.**

## Installing

```bash
# Claude Code + Codex (whole plugin, native plugin system, auto-updates)
npx plugins add allenai/asta-plugins                # pick the plugins you want

# Any agent (skills only)
npx skills add allenai/asta-plugins

# OpenCode v2 (skills only; verified in CI by scripts/verify-opencode-install.sh)
npx skills add allenai/asta-plugins -g -a opencode
```
