---
name: build-pathway
description: This skill should be used when the user wants to "build a pathway", "build a causal graph", "run biopathways", "find the pathway from these genes to", "connect my DEG hits to", "which mechanisms link these genes to a phenotype", or has a gene list or an omics result (differential expression, screen hits, proteomics, GWAS/eQTL) and wants a literature-grounded causal pathway graph from those genes to a target process. Also for checking on, editing, or opening a Biopathways job.
allowed-tools: Bash(asta biopathways *) Bash(asta auth status) Bash(asta auth login) Read(*) Write(*.json) Write(*.py) Bash(python *) Bash(python3 *) Bash(uv run *)
---

# Build a pathway

Biopathways builds a **causal pathway graph** from the literature: starting at a set of input genes, it searches papers, records cited claims, resolves conflicting evidence and links the inputs to a target process. The finished graph opens in the **Causal UI**.

A build runs for **hours** on a **small shared queue**, and even a small build spends tens of dollars of LLM budget. So the job here is to help the researcher write one good request, check it, get an explicit yes, and then watch it.

All builder calls go through `asta biopathways` (run `asta biopathways --help`). Auth is `asta auth login`.

**Ask questions in plain conversation**, one short message at a time. Don't use structured question tools or forms.

## Step 0 — From data to a gene list (the usual case)

Researchers usually bring **data, not a gene list**: a differential-expression table, screen hits, proteomics, a GWAS or eQTL set. If the researcher names genes directly, skip to Step 1.

1. **Find the file.** Use the path the researcher gives, or the file they attached to the conversation. Read its header and a few rows before anything else.
2. **Select genes with them.** Propose a rule that fits the data (for example adjusted p < 0.05 and |log2FC| > 1, ranked by significance), show how many genes it keeps and the top of the list, and agree on it.
   - Propose **at most 50 genes** by default, and say why you cut there: longer lists take longer, cost more and leave more genes unconnected. If the researcher wants more, use more. There is no hard cap.
3. **Convert ids to gene symbols** (HGNC for human). The builder matches names exactly against a GENCODE reference, so Ensembl ids, probe ids or aliases won't connect. Say which ids didn't map.
4. **Save the selection as a script** (`select_genes.py` next to the data) that reads the file and writes `genes.txt`, so the selection can be rerun and checked. Record the rule in one line; it goes into the request (Step 2).

Tell the researcher plainly:
- **Only gene symbols and the biological context leave their machine.** The dataset itself is not sent to the builder.
- **Direction barely steers the graph.** Up- or down-regulation doesn't change which evidence the build looks for. Inputs are sent with the builder's default operating point (`slope` 1, `intercept` 0).
- **Some inputs may end up unconnected**, especially weak hits. The result step lists them.

## Step 1 — Intake

In plain conversation, settle:
- **The biology, in the researcher's words:** the target process or phenotype, the disease context, and anything about which evidence to prefer (for example "weight human evidence over rodent").
- **Which builder** (`asta biopathways builders`):
  - **`pathway_agent`**: an agent drives the build from a free-text instruction. Prefer it when the researcher's question has nuance worth stating in words.
  - **`bfs`**: a fixed, predictable pipeline from the structured fields alone, with `max_depth` as a hard cap. Prefer it for a quick, plain build.
- **Seed papers (optional):** PDFs the researcher wants the build to read. Upload them with `asta biopathways upload <pdf>...` and keep the upload ids. Only uploaded PDFs can be seeds.

## Step 2 — Draft `request.json`

Run `asta biopathways schema <builder>` and draft the request from what it returns. **Never invent `config_override` keys**: use only keys that appear in that schema.

```json
{
  "builder": "pathway_agent",
  "title": "L4 IT AD DEGs to excitotoxicity",
  "inputs": ["GRIN2B", "CAMK2A", "SLC17A7"],
  "target": "excitotoxicity",
  "disease_context": "Alzheimer's disease",
  "max_depth": 3,
  "config_override": {
    "instruction": "...",
    "evidence_guidance": "Prefer human studies; use rodent evidence only where no human evidence exists.",
    "seed_papers": [{"upload_id": "..."}]
  }
}
```

- **Always set `builder`.** Without it the server runs `bfs`.
- `inputs` is a list of gene symbols (from `genes.txt` when you did Step 0).
- **For `pathway_agent`, `instruction` is required** and takes precedence over `inputs`, `target` and `disease_context`. Write it as the complete query: restate the inputs, the target and the disease context, and add the researcher's question in their own words plus one line on how the genes were selected.
- Put evidence preferences in `evidence_guidance`, in the researcher's words.
- Leave every other field at its default unless the researcher asks.

Save it as `request.json` where the researcher can read it.

## Step 3 — Validate, then confirm

1. `asta biopathways validate request.json`. Fix every error. Treat warnings about unrecognized fields as errors too: those fields would be silently ignored.
2. **Show the researcher the request** and say plainly that the build takes hours, waits in a shared queue, and spends real LLM budget. For scale: a 5-gene `bfs` build at `max_depth` 1 took about 3 hours and about $50, and larger lists and depths cost more. Then ask for a clear yes.
3. **Submit only after that yes:** `asta biopathways submit request.json`. It prints the job `id` and its `viewer_url`. Give both to the researcher right away. The job id is all anyone needs to check on it later.

Never submit variants or retries without asking: each one takes a queue slot for hours.

## Step 4 — Track

While the researcher is around, wait in the foreground:

```bash
asta biopathways status <job-id> --wait
```

It returns when the job ends, or after `--max-wait` seconds (default 480), with the current `status` and `progress` (the phase, its step out of the total, and a message). If `status` is still `queued` or `running`, give a one-line update in the researcher's terms and run it again. **Never start a background process to watch the job.**

If the researcher is leaving, or the build will clearly outlast the session, stop waiting and give them the job id and the command to check back. The job keeps running on the server either way.

To stop a job (owner only), run `asta biopathways cancel <job-id>`, and only when the researcher asks.

## Step 5 — Hand off

When `status` is `completed` (or `failed`):

```bash
asta biopathways result <job-id> -o <job-id>.json
asta biopathways cost <job-id>
```

`result` writes the graph and prints a summary. Report:
- **The Causal UI link** (`viewer_url`). That's where the graph is viewed, edited and explored.
- **The size** (nodes, edges) and **the cost** (`total_cost_usd`).
- **The inputs that never connected** (`unconnected_inputs`) and any **requested inputs missing from the graph** (`inputs_not_in_graph`). Suggest why: weak hits, aliases, or genes with little literature on this target.
- If `partial` is true, the job failed and this is the graph it salvaged. Say so, and include the job's `error` from `status`.

Then offer next steps:
- **Edit:** `asta biopathways edit <job-id> "<instruction>"` starts a new job that applies the instruction to this graph. The original stays as it is. It queues and takes time like a build, so confirm first.
- **Theorize** over the graph in the Causal UI, or with the `generate-theories` skill.

## Other commands

- `asta biopathways list [--status completed] [--format text]` lists jobs you can read.
- `asta biopathways open <job-id>` prints the Causal UI link.
