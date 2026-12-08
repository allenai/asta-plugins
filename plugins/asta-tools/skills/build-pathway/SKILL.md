---
name: build-pathway
description: This skill should be used when the user wants to "build a pathway", "build a causal graph", "run Asta Pathways", "run pathways", "find the pathway from these genes to", "connect my DEG hits to", "which mechanisms link these genes to a phenotype", or has a gene list or an omics result (differential expression, screen hits, proteomics, GWAS/eQTL) and wants a literature-grounded causal pathway graph from those genes to a target process. Also for checking on, editing, or opening an Asta Pathways job, for getting the hypotheses the researcher generated over a pathway graph, and for checking Asta Pathways credits.
allowed-tools: Bash(asta pathways *) Bash(asta auth status) Bash(asta auth login) Read(*) Write(*.json) Write(*.py) Bash(python *) Bash(python3 *) Bash(uv run *)
---

# Build a pathway

Asta Pathways builds a **causal pathway graph** from the literature: starting at a set of input genes, it searches papers, records cited claims, resolves conflicting evidence and links the inputs to a target process. The finished graph opens in the **Causal UI**.

A build runs for **hours** on a **small shared queue** and spends the researcher's **credits**. So the job here is to help the researcher write one good request, check it, agree a budget, get an explicit yes, and then watch it.

All builder calls go through `asta pathways` (run `asta pathways --help`). Auth is `asta auth login`. Call the product **Asta Pathways** when talking to the researcher.

**Ask questions in plain conversation**, one short message at a time. Don't use structured question tools or forms.

## Step 0 — From data to a gene list (the usual case)

Researchers usually bring **data, not a gene list**: a differential-expression table, screen hits, proteomics, a GWAS or eQTL set. If the researcher names genes directly, skip to Step 1.

1. **Find the file.** Use the path the researcher gives, or the file they attached to the conversation. Read its header and a few rows before anything else.
2. **Select genes with them.** Propose a rule that fits the data (for example adjusted p < 0.05 and |log2FC| > 1, ranked by significance), show how many genes it keeps and the top of the list, and agree on it.
   - Propose **at most 50 genes** by default, and say why you cut there: longer lists take longer, spend more credits and leave more genes unconnected. If the researcher wants more, use more. There is no hard cap.
3. **Convert ids to gene symbols** (HGNC for human). The builder matches names exactly against a GENCODE reference, so Ensembl ids, probe ids or aliases won't connect. Say which ids didn't map.
4. **Save the selection as a script** (`select_genes.py` next to the data) that reads the file and writes `genes.txt`, so the selection can be rerun and checked. Record the rule in one line; it goes into the request (Step 2).

Tell the researcher plainly:
- **Only gene symbols and the biological context leave their machine.** The dataset itself is not sent to the builder.
- **Direction barely steers the graph.** Up- or down-regulation doesn't change which evidence the build looks for. Inputs are sent with the builder's default operating point (`slope` 1, `intercept` 0).
- **Some inputs may end up unconnected**, especially weak hits. The result step lists them.

## Step 1 — Intake

In plain conversation, settle:
- **The biology, in the researcher's words:** the target process or phenotype, the disease context, and anything about which evidence to prefer (for example "weight human evidence over rodent").
- **Seed papers (optional):** PDFs the researcher wants the build to read. Upload them with `asta pathways upload <pdf>...` and keep the upload ids. Only uploaded PDFs can be seeds. One upload can carry at most 32 MB, so send large PDFs one at a time, and a scanned PDF with no text layer can't be read.

## Step 2 — Draft `request.json`

Builds use the `pathway_agent` builder: an agent drives the build from a free-text instruction. Run `asta pathways schema pathway_agent` and draft the request from what it returns. **Never invent `config_override` keys**: use only keys that appear in that schema.

```json
{
  "builder": "pathway_agent",
  "title": "L4 IT AD DEGs to excitotoxicity",
  "inputs": ["GRIN2B", "CAMK2A", "SLC17A7"],
  "target": "excitotoxicity",
  "disease_context": "Alzheimer's disease",
  "config_override": {
    "instruction": "...",
    "evidence_guidance": "Prefer human studies; use rodent evidence only where no human evidence exists.",
    "seed_papers": [{"upload_id": "..."}],
    "cost_budget_usd": 250
  }
}
```

- Keep `"builder": "pathway_agent"`. Don't switch builders unless the researcher asks for one by name.
- `inputs` is a list of gene symbols (from `genes.txt` when you did Step 0).
- **`instruction` is required** and takes precedence over `inputs`, `target` and `disease_context`. Write it as the complete query: restate the inputs, the target and the disease context, and add the researcher's question in their own words plus one line on how the genes were selected.
- Put evidence preferences in `evidence_guidance`, in the researcher's words.
- `cost_budget_usd` is the build's budget **in credits**, agreed in Step 3. Always set it: a request without one may spend everything the researcher has available.
- Leave every other field at its default unless the researcher asks.

Save it as `request.json` where the researcher can read it.

## Step 3 — Budget, validate, then confirm

1. **Agree a budget.** Run `asta pathways credits --format json` and tell the researcher what they have `available`. Suggest a budget of 250 credits, or their available balance if that is lower, and ask what they want. Write the agreed number into `request.json` as `config_override.cost_budget_usd`. The build stops inside its budget and keeps the graph it has built by then.
   - If credits are off (`enabled` is false) or the account is `exempt`, builds don't draw on credits. Still agree a budget and set it: it caps what the build spends.
   - If `enrolled` is false, stop here and give the preview message from the table below.
   - Name no minimum and no price range. If a budget is too small, the server says so and gives the number.
2. `asta pathways validate request.json`. Fix every error. Treat warnings about unrecognized fields as errors too: those fields would be silently ignored.
3. **Show the researcher the request** and say plainly that the build takes hours, waits in a shared queue, and will spend up to the agreed budget in credits. Then ask for a clear yes.
4. **Submit only after that yes:** `asta pathways submit request.json`. It prints the job `id` and its `viewer_url`. Give both to the researcher right away. The job id is all anyone needs to check on it later.

Never submit variants or retries without asking: each one takes a queue slot for hours.

### If the server refuses

A refused command exits with an error that carries the server's message and, for credits, the numbers behind it. Pass the message on as it is. **Never retry a refusal**, and never change the request to get around one without asking.

| Error | What it means | What to do |
|---|---|---|
| `401` | Not signed in, or the token was not accepted | Ask the researcher to run `asta auth login`, then try once more |
| `402` | No credits grant, too few credits, or a budget under the server's minimum | Report the message and its numbers. Stop; the researcher decides what to change |
| `403` | The account doesn't have Asta Pathways access | Say that Asta Pathways is in preview and that they can ask the Asta team for access. (If the message says a builder is admin-only, switch back to `pathway_agent`.) |
| `503` | The credits or account service is unavailable | Say so. Offer to try again later, once |

## Step 4 — Track

While the researcher is around, wait in the foreground:

```bash
asta pathways status <job-id> --wait
```

It returns when the job ends, or after `--max-wait` seconds (default 480), with the current `status`, `progress` (the phase, its step out of the total, and a message) and `credits` (the job's `budget` and what it has `used` so far). If `status` is still `queued` or `running`, give a one-line update in the researcher's terms and run it again. **Never start a background process to watch the job.**

If the researcher is leaving, or the build will clearly outlast the session, stop waiting and give them the job id and the command to check back. The job keeps running on the server either way.

To stop a job (owner only), run `asta pathways cancel <job-id>`, and only when the researcher asks.

## Step 5 — Hand off

When `status` is `completed` (or `failed`):

```bash
asta pathways result <job-id> -o <job-id>.json
asta pathways cost <job-id>
```

`result` writes the graph and prints a summary. Report:
- **The Causal UI link** (`viewer_url`). That's where the graph is viewed, edited and explored. If you're running on the researcher's own computer, offer to open it for them with `asta pathways open <job-id> --launch`.
- **The size** (nodes, edges) and **the credits used** (`credits.used` of `credits.budget`, from `status`). `cost` breaks the spend down; one credit is one dollar of it. If `credits` is null, the build ran without credits: report `total_cost_usd` from `cost`.
- **The inputs that never connected** (`unconnected_inputs`) and any **requested inputs missing from the graph** (`inputs_not_in_graph`). Suggest why: weak hits, aliases, or genes with little literature on this target.
- **If credits stopped the build**, `status` shows `credits.stop_reason`: `credits_exhausted` means it reached its budget or the researcher's balance, and `credits_unavailable` means the credits service could not be reached for too long. Either way the build **ended early with the graph it had**, and that graph is ready to open. Say which happened and how many credits were used. Don't resubmit; a larger budget or a follow-up edit is the researcher's call.
- If `partial` is true, the job failed and this is the graph it salvaged. Say so, and include the job's `error` from `status`.

Then offer next steps:
- **Edit:** `asta pathways edit <job-id> "<instruction>" --budget <credits>` starts a new job that applies the instruction to this graph. The original stays as it is. It queues, takes time and spends credits like a build, so show the available balance, agree a budget and confirm first. The refusal table above applies.
- **Generate hypotheses** over the graph in the Causal UI, then bring them back here (next section). Or theorize over the graph with the `generate-theories` skill.

## Hypotheses from the Causal UI

In the Causal UI the researcher narrows the graph to the part they care about and generates hypotheses over it. That happens in the browser; there is no command to start it. To read what they generated:

```bash
asta pathways hypotheses <job-id>
asta pathways hypotheses <job-id> -o hypotheses.md
asta pathways hypotheses <job-id> -o chosen.md --record <id> --record <id>
```

The first lists each hypothesis: its `id`, `name`, `claim`, `status` and `scores`. With `-o` it also writes the full records (the idea, its evidence and its citations) to one markdown file.

- **These are the researcher's own hypotheses.** Each person's hypotheses for a graph are separate, and the command never returns someone else's, even for a public job.
- **Use the job id of the graph they generated on.** An edited graph is a new job with its own hypotheses. The job id is in the Causal UI link (`?job=<job-id>`), and `asta pathways list` shows their jobs.
- **An empty list** means they have generated none for that job yet. Say so and give the Causal UI link (`viewer_url`).
- If `status` is `queued` or `running`, generation is still going and the records may change. Say so, and offer to read them again later.

## Other commands

- `asta pathways credits` shows the researcher's credits balance and what is available.
- `asta pathways list [--status completed] [--format text]` lists jobs you can read.
- `asta pathways hypotheses <job-id> [-o file.md]` lists the hypotheses the researcher generated for a job's graph.
- `asta pathways open <job-id>` prints the Causal UI link; add `--launch` to also open it in the browser on this computer.
