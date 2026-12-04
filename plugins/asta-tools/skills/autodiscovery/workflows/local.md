# Workflow: local

Run AutoDiscovery on the user's own machine via the `auto-discovery` CLI, which the `asta-autodiscovery` package installs. No Asta authentication or credits are required — experiments execute locally and results are stored locally.

## Installation

Install (or upgrade) the local CLI with `uv`:

```bash
uv tool install --upgrade asta-autodiscovery
```

**Prerequisites:** Python 3.12+ and [uv](https://docs.astral.sh/uv/). Works on macOS, Linux and Windows.

No uv? Use `python -m pip install --upgrade asta-autodiscovery` in a virtual environment.

Check the version is 2.0.1 or later:

```bash
auto-discovery --version
```

If the command is not on PATH after install, remind the user to run `uv tool update-shell` (or open a new shell) so `~/.local/bin` is picked up.

## Discovering available commands

The CLI is distributed independently of this skill. Before answering questions about what it can do, run:

```bash
auto-discovery --help
```

Use the help output as the source of truth for available subcommands, flags, and arguments. Do not assume the local CLI mirrors the hosted `asta autodiscovery` surface — they may diverge.

## Configuring a run

Required:

- One or more datasets (`<path> ...`)
- A model (`--model`, see Credentials)
- The number of experiments (`--n_experiments`)
- An output directory (`--out_dir`). Use a new one for each run.

Always set these too, since they steer the run:

- A name (`--name`)
- A description of the data (`--description`, or a `--dataset_description` for each dataset)
- What to explore (`--intent`)

Send the output to a log file so the run can be watched and searched:

```bash
auto-discovery --name "plant growth" \
  --description "120 plants: fertilizer (g), water (ml), site and height (cm)." \
  --intent "Do fertilizer and water affect height?" \
  --model openai/gpt-6-luna --n_experiments 5 \
  --out_dir runs/plant-growth data/plants.csv > runs/plant-growth.log 2>&1
```

When helping the user build configuration:

1. Ask about their research goal.
2. Inspect their datasets (`head -5 file.csv`, check JSON structure, etc.) to understand columns, units, and size.
3. Propose a dataset description and prompt them to add context about the dataset's origin and motivation
4. Suggest < 10 experiments for a trial run, more for an in-depth analysis

### Credentials
`--model` is required and needs a provider prefix (`openai/`, `anthropic/`, `vertex_ai/`).

If the user has an `OPENAI_API_KEY` environment variable set, use GPT-6 Luna (about 6 to 8 minutes and $0.10 per experiment):
```
--model openai/gpt-6-luna
```

If the user has an `ANTHROPIC_API_KEY` environment variable set, use Claude Opus 5 (about 10 to 15 minutes and $2 per experiment).
```
--model anthropic/claude-opus-5
```
Leave `--dedupe` off with an Anthropic key only: its embeddings use an OpenAI model.

If the user wishes to use Gemini-family models (`--model vertex_ai/gemini-3.8-flash`), prompt them to create a service account key using [these instructions](https://docs.cloud.google.com/iam/docs/keys-create-delete),
and save it to a local file. Then set these environment variables:
```
export GOOGLE_APPLICATION_CREDENTIALS=<path-to-key-file>
export VERTEXAI_PROJECT=<user's project-id>
export VERTEXAI_LOCATION=global
```

### Known behaviours

- A run whose model calls all fail (a missing or invalid key, no quota) does not stop on its own; it retries indefinitely and writes a large log. Watch the first few minutes of a new run and stop it if every call errors.
- A model's safety filter can stop a response partway through. AutoDiscovery does not retry and records no experiment, so a run can end almost immediately with exit status 0 and no experiments. If a run ends with "No new experiment generated", search the log for `content_filter`. We have seen this with `anthropic/claude-opus-5-5` on infectious disease data, where `anthropic/claude-opus-5` ran the same data to the end. This is why Opus 5 is the one recommended above.
- `[CodeExecutor] Success: False` in the log is a failed attempt, not a failed experiment. The model sees the error and tries again.

## Result Summarization
The run writes to `--out_dir`:

- `mcts_nodes.csv`: one row per experiment.
- `mcts_nodes.json`: the same experiments with code and output, plus a first entry for loading the data that is not an experiment.
- `report/index.html`: a report the user can open in a browser.

See `assets/interpreting-results.md` for instructions on how to report a result back to the user
