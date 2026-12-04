# Workflow: local

Run AutoDiscovery on the user's own machine via the `auto-discovery` CLI, which the `asta-autodiscovery` package installs. No Asta authentication or credits are required — experiments execute locally and results are stored locally.

## Installation

Install (or upgrade) the local CLI with `uv`:

```bash
uv tool install --upgrade asta-autodiscovery
```

**Prerequisites:** Python 3.12+ and [uv package manager](https://docs.astral.sh/uv/).

Without uv, install with pip in a virtual environment:

```bash
python -m venv .venv
.venv/bin/python -m pip install --upgrade asta-autodiscovery
```

pip does not put `auto-discovery` on your `PATH`. Run it as `.venv/bin/auto-discovery` (`.venv\Scripts\auto-discovery` on Windows) in the commands below.

Verify the install:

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

The CLI requires, at a minimum, the following information:

- A name for the run (`--name`)
- One or more datasets (`<path> ...`)
- An overall description (`--description` or a `--dataset_description` for each dataset)
- A high-level guidance to steer exploration (`--intent`)
- Experiment parameters (`--n_experiments`, `--n_threads`)
- An output directory (`--out_dir`)
- A model (`--model`, see Credentials)

For example, from the root of this repository:

```bash
auto-discovery --name "example" \
  --description "Synthetic data: 40 rows with a group label, three numeric inputs (x1, x2, x3) and a numeric outcome (y)." \
  --intent "Which columns are related to y?" \
  --model openai/gpt-6-luna --n_experiments 2 \
  --out_dir /tmp/autodiscovery-example \
  plugins/asta-tools/skills/autodiscovery/assets/example.csv
```

When helping the user build configuration:

1. Ask about their research goal.
2. Inspect their datasets (`head -5 file.csv`, check JSON structure, etc.) to understand columns, units, and size.
3. Propose a dataset description and prompt them to add context about the dataset's origin and motivation
3. Suggest < 10 experiments for a trial run, more for an in-depth analysis

### Credentials
Model names need a provider prefix (`openai/`, `anthropic/`, `vertex_ai/`). `--model` is required; `--belief_model` and `--vision_model` follow it when not given.

If the user has an `OPENAI_API_KEY` environment variable set, use GPT-6 Luna (about 6 to 8 minutes and $0.10 per experiment):
```
--model openai/gpt-6-luna
--belief_model openai/gpt-6-luna
--vision_model openai/gpt-6-luna
```

If the user has an `ANTHROPIC_API_KEY` environment variable set, use Claude Opus 5 (about 10 to 15 minutes and $2 per experiment).
```
--model anthropic/claude-opus-5
--belief_model anthropic/claude-opus-5
--vision_model anthropic/claude-opus-5
```
Leave `--dedupe` off with an Anthropic key only: it needs `--embedding_model`, and Anthropic has no embedding models.

If the user wishes to use Gemini-family models, prompt them to create a service account key using [these instructions](https://docs.cloud.google.com/iam/docs/keys-create-delete),
and save it to a local file. Then set these environment variables:
```
export GOOGLE_APPLICATION_CREDENTIALS=<path-to-key-file>
export VERTEXAI_PROJECT=<user's project-id>
export VERTEXAI_LOCATION=global
```

### Known behaviours

- A run whose model calls all fail (a missing or invalid key, no quota) does not stop on its own; it retries indefinitely and writes a large log. Watch the first few minutes of a new run and stop it if every call errors.
- A model's safety filter can stop a response partway through. AutoDiscovery does not retry and records no experiment, so a run can end almost immediately with exit status 0 and no experiments. If a run ends with "No new experiment generated", search the log for `content_filter`. We have seen this with `anthropic/claude-opus-5-5` on infectious disease data, where `anthropic/claude-opus-5` ran the same data to the end. This is why Opus 5 is the one recommended above.

## Result Summarization
Results are in `<out_dir>/mcts_nodes.json`, with an HTML report at `<out_dir>/report/index.html`. In local results the `is_surprising` flag is named `surprising`.

See `assets/interpreting-results.md` for instructions on how to report a result back to the uesr
