# Agent instructions

This repository is an Asta workspace. Use the `workspace` skill from
[allenai/asta-plugins](https://github.com/allenai/asta-plugins) to edit,
render, check and save it. If the skill isn't loaded, install it with
`npx skills add allenai/asta-plugins -g --yes`.

Run `make check` before opening a pull request. There is no user-reachable
preview port: push the branch, open the PR, then run `make deployed-url` and
give the user that URL.
