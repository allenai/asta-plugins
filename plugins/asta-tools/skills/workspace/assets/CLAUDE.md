# Asta workspace

Use the `workspace` skill in `.claude/skills/workspace/` to edit, render, check
and save this project. In each fresh shell for workspace commands, first run
`export PATH="$HOME/.local/share/asta-workspace/bin:$PATH"`. In a new Claude
Code cloud session, run
`bash scripts/cloud-setup.sh` from this checkout before the first `make check`.
Rerun setup if Asta or Quarto is missing or the workflow pin or configured
Quarto version changes.

Run `make check` before opening a pull request. After the user authorizes the
push, use the GitHub integration to open the PR and share the preview link
from its deployment comment.
