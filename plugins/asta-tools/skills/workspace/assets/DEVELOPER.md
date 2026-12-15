# Developing

Edit, preview, and save this research project.

## Preview locally

With [Quarto](https://quarto.org) on the host: `make preview`, open `http://localhost:4848`. `make render` builds once to `_site/`; `make clean` wipes artifacts. Automated callers that report a preview link run `make preview-baseline` before pushing and `make preview-ready` after, which blocks until this push's Pages deployment is live. If a transient API or workflow failure interrupts the wait, the baseline remains so the same command can be retried.

With Asta CLI 0.107.0 or newer, `asta workspace preview` runs your project's `make preview`, including customized or empty targets. It falls back to Quarto if Make is unavailable or its final diagnostic says the preview rule is missing; other failures remain errors. Output stays in the foreground terminal, and the printed URL is available once the server is serving. The Make invocation uses the C locale for recognizable diagnostics and ignores inherited Make control variables; project settings still apply. Ctrl-C, SIGTERM and SIGHUP stop the owned process group on POSIX and exit 130, 143 and 129. The child runs in a separate session, so shell job control is not supported. Make stderr is streamed through a pipe, which can suppress terminal colors; custom commands must not leave background processes holding that stream open.

Make's exit status is authoritative, not a readiness check: an empty or up-to-date target, including an existing `preview` file or directory without a rule, can exit successfully without serving. Define `.PHONY: preview` alongside the preview recipe so Make always runs it; Quarto fallback only follows a missing-rule diagnostic.

The ignored `.asta/cache/preview.json` records the launcher's PID and project path. On POSIX, a rerun reuses a live recorded launcher when port 4848 responds; if it is still starting, retry after it begins serving. Dead or invalid records, including a record matching the new launcher's own PID, are replaced; an occupied port without a live project record is an error. This lightweight check does not prove listener identity or serialize simultaneous starts: rare competing launches, another process reusing a recorded PID, and an unrelated listener taking the port during startup are accepted limitations. A failed launch reports its underlying error and removes its record. Other platforms report an occupied port rather than probing a recorded PID. Keep custom preview commands in the foreground; use `make preview` directly for background launchers or read-only projects.

Managed rules, helpers and the evidence extension use the ref in `.github/workflows/docs.yml`: `@latest` follows final releases, `@main` follows merges, and a release tag or commit pins a version. Change that ref and run `make update-workspace` to refresh the local cache. A standalone, ejected Makefile can instead set `ASTA_PLUGINS_REF`, defaulting to the newest final release tag. Offline renders keep cached rules and evidence with a warning when a fetch fails; a first fetch needs network access.

A release pin works like a lockfile. Run locally, `asta workspace sync` moves a release tag behind the installed CLI's final release forward to that release in the working tree after its rules load and validate, without committing, and prints one line saying so; it never moves a pin backward and leaves `main`, `latest` and commit pins alone. The managed Makefile reruns sync when the installed CLI changes, so the first `make preview` or `make check` after an update moves the pin; commit the move on its own.

If the new release cannot be fetched, sync warns and tries the old pin, reusing its cached rules when available; the pin stays unchanged. Compatibility and cache-write failures remain errors and also leave the pin unchanged. CI and other unattended runs (`CI` or `GITHUB_ACTIONS` enabled, or `ASTA_WORKSPACE_RESOLVED_SHA` set) build the pin as committed.

A collaborator with a newer CLI can advance the shared pin; if those rules raise the minimum CLI version, other collaborators must upgrade before building. To hold a release and opt out of automatic movement, pin its full commit SHA. Rules declare the oldest CLI they work with (`ASTA_WORKSPACE_MIN_CLI`); an older CLI stops with the install command for a new enough release. The CLI supports managed rules from v0.105.0 on and asks you to move an older pin.

## Devcontainer (`.devcontainer/devcontainer.json`)

Based on `ghcr.io/allenai/asta:latest` — Quarto and [Asta](https://asta.allen.ai) pre-installed. Projects with `paper/` use `ghcr.io/allenai/asta:latest-tex`, which adds TeX Live 2026 (full scheme, pdfLaTeX by default, matching new Overleaf projects), LaTeX Workshop, and its build-on-save/PDF-tab settings. Projects do not need to commit `.vscode/settings.json` for these defaults. The image supplies Remote settings, which override User settings; customize them through Workspace settings (`.vscode/settings.json`). The shared recipe keeps outputs in `build/`. Its PDF default loads before user and project `latexmkrc` files, so a paper can choose another engine or DVI/PostScript output.

- **VS Code locally:** `make dev`, or open folder → Command Palette → **Reopen in Container**. Needs [Docker Desktop](https://www.docker.com/products/docker-desktop/) and the [Dev Containers extension](https://marketplace.visualstudio.com/items?itemName=ms-vscode-remote.remote-containers). For an in-editor preview, choose **Ports → Preview in Editor**.
- **Codespaces in a browser:** green **`<> Code`** button → **Codespaces** tab → **Create codespace on main**, or `gh codespace create --web` from the CLI. Port 4848 forwards automatically. Click **Open in Browser** in the notification, use **Ports → Open in Browser**, or click the forwarded URL printed in the `postAttachCommand` terminal. These open the site in a separate browser tab. Do not enter `localhost:4848` in Simple Browser: in a browser-based codespace, `localhost` does not reach the forwarded port. Private forwarded URLs may also fail inside the editor because its embedded frame cannot complete GitHub sign-in. Use the separate tab for the Codespaces preview; local VS Code keeps the in-editor preview above.

Asta auth: run `asta auth login` in the container terminal (device-code flow: open the printed URL in any browser). The VS Code agent and CLI share that login, and in Codespaces it survives container rebuilds. Alternatively set an `ASTA_TOKEN` env var locally or as a Codespaces secret. To get the recommended-secret prompt, create the codespace through **Code → Codespaces → New with options**; CLI creation does not prompt. `ASTA_TOKEN` overrides the login when set, so unset a stale one before logging in.

## Editing `.qmd` files in VS Code

- **First open:** the Quarto extension may ask whether to configure Lua support for the evidence filter in `_extensions/`. Answer it (either choice); citation and YAML completions don't start until you do. Check the notification bell if you missed it.
- **Citations:** in a `.qmd` file, type `@` or `[@` to pick keys from `references.bib`. Completions work in `.qmd` files and `_quarto.yml`, not plain `.md`.
- **Visual editor:** Command Palette → **Quarto: Edit in Visual Mode**, or Ctrl+Shift+F4 (Cmd+Shift+F4 on macOS) to toggle. It adds **Insert → Citation** and WYSIWYG tables. Add `editor: visual` to a page's front matter to open it in visual mode by default.
- **Simple Browser (local VS Code only):** with `make preview` running, Command Palette → **Simple Browser: Show** → `http://localhost:4848`, or **Ports → Preview in Editor**. In a browser-based codespace use the separate tab described above.

## Getting a LaTeX PDF

| You want… | Path |
|-----------|------|
| A PDF of the Quarto write-up itself (to share, print, or submit), with the `.qmd` staying primary | Run `quarto render index.qmd --to pdf` with a TeX toolchain such as the `-tex` image. Quarto builds this PDF through LaTeX, so the same source can also emit the `.tex` source that preprint servers and venues ask for (command below) without maintaining a separate paper. Run it on demand; keeping this rendering path outside the shared `make` targets and PR preview is deliberate. |
| A separately written LaTeX paper that reuses the project bibliography | Write `paper/main.tex`; its `latexmkrc` locates the shared root `references.bib`. `make paper` builds it (or `make paper PAPER_DIR=<directory>` for another paper). These targets require shared rules from a release containing them; older projects can keep their own targets until upgrading. Every PR preview builds inside the `-tex` image and publishes its PDF and, when the LaTeX changed, a latexdiff PDF of the changes. In VS Code, LaTeX Workshop (in the `-tex` image) builds on save with SyncTeX. |

The managed paper preview preserves the `-tex` image's latexmk defaults. On a
host, it skips the system rc unless `LATEXMKRCSYS` explicitly selects one; user
and project `latexmkrc` files still apply. Set `LATEXMKRCSYS=/etc/latexmkrc` if
your host build needs that file. CI script overrides run offline as the runner
UID/GID without a passwd entry; use local files and already-fetched history.

The first path is one-way: Quarto writes LaTeX, nothing converts LaTeX back to `.qmd`. If the paper needs to diverge from the site (venue template, heavy hand edits), switch to the second path and let `paper/main.tex` become the primary copy.

Keeping that intermediate LaTeX is useful even when you only want a PDF: preprint servers such as arXiv ask for the TeX source rather than the PDF of a LaTeX-produced paper, journals and conferences often do too, and the `.tex` is the starting point if the paper later moves to the second path. For LaTeX source, run `quarto render index.qmd --to latex -M cite-method:natbib`. This writes `_site/index.tex` with citation commands and a `\bibliography{references.bib}` line. Plain `--to latex` uses citeproc and writes formatted citations into the source instead. The generated `.tex` still needs the bibliography and a successful PDF build before it is ready to submit.

## Sync a paper with Overleaf

Pairing the paper with an Overleaf project lets co-authors keep writing there while you and your agent work in this repo. Their edits arrive as a pull request, and the paper merged here goes back to Overleaf, so neither side overwrites the other.

Ask your agent to pair the paper with your Overleaf project. Pairing turns on scheduled sync, so the two stay in step on their own wherever a sync runner can reach the repo, and your agent handles what comes up, coming to you only for what only you can do:

- As the Overleaf project's owner, in its Share menu, invite the account that runs the sync as an Editor, if it isn't one already, and turn off link sharing: anyone who can edit the project can change the repo's paper.
- If the sync runs on your machine, create an Overleaf Git token for it, in Overleaf's account settings under Git integration.
- When your agent shows you a conflict between Overleaf and the repo, decide which text stays.

For the details your agent follows, see the workspace skill's [Overleaf sync setup](https://github.com/allenai/asta-plugins/blob/v0.131.0/plugins/asta-tools/skills/workspace/workflows/overleaf-sync.md).

## Back a claim with supporting evidence

A factual claim can carry the source quote that backs it. Add a keyed entry to
`evidence.yml` (verbatim `quote`, a `cite` key from `references.bib`, an optional
`locator` like `p. 4`/`sec. 3.2`/`abstract`), then mark the claim in the `.qmd`:
`[90 tasks]{.ev key="naturebench-count"}`. The claim gets a subtle dotted
underline; hovering it shows the quote and a body-style citation, and the same
popover appears on the `what-changed` diff so a reviewer can check the backing.
Full reference (available after the first render or `make workspace-assets`): [`_extensions/evidence/README.md`](_extensions/evidence/README.md).

## Site appearance

Workspace sites use the Asta palette and components from
[`allenai/design`](https://github.com/allenai/design/tree/main/asta). Light mode
pairs cream with dark-teal text; dark mode pairs extra-dark teal with cream.
Both modes keep the same Manrope typography and layout. The site starts in dark mode regardless of the
reader's system setting, and remembers a light mode chosen with the theme toggle. Section
headings remain visible while reading long sections.

Use Quarto 1.7.29 or newer for this theme's dark-default behavior and persistent
toggle, matching the version in the workspace container.

`asta workspace sync` adopts the theme for an existing site only when
`format.html.theme` is still the scaffold's `cosmo` and the selected source
contains the theme assets and the project Makefile includes the managed
`.asta/cache/workspace.mk` rules. Standalone Makefiles keep their current theme;
migrate to `Makefile.managed` before adopting it. An older pin keeps its current appearance; upgrade
the ref in `.github/workflows/docs.yml` when ready. `make workspace-assets`
fetches the theme and evidence extension together. Offline rendering needs a
complete cached copy of both referenced extensions.

Sync preserves existing HTML stylesheets after Asta's stylesheet and warns with
their names on adoption. Review any hard-coded text, link, and background colors
in those files in both dark and light modes; use theme-aware colors such as
`var(--bs-body-color)` and `var(--bs-body-bg)` where appropriate. A project with
its own theme and no Asta asset references fetches only the evidence extension.
Manrope and Roboto Mono are bundled with the theme, including their licenses,
so cached sites load their fonts offline without contacting another host.
Asset detection scans root `_quarto*.yml` files, including profiles. If a theme
reference lives only in page front matter, `_metadata.yml`, or another included
YAML file, also reference its stylesheet in the root HTML configuration so
`make workspace-assets` fetches it.

To use another theme, set `format.html.theme` to your choice and remove
`_extensions/asta-theme/asta.css` from `format.html.css` and `asta-head.html`
from `format.html.include-in-header` to replace the shared typography and heading behavior. Sync preserves your theme
and other formats. To customize the Asta theme itself, commit a copy of
`_extensions/asta-theme`; asset refreshes preserve committed directories and
development symlinks. Projects with local `workspace.mk` rules control their
own migration.

## Edit without preview

Edit `.qmd` files on GitHub directly or in any editor.

## Make targets

| target | does |
|---|---|
| `make preview` | live preview on port 4848 |
| `make render` | build to `_site/` |
| `make check` | run the same quality gates CI runs (render + warning validation, plus the evidence gate when `ASTA_EVIDENCE_SOURCES` is set) |
| `make clean` | wipe Quarto build artifacts |
| `make paper` | compile a separate LaTeX source paper using its latexmkrc |
| `make paper-clean` | clean that paper's build outputs |
| `make workspace-assets` | refresh the evidence extension and Asta theme at the managed ref selected in `docs.yml`; standalone rules default to the newest release tag |
| `make update-workspace` | refresh managed rules and helpers at the selected ref; available with `Makefile.managed` |
| `make dev` | open VS Code attached to devcontainer |
| `make deployed-url` | print deployed URL (needs auto-deploy below) |

Paper builds select `main.tex`, otherwise the single top-level `.tex` file with an uncommented `\documentclass`. If several files declare classes, including `subfiles` or `standalone` children, name the intended root `main.tex` to resolve the ambiguity. The selector recognizes declarations rather than evaluating TeX macros; ambiguous papers warn and skip. A single standalone document remains supported.

The fallback used by `make paper` and `make paper-clean` requires Python 3, included in both workspace images. On a host without Python, use `main.tex` or install Python before invoking those targets for a differently named root. Paper diffs flatten the base source and compile the combined document with the current paper's inputs and Overleaf isolation; they do not rebuild the base PDF independently.

For the optional `Makefile.managed` entry point, set `ASTA_WORKSPACE_LOCAL_GOALS` before the shared scaffold to list project-only targets that need no managed rules or Asta CLI. Mixed commands that also name a shared target still load the rules; a project-owned `workspace.mk` always takes precedence. That file replaces the managed rules completely, so retain the targets your project uses, including `dev` and `clean`.

Managed rules stay cached until the version selected in `docs.yml` changes or you run `make update-workspace`. With a moving channel such as `@latest`, refresh before comparing a local build with CI, which uses the workflow's current revision. Pin a release tag or commit in `docs.yml` if both must stay on a fixed version.

For a site in a subfolder, keep the single `docs.yml` at the Git repository root
and set its `with.site-dir` to the site's relative path, using matching letter
case. Use block mappings with exactly one workspace job calling
`allenai/asta-plugins/.github/workflows/workspace-quarto-site.yml@<ref>` (or a fork
named `asta-plugins`). Write the literal `uses:` source on one line. The job's
`site-dir` is decoded as a YAML scalar, including quotes, escapes and aliases;
expressions are not evaluated. Unrelated jobs and inputs are ignored. An
applicable root takes precedence over an existing local `docs.yml`. YAML
`<<:` merge keys are not expanded: write the job's literal `uses` source and
its `with.site-dir` input directly, or use aliases for the site input, input
mapping or whole job. An
unrelated root workflow, including a symlinked root path, leaves the site's own
workflow as the fallback. Selected workflow paths must not contain symlinks.
An absent root workflow also permits the local fallback; other read errors and
non-UTF-8 content report errors. A malformed root permits fallback only when its
complete parsed prefix proves it unrelated, including resolved aliases and job
context. If parsing stops before the end of the file or selection is uncertain,
fix the reported root YAML error before syncing or moving a pin.
Discovery stops at the nearest `.git` directory or file, including submodules;
Git environment overrides such as `GIT_DIR` and `GIT_WORK_TREE` are unsupported.

The managed Makefile watches local and root workflow candidates. For subfolder
sites with a root workflow candidate, it checks selection offline before starting
the build, even when a local workflow also exists; recursive makes reuse that
check. `asta workspace sync --check-selection`
validates the workflow without fetching, changing cached rules or moving pins.
CLI 0.105.0 supports managed rules with a local workflow and project scripts;
subfolder sites with root workflow candidates require the root-workflow
discovery and `--check-selection` support introduced together after CLI 0.125.0.
Install a CLI release containing this support, or install an unreleased build
from an asta-plugins Git ref containing it with
`uv tool install --force git+https://github.com/allenai/asta-plugins.git@<ref>`.
An older workflow ref does not imply that its CLI supports root discovery.
The Makefile checks for the flag and reports installation guidance if it is
unavailable. Missing or
unrelated workflows fail even with cached rules; project-only goals and a local
`workspace.mk` bypass managed rules. If the workflow changes during a full sync,
its cached rules and manifest are discarded; fix any reported workflow error
and run sync again.

To adopt managed scripts with `Makefile.managed`, first run `asta workspace sync --refresh --require-scripts`. Only after it succeeds, delete the unmodified `scripts/quarto-check.sh` and `scripts/wait-for-preview.sh` copies and run `make check`. The check verifies every script required by the selected rules: older managed refs require the two shell scripts, while refs with `workspace-viewers` also require the discovery and viewer helpers. Check `asta workspace sync --help` for the option; keep project copies until your CLI supports it. Older plugin refs may still require project scripts even with a newer CLI. If an older CLI has not cached the viewer scripts, local generation warns and skips; keep existing viewer pages until the viewer-capable ref passes the preflight.

Keep any customized script in `scripts/`, which always takes precedence. CI warns when a project copy differs from the workflow's version. To eject one script, copy its cached version into `scripts/`; `what-changed.py` loads `diff-engine.py` from its own folder, so eject both. To eject shared rules, copy `workspace.mk` from your selected asta-plugins version into the project root and copy the selected version's `quarto-check.sh`, `wait-for-preview.sh`, `paper-discovery.py` and `paper-viewer.py` into `scripts/` too. Ejected rules alone do not locate the versioned script cache. The standalone full `Makefile` continues to use project scripts without the CLI.

Sync retains old script and archive generations because running builds may still use them. After stopping local builds, delete `.asta/cache/` to reclaim space; the next sync needs network access to fetch it again.

## Auto-deploy (`.github/workflows/docs.yml`)

Every push to `main` and every PR triggers CI checks + deploy. Main: `https://<owner>.github.io/<repo>/`. PRs get a preview URL via bot comment; when a PR changes the asta-plugins ref in `docs.yml`, that comment also shows the old and new versions and links the new release. To rebuild the live site on demand, run the workflow manually on `main` (`gh workflow run docs.yml --ref main`).

### Upgrading asta-plugins

`docs.yml` pins the shared workflow to an asta-plugins release (`make set-version` keeps it in step with the plugin), so every commit records the tooling that built it. Pick one upgrade policy:

- **Pinned, moved forward by whoever edits the ref** (default). A person or agent bumps the ref in a PR; the preview comment shows the change, and merging it redeploys the site.
- **Pinned plus a Dependabot config**, for projects only people work on. Add a `.github/dependabot.yml` with a weekly `github-actions` update; Dependabot then opens a PR per release. A person must merge it: GitHub never lets the workflow token merge or auto-merge a PR that edits a workflow file, and every bump edits `docs.yml`.
- **`@latest`**, for throwaway projects. No upkeep, but rebuilding an old commit uses today's tooling, and the live site picks up a new release only at the next push or a manual redeploy.

`docs.yml` is a thin stub: the build/deploy/preview machinery is a shared [reusable workflow](https://github.com/allenai/asta-plugins/blob/v0.131.0/.github/workflows/workspace-quarto-site.yml) maintained centrally, so fixes flow to this repo without re-copying; see **Upgrading asta-plugins** above for how the pinned ref moves.

The PR's “What changed” page is generated by `asta workspace what-changed`, installed at the reusable workflow's ref, in the read-only build job; it compares the deployed main site with the PR's rendered `_site/`. The write-enabled deploy job only publishes its output. A project `scripts/what-changed.py` is not used. If generation fails, the step warns and the preview still publishes without the page; a project's own `what-changed.html` is replaced, with a warning.

### Local comparisons

Run `asta workspace what-changed [ref]`, for example a tag marking the version you last read; without a ref it compares with the default branch. Git 2.30 or newer is required and checked before checkout. The command renders `<ref>` and a private working-tree copy with `make render`, only the changed pages when it can, taking the theme from the running preview's `_site/` or, without one, from the home page rendered alongside, and compares them with the comparator bundled with the CLI. Use `--project <directory>` for a workspace in a repository subdirectory; both renders use Git's relative project prefix.

The page is written to `.asta/cache/what-changed/what-changed.html`, a command-owned rendered-site copy so links resolve, replaced on each successful comparison. When a live `_site/` exists, the command also links it to the snapshot (`_site/what-changed-snapshot`) and writes a redirect at `_site/what-changed.html`, replacing any project page of that name until the next render. A failed comparison preserves the previous page.

#### Reading a changed page

Each changed page, slide deck and paper has one header, kept at the top of the window while its section scrolls by: the page's title (linking to it), its file, and one control. The control has the same views for every page and deck, the three diffs first (Source where there is one, Changes marked, Before / after) and then Clean, the one view that is no diff, with Changes marked pressed on load:

- **Source**: the page's own `.qmd`, `.md` or `.ipynb` at both commits, old line above new, for reading each edit as it was written: its Markdown, citation keys, a cell's code and options, a link's address.
- **Changes marked** (the default): the page with what changed marked.
- **Before / after**: the old and new page side by side, each framed thin red or green.
- **Clean**: the new version as readers will see it, with no marks. Clean and Before / after show each version as published, not rebuilt from the marks (an author's own `<ins>` and `<del>` stay as written), at the cost of carrying both versions in the page.

A paper's header holds Changes marked and Clean (the two PDFs) and the button that gives the paper the whole window. A page or deck whose rendered content is unchanged but whose source changed (a comment, a code-chunk option such as `#| warning: false`, front matter the page doesn't print) is kept: the overview and its header each say "only its source changed" as a plain detail (after the file in the header, like the other pages' counts in the overview), never as a tag, and its Source view shows the change. A source change counts by the rule of `git diff --ignore-blank-lines --ignore-space-at-eol`: not when the two differ only in blank lines or in whitespace at the ends of lines; any other spacing counts, inside a line or in indentation, since in code it can matter. A page made by script (an interactive or Plotly page) is kept the same way: its Source view, and its rendered side only as the card that links to the page; its scripts are never carried. Source is offered by `asta workspace what-changed <ref>`, which has the project's files at both commits; a comparison of two built sites has them only when `--before-source` and `--after-source` name them.

#### Render inputs and trust

Use a trusted ref: its Makefile and render-time code execute locally, and checkout can run Git hooks or LFS filters. `make render` must finish its build in the foreground; background services must detach their output streams. The baseline contains committed files; submodules are not initialized. Ignored inputs such as data, `_freeze/`, `.env` or `.asta/cache/` are absent unless `make render` prepares them. Missing inputs produce build diagnostics.

The working-tree copy contains repository-wide tracked files with local edits, staged additions/deletions, untracked files that are not ignored, and synced `.asta/cache/` rules. Keeping repository-wide inputs supports Makefiles that reference sibling directories; the command prints the candidate file count before copying. Other ignored files (virtualenvs, data, outputs, logs), untracked `.env` / `.env.*`, and this project's `_site/`, `.quarto/` and previous comparisons stay out. Copying large Git-visible inputs still costs time and temporary disk space.

Both renders run in temporary linked worktrees with independent indexes, so scripts using `git rev-parse --git-common-dir` can find the main checkout's `.venv` without copying it. The copy preserves index file entries, not every index flag: `git add -N` (intent-to-add) paths retain working contents but appear as staged empty blobs. Fully stage or unstage these paths before comparing if your build relies on staging status. Keep source files stable while copying. Symlinked inputs and absolute output paths may remain shared; custom builds must write within their private copy. Live preview can stay open.

The bundled diff script needs only Python's standard library. Custom scripts run with the interpreter running `asta`, which must provide additional dependencies; inline script metadata is not installed automatically. The PR preview continues to use its build environment's `python3`.

#### Preview and cleanup

Run `asta workspace preview --what-changed` to serve the cached site on port 4849, forwarded alongside live preview's port 4848. It prints the localhost or Codespaces URL. Local forwards may use another host port; use the URL shown by your container tools. If another project's preview already holds port 4849, the command serves this project's page on a free port and prints its address. Later comparisons appear without restarting the server. A request during directory replacement may need a reload.

Publish comparisons sequentially. The cache stays private to the command's user; run its preview as the same user. Host checks accept the configured Codespaces hostname and localhost/IPv4 loopback, including proxies that rewrite Host to localhost. Live Codespaces proxy behavior has not been verified. The server checks request containment and disables directory listings, but accepts the same-user symlink-swap race: a process able to replace private cache files already has your access.

Cleanup removes only the two temporary worktrees, without pruning others. Failed removal preserves the checkout and registration and prints the affected path. Resolve the cause (for a lock, run `git worktree unlock <worktree-path>`), then `git worktree remove --force <worktree-path>` and remove its empty parent directory. If removing an older published cache fails, the command warns but still publishes the new page. After stopping comparisons, remove `.asta/cache/.what-changed-*.previous` to reclaim those copies.

### Managed paper viewers

Paper previews keep compiling past LaTeX errors, as Overleaf does. A produced PDF passes the paper check, with error and citation-warning counts and a log link in the PR comment and beside the PDF. A failed default-branch build retains the last published PDF and its matching bibliography, with a link explaining the latest failure. The live example uses strict mode (`ASTA_PAPER_STRICT=1`, or the reusable workflow's `paper-strict: true`) to fail on errors or citation problems. Local `make paper` also keeps compiling; use `make paper PAPER_LATEXMK_FLAGS=-halt-on-error` for strict local compilation.

Citation-warning counts reflect diagnostic lines from the current LaTeX and bibliography logs, not distinct missing references. The undefined-citations summary counts only when no specific diagnostic is available. The published log includes bibliography diagnostics too. Rebuilds clear generated bibliographies and their logs before compiling; the arXiv `.bbl` download is offered only after a successful current compilation without citation or bibliography warnings.

Build diagnostics (`main.log` and failure-note excerpts) are published with the site and share its visibility. Logs can contain included source text and filesystem paths; the preview script removes the workspace-root prefix from `main.log`, but does not redact arbitrary source content. Keep sensitive content out of papers published on a public site.

For each discovered LaTeX paper, the shared preview generates `<paper-dir>/html/index.qmd` before `make check`. The page is one bar over the paper's PDF, which runs to the window's bottom: the paper's name, its source file, and whether it's paired with Overleaf. ⤢ hides the site's sidebar and header to give the paper the whole window; Esc brings them back. In a pull request's preview the page opens on the latexdiff PDF, with that pull request's changes marked, and a switch to the clean paper; What changed shows a changed paper in the same viewer. Keep the LaTeX source and bibliography committed, and ignore only the generated page, for example `/paper/html/index.qmd` in `.gitignore`. Viewer scripts are managed; copy them into `scripts/` only to customize or eject them.

A paired paper's page links its Overleaf project as "Open it in Overleaf (for its collaborators)": the project opens only for those it's shared with, so the link grants nothing. To give other readers a way to it, such as a share link, name the link for the paper's folder in `_quarto.yml`; the page then links that instead, as "Open it in Overleaf":

```yaml
overleaf-links:
  paper: https://www.overleaf.com/read/…
```

What a named link grants is set in Overleaf's sharing, and the page doesn't describe it. Anyone who can read the site can follow it.

Add the viewer path to `project.render` if your `_quarto.yml` uses an explicit render list, and link it from your navbar or write-up. Automatic render discovery includes it without a list. Managed `make preview`, `make render` and `make check` generate the same missing viewer pages locally through `workspace-viewers`, so explicit render lists work without committed viewer sources. The PDFs are still built by CI; for local paper compilation and viewing, use LaTeX Workshop. Run `asta workspace sync --refresh --require-scripts` before adopting this behavior; keep custom or existing viewer pages until your installed CLI and selected ref provide the viewer scripts.

Paper artifacts are built after `make check`. The viewer adds the PDF link and embed in the browser only after checking that the PDF exists, leaving ordinary render-time link checks free of premature links. Completed-artifact checks belong in `artifact-command`; they should verify the expected paper files there. Viewing the link and embedded PDF requires JavaScript.

Uncommitted generated pages refresh on each build and are removed when their paper disappears only while their content matches the recorded hash. Edited pages and older generated pages without a hash are preserved with a warning. Update explicit render lists and navbar links when moving or removing a paper. To customize or eject a viewer, remove its ignore rule and commit your own `<paper-dir>/html/index.qmd` (or `index.md`/`index.html`). Committed pages, unmarked pages and symlinks are left untouched. Local generation warns and skips when Python is unavailable; set `PYTHON` to select another interpreter. Restart `make preview` after adding or moving a paper so its viewer is generated.

CI generates viewers once using the called workflow revision and committed script overrides. It sets `ASTA_WORKSPACE_VIEWERS=0` for `make check` so locally cached helpers cannot replace those pages.

A committed `scripts/paper-viewer.py` overrides the generator. Overrides are selected per script, so you can customize discovery alone. A custom `scripts/paper-discovery.py` must output a JSON object with a `papers` array of relative directory strings, such as `{"papers": ["paper"]}`; keep that contract compatible with the viewer selected by the project. The generator validates the whole list before creating pages. This supports separately written LaTeX papers; Quarto-to-PDF stays an on-demand render of the `.qmd` source.

CI runs `make check` — the identical command you can run locally before pushing, so a local pass predicts the CI result. New quality gates belong in the `check` target (or a prerequisite target), not in workflow files, so local and CI can't drift.

With managed rules, `make check` can also check `evidence.yml` quotes against local source text. Set `ASTA_EVIDENCE_SOURCES` in the Makefile or on the command line to directories of `<cite>.txt` or `<corpus_id>.txt` files (`.md` also works), or to an Asta PaperStore JSON such as a theory run's `theory/paperstore.json`. A quote that is not word for word in its source fails the check; matching ignores ligatures, typographic quotes and dashes, soft hyphens and whitespace, and tries a hyphen at a line break in the source both joined and kept. Found quotes get a receipt (source SHA-256, match offset and the hyphen form that matched) in `evidence-check.json`. Entries without local source text are listed as not checked and never fail. An `.ev` span that states a number its quote does not gets a warning only. Unset, the gate does nothing.

Projects can set `artifact-command: make preview-artifact-check` under the reusable workflow's `with:` inputs to validate or extend the completed `_site/` (including paper previews and What changed). It runs with read-only permissions before upload and deployment; a failure prevents publication. Leave it unset to keep the usual behavior of publishing the Quarto site even when a paper fails.

The workflow fetches its paper scripts (`paper-discovery.py`, `paper-preview.sh`) from `asta-plugins` at the selected workflow revision, so projects need not commit them. To customize one, commit your copy at `scripts/<name>`; a committed copy always wins. That copy becomes project-owned: upstream fixes no longer reach it automatically, and you must keep its arguments, output schema and exit codes compatible with the selected workflow.

Treat project script overrides as executable code, just like the project's Makefile. They run only in the build job, which grants `contents: read`, has no Pages/OIDC permissions and does not declare or reference secrets. The build is skipped for privileged `pull_request_target` and `workflow_run` events. Deployment uses a separate job with write access and never executes these scripts; call this workflow from `push` or `pull_request` and do not pass secrets to the build.

The workspace devcontainer uses `exec asta workspace preview` for attach startup (CLI/image 0.107.0 or newer). Before adopting that hook, select an image containing CLI 0.107.0 or newer. The default `:latest` and `:latest-tex` tags provide it. In Codespaces, run **Codespaces: Rebuild Container** from the Command Palette; locally run **Dev Containers: Rebuild Container**. Rebuilding an older pinned image alone does not upgrade it. Keep the normal skills install command; customize startup by editing `postAttachCommand`, or keep your existing hook when staying on an older image.

## Slide decks

Keep each talk in its own `<deck-dir>/slides.qmd`, declaring
`format: asta-slides-revealjs`. Deck folders can be nested; `make render` and
`make check` build them alongside the website. When `project.render` or the
sidebar has an explicit page list, add the deck to that list; the standard
`contents: auto` sidebar includes it by title. Each publishes as
`<deck-dir>/slides.html` in the site and the PR preview. What changed compares
the rendered slides and links changes to their slide anchors.

The extension and the example talk are in the workspace assets and example,
respectively. Its [extension guide](_extensions/asta-slides/README.md) explains
sections, optional dimming builds, SCSS variables, scripts/plugins, independent
opt-outs, ejection and standalone sharing. Its fonts and math are embedded by
default. Verify the actual claude.ai HTML artifact before claiming compatibility
with that host; an offline browser check alone does not verify its sandbox.
