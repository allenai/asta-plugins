# Agent instructions

This repository is an Asta workspace. Use the `workspace` skill from
[allenai/asta-plugins](https://github.com/allenai/asta-plugins) to edit,
render, check and save it. The repo's `.agents/skills/workspace/` contains the
skill. In Codex Cloud, rerun `bash scripts/cloud-setup.sh` from this checkout
if Asta or Quarto is missing or the workspace workflow pin changed.

Run `make check` before opening a pull request. After the user authorizes the
push, open the PR through the GitHub integration and share the preview link
from its deployment comment. If `gh` is already authenticated in the session,
`make deployed-url` can find the same link.
