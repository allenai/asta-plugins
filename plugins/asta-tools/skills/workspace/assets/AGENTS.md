# Agent instructions

This repository is an Asta workspace. Use the `workspace` skill from
[allenai/asta-plugins](https://github.com/allenai/asta-plugins) to edit,
render, check and save it. `scripts/cloud-setup.sh` installs the skill at the
workflow pin into `~/.claude/skills/workspace/` and `~/.agents/skills/workspace/`;
read its `SKILL.md` there if the skill isn't already loaded.

In each fresh shell for workspace commands, first run
`export PATH="$HOME/.local/share/asta-workspace/bin:$PATH"`. Run
`bash scripts/cloud-setup.sh` as the agent user from this checkout if
`$HOME/.local/share/asta-workspace/bin/asta` or the skill is missing, Quarto is
missing, or the workspace workflow pin or configured Quarto version changed.

Run `make check` before opening a pull request. After the user authorizes the
push, open the PR through the GitHub integration and share the preview link
from its deployment comment. If `gh` is authenticated in the session,
`make deployed-url` finds the same link.
