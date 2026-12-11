---
name: build-pathway
description: This skill should be used when the user wants to "build a pathway", "build a causal graph", "run Asta Pathways", "run pathways", "find the pathway from these genes to", "connect my DEG hits to", "which mechanisms link these genes to a phenotype", or has a gene list or an omics result (differential expression, screen hits, proteomics, GWAS/eQTL) and wants a literature-grounded causal pathway graph from those genes to a target process. Also for checking on, editing, or opening an Asta Pathways job, for getting the hypotheses the researcher generated over a pathway graph in the Causal UI ("generate hypotheses over my pathway graph", "get my hypotheses from the Causal UI"), and for checking Asta Pathways credits.
allowed-tools: Bash(asta pathways *) Bash(asta auth status) Bash(asta auth login) Read(*) Write(*.json) Write(*.py) Bash(python *) Bash(python3 *) Bash(uv run *)
---

# Build a pathway

Asta Pathways builds a **causal pathway graph** from the literature: starting at a set of input entities, it searches papers, records cited claims, resolves conflicting evidence and links the inputs to a target process. The finished graph opens in the **Causal UI**.  In principle the inputs and targets could be almost anything with potential causal relations (e.g. how did the Boston Tea Party influence the election of Ronald Reagan), but in practice the system is specialized for biology scenarios where the inputs are a set of differentially expressed genes and the output is a phenotype like cell death (e.g. how do gene differences explain why one group of cells dies while another survives).

The job here is to help the researcher write one good request, check it, agree a budget, get an explicit yes, and then watch it.  A build runs for **hours** on a small shared queue and spends the researcher's **credits**. 

All builder calls go through `asta pathways` (run `asta pathways --help`). Auth is `asta auth login`. Call the product **Asta Pathways**.

## How Asta Pathways works

The aim is to find mechanisms that connect two sets of observations in a specific biological context: usually gene-expression differences between two groups of cells on one side, and a difference in an outcome on the other (one group dies, the other survives). It works in two phases.

**1. The graph: a map of the evidence.** An orchestrating agent reads the request and runs sub-agents in three stages:
- **Build:** search the literature outward from the input genes and back from the target, round by round, recording cited claims. It doesn't analyze the researcher's data.
- **Weigh each link:** decide whether one node increases or decreases another, with a confidence that accounts for contradicting papers and evidence from other species. The confidence is the agent's judgment, not a calibrated probability.
- **Restructure:** for example, split a node into more specific subtypes.

Each link in the finished graph carries its papers and quoted snippets, its effect, its confidence and a summary of the mechanism. A graph is a map, not yet an explanation: even a small one can hold hundreds of routes from the inputs to the target, and an area that is neither an input nor the target may be missing.

**2. Hypotheses, in the Causal UI.** The researcher puts the part of the graph they care about on the canvas and generates candidate hypotheses over it. Going deeper on a candidate predicts where it and a rival or null hypothesis would diverge, and proposes next actions, from a quick data analysis to a lab experiment, rated by cost and by how much they would tell. Results the researcher brings back re-score the hypothesis, so each record is a living record. See [Hypotheses from the Causal UI](#hypotheses-from-the-causal-ui).

Set expectations accordingly: a build gives the researcher a map to explore and generate hypotheses from, not an answer.

**Finished examples.** If the researcher is new to the tool, offer to show them a finished graph before they build one. The Causal UI's graph list has a Featured section of public example graphs, including two small ones on everyday topics, `toy-alcohol-hangover` (what causes hangover symptoms) and `amount-6-muscle-dec01` (muscle soreness after exercise). `asta pathways open <job-id>` prints a graph's link. Browsing one costs nothing and shows what a graph and its evidence look like. They can also generate hypotheses on it, which spends credits like any hypothesis run.

## Step 0 — From data to a gene list (the usual case)

Researchers usually bring **data, not a gene list**: a differential-expression table, screen hits, proteomics, a GWAS or eQTL set. If the researcher names genes directly, skip to Step 1.

1. **Find the file.** Use the path the researcher gives, or the file they attached to the conversation. Read its header and a few rows before anything else.
2. **Select genes with them.** Propose a rule that fits the data (for example adjusted p < 0.05 and |log2FC| > 1, ranked by significance), show how many genes it keeps and the top of the list, and agree on it. Keep each gene's direction: up or down in the condition the researcher cares about.
   - Propose **at most 50 genes** by default, and say why you cut there: longer lists take longer, spend more credits and leave more genes unconnected. In past builds, a 127-gene list left 73 genes with no evidence after the first round and never searched them again, and a list of over 1,000 genes was cut to 60. If the researcher still wants more, use more. There is no hard cap.
   - **Protein-coding, well-studied genes connect best.** The build works from the literature, so a gene with little published about it, including most non-coding genes and unnamed clone ids, usually ends up unconnected however strong its signal. Say so when proposing the rule; whether to keep such genes is the researcher's call.
3. **Convert ids to gene symbols** (HGNC for human). The build searches the literature by gene name, so Ensembl ids and probe ids find nothing; use current official symbols. Map ids with a lookup (the file's own symbol column, a mapping table or a library), not from memory, and say which ids didn't map.
4. **Save the selection as a script** (`select_genes.py` next to the data) that reads the file and writes `inputs.json`, mapping each selected symbol to its direction in the form Step 2 uses, so the selection can be rerun and checked. Note the rule and where the data came from; both go into the instruction (Step 2).

Tell the researcher plainly:
- **Only what goes into the request is sent to Asta Pathways:** the inputs, target, context, instruction and any seed papers. The dataset itself is not sent to the builder. (Of course, what you read from the file is part of this conversation and visible to your LLM provider, like anything else shared in it.)
- **Some inputs may end up unconnected**, especially genes with little literature. The result step lists them.

Note: Direction matters primarily at hypothesis generation time.  The graph itself will write edges (increases/decreases) from the perspective of increasing levels for the sake of consistency. Hypothesis generation reads each input's direction from the build request, and an edit can't change it later, so set it in the request (Step 2).

## Step 1 — Intake

In plain conversation, settle:
- **The biology, in the researcher's words:** the target process or phenotype, the disease context, and anything about which evidence to prefer (for example "weight human evidence over rodent").
- **A target that can be measured**, such as a rate of cell death or a current's amplitude, rather than a conclusion such as "X drives the disease". In past builds, targets phrased as conclusions connected none of the inputs.
- **Direction, if they named genes directly:** which genes are up and which are down.
- **Anything the graph must cover.** The build finds literature by working outward from the inputs and the target, so a mechanism that is neither may never be searched. Name it in the instruction, or add it as an input or an extra target (Step 2).
- **How broad the context is.** A narrow context, such as one cell type in one disease, makes a smaller graph. If the researcher wants breadth, keep the context broad and name the mechanisms they care about in the instruction.
- **Seed papers (optional):** PDFs the researcher wants the build to read. Upload them with `asta pathways upload <pdf>...` and keep the upload ids. Only uploaded PDFs can be seeds. One upload can carry at most 32 MB, so send large PDFs one at a time, and a scanned PDF with no text layer can't be read.  The system will already attempt to fetch fulltext for open papers on its own, so this is primarily useful for paywalled work or to incentivize attention on a particular paper. It is also the only way to bring the researcher's own papers into a graph: the Causal UI has no upload.

## Step 2 — Draft `request.json`

Builds use the `pathway_agent` builder: an agent drives the build from a free-text instruction. Run `asta pathways schema pathway_agent` and draft the request from what it returns. **Never invent `config_override` keys**: use only keys that appear in that schema.

```json
{
  "builder": "pathway_agent",
  "title": "L4 IT AD DEGs to excitotoxicity",
  "inputs": {
    "GRIN2B": {"slope": 1, "intercept": 0},
    "CAMK2A": {"slope": -1, "intercept": 0},
    "SLC17A7": {"slope": -1, "intercept": 0}
  },
  "target": "excitotoxicity",
  "disease_context": "Alzheimer's disease",
  "config_override": {
    "instruction": "...",
    "evidence_guidance": "Prefer human studies; use rodent evidence only where no human evidence exists.",
    "seed_papers": [{"upload_id": "..."}],
    "max_frontier_size": 32,
    "cost_budget_usd": 250
  }
}
```

- Keep `"builder": "pathway_agent"`. Don't switch builders unless the researcher asks for one by name.
- `inputs` maps each gene symbol to its direction: `{"slope": 1, "intercept": 0}` for up (or gained, activated) and `{"slope": -1, "intercept": 0}` for down (or lost, knocked out). Use `inputs.json` when you did Step 0. A plain list of symbols is accepted, but it marks every gene as up. When the data has no direction (GWAS loci, for example), use slope 1 and say in the instruction that direction is unknown.
- **`instruction` is required.** The agent that drives the build reads it first, so write it as the complete query: restate the inputs with their direction, the target and the disease context, and add the researcher's question in their own words. Then give as much context about the data as you have: where it came from (study, tissue or cell type, species), what was compared, what the direction means, how the genes were selected, and, for a list drawn from several sources, which genes came from which. The build knows only what the request tells it. Where the instruction and the fields conflict, the build follows the instruction; the `inputs` decide which genes it starts from.
- Put evidence preferences in `evidence_guidance`, in the researcher's words. It is the only part of the request the search agents read word for word, so a preference written only in the instruction may not reach them.
- For more than one outcome, put the others in `config_override.extra_targets` (a list). At the top level of the request it is ignored.
- `cost_budget_usd` is the build's budget in credits (for this application, one credit is worth 1 USD of compute costs), agreed in Step 3. Always set it: a request without one may spend everything the researcher has available.
- `max_frontier_size` is an informal effort knob, and affects how many entities are handled by a single agent; lower values increase edge and paper coverage but also significantly increase cost; the default is 32.
- The model fields set which models do the work. `model` drives the build and `ontology_model` organizes its concepts; both default to an Opus-class model. `search_model` and `findings_model` search the literature and extract claims; they default to a Sonnet-class model (`findings_model` follows `search_model`). The researcher can name other models, for example a cheaper one to lower the cost; how much that changes the graph hasn't been measured carefully. Not every model or provider is available on the server, and validation doesn't check this: a model the server can't reach fails only once the build starts, after its wait in the queue. So change a model only when the researcher knows it is available. Some models also decline biomedical work.
- Leave every other field at its default unless the researcher asks.

Save it as `request.json` where the researcher can read it.

## Step 3 — Budget, validate, then confirm

1. **Agree a budget.** Run `asta pathways credits --format json` and tell the researcher what they have `available`. Suggest a budget of 250 credits, or their available balance if that is lower, and ask what they want. Write the agreed number into `request.json` as `config_override.cost_budget_usd`. The build stops inside its budget and keeps the graph it has built by then.
   - If credits are off (`enabled` is false) or the account is `exempt`, builds don't draw on credits. Still agree a budget and set it: it caps what the build spends.
   - If `enrolled` is false, the account holds no Asta Pathways credits. Stop here, say that Asta Pathways is in preview and that they can ask the Asta team for access.
   - Name no minimum and no price range. If a budget is too small, the server says so and gives the number.
2. `asta pathways validate request.json`. Fix every error. Treat warnings about unrecognized fields as errors too: those fields would be silently ignored.
3. **Show the researcher the request** and say plainly that the build takes hours (past builds ran about 4 to 9 hours once started, longer for long gene lists), may wait hours first in a shared queue, and will spend up to the agreed budget in credits. Then ask for a clear yes.
4. **Submit only after that yes:** `asta pathways submit request.json`. It prints the job `id` and its `viewer_url`. Give both to the researcher right away. The job id is all anyone needs to check on it later.

Never submit variants or retries without asking: each one takes a queue slot for hours.

### If the server refuses

A refused command exits with an error that carries the server's message and, for credits, the numbers behind it. Pass the message on as it is. **Never retry a refusal**, and never change the request to get around one without asking.

| Error | What it means | What to do |
|---|---|---|
| `401` | Not signed in, or the token was not accepted | Ask the researcher to run `asta auth login`, then try once more |
| `402` | No credits grant, too few credits, or a budget under the server's minimum | Report the message and its numbers. Stop; the researcher decides what to change |
| `403` | The account doesn't have Asta Pathways access | Say that Asta Pathways is in preview and that they can ask the Asta team for access. (If the message says a builder is admin-only, tell the researcher and offer to switch back to `pathway_agent`.) |
| `503` | The credits or account service is unavailable | Say so. Offer to try again later, once |

## Step 4 — Track

The job runs on the server; to check it:

```bash
asta pathways status <job-id> --wait
```

It returns when the job ends, or after `--max-wait` seconds (default 480); since a build can take hours, you may want to increase the `--max-wait` or rerun the command until finished. If the researcher is leaving, or the build will clearly outlast the session, stop waiting and give them the job id and the command to check back.

To stop a job (owner only), run `asta pathways cancel <job-id>`, and only when the researcher asks.

## Step 5 — Hand off

When `status` is `completed` (or `failed`):

```bash
asta pathways result <job-id> -o <job-id>.json
asta pathways cost <job-id>
```

`result` writes the graph and prints a summary. Report:
- **The Causal UI link** (`viewer_url`). That's where the graph is viewed, edited and explored; for questions about using it, see [Helping in the Causal UI](#helping-in-the-causal-ui). If you're running on the researcher's own computer, offer to open it for them with `asta pathways open <job-id> --launch`.
- **The size** (nodes, edges) and **the credits used** (`credits.used` of `credits.budget`, from `status`). `cost` breaks the spend down; one credit is one dollar of it. If `credits` is null, the build ran without credits: report `total_cost_usd` from `cost`.
- **If the build reached its budget**, `status` shows `credits.used` at or near `credits.budget` and no `credits.stop_reason`. (Without credits, compare `total_cost_usd` from `cost` with the request's `cost_budget_usd`.) The build stopped there and finished the graph it had, which may be smaller than the build would otherwise have made. Say so.
- **If credits stopped the build**, `credits.stop_reason` says why: `credits_exhausted` means the researcher's balance ran out during the build, and `credits_unavailable` means the credits service could not be reached for too long. Either way the build **ended early with the graph it had**, and that graph is ready to open. Say which happened and how many credits were used.
- After either kind of early stop, don't resubmit; a larger budget or a follow-up edit is the researcher's call.
- If `partial` is true, the job failed and this is the graph it salvaged. Say so, and include the job's `error` from `status`.

Then offer next steps:
- **Edit:** `asta pathways edit <job-id> "<instruction>" --budget <credits>` starts a new job that applies the instruction to this graph. The original stays as it is. An edit can add, remove, merge or split nodes and edges and search for evidence for them, but it can't add inputs or targets; for those, build again. It queues, takes time and spends credits like a build, so show the available balance, agree a budget and confirm first. The refusal table above applies.
- **Generate hypotheses** over the graph in the Causal UI, then bring them back here (next section).

## Hypotheses from the Causal UI

In the Causal UI the researcher narrows the graph to the part they care about and generates hypotheses over it. Most generation runs take about 10 minutes; some take close to an hour. They can then go deeper on chosen candidates, or ask follow-ups in the Causal UI's chat. That happens in the browser; there is no command to start it. To read what they generated:

```bash
asta pathways hypotheses <job-id>
asta pathways hypotheses <job-id> -o hypotheses.md
asta pathways hypotheses <job-id> -o chosen.md --record <id> --record <id>
```

The first lists each hypothesis: its `id`, `name`, `claim`, `kind`, `status` and `scores`. With `-o` it also writes the full records (the idea, its evidence and its citations) to one markdown file.

Each hypothesis's `kind` says what sort of idea it is (for example a new connection, a refinement or a ruling-out; ruling-outs are intended, not failures). Its `scores` are `plausibility` and `impact`, each from `very-low` to `very-high`. Its `status` is one of:
- `fresh`: a candidate not yet analyzed. It is a skeleton: the claim, the kind, draft scores, the Idea and the Null gate (what would kill it). Predictions, Scenarios and Next actions are still empty, and the draft scores are a first read that going deeper revises, up or down. A first generation run makes about five. Going deeper on one moves it to one of the three below.
- `alive`: analyzed and still on the shortlist.
- `stuck`: analyzed, and the next test needs a person: a bench experiment, access to data, or an expert. Often the most useful kind of result: an experiment the researcher could run.
- `deprioritized`: set aside as refuted, a duplicate, low value, or dismissed by the researcher. Don't present these as live candidates.

Researchers have found the full records long and dense. When you relay them, lead with each claim in plain words.

- Each person's hypotheses for a graph are separate, and the command never returns someone else's, even for a public job.
- **Use the job id of the graph they generated on.** An edited graph is a new job with its own hypotheses. The job id is in the Causal UI link (`?job=<job-id>`). `asta pathways list` shows the jobs they can read, which include other people's public jobs.
- An empty list means they have generated none for that job yet. Say so and give the Causal UI link (`viewer_url`).
- If the top-level `status` (the generation run's, not a hypothesis's) is `queued` or `running`, generation is still going and the records may change. Say so, and offer to read them again later.

## Helping in the Causal UI

The researcher will get stuck or have questions in the Causal UI, and may ask you. You can't see their screen, so ask what they see. These are the parts people ask about.

**Getting in and opening a graph**
- The Causal UI needs a sign-in, with the work account that was given access; the tool is currently invite-only. Personal Google accounts often fail, and Chrome is the most reliable browser. An account without Asta Pathways access sees "Access Restricted".
- The `viewer_url` (`?job=<job-id>`) opens one graph. It works only once the build has finished; before that the page says it couldn't load the graph.
- "Import or Create new pathway graphs" opens the list of graphs (in progress, their own, featured and other public ones) and a New graph tab with a build form. If shared graphs don't show up elsewhere, they are in this list.
- A graph opens on an **empty canvas** with a tutorial drawn over it, and the tutorial comes back on any empty canvas. The **?** in the page header reopens it. The **?** in the chat header is different: it opens Capabilities, the list of what the chat agent can do.

**The canvas**
- The canvas is the part of the graph the researcher has chosen to look at, not the whole graph, and a new graph's canvas starts empty. Concepts and relations get onto it from the chat's suggestions, the All Triples tab, a concept's related nodes, the "Start with the 50 most-studied relations" button, or a hypothesis's Visualize in canvas.
- Hypothesis generation reads the whole graph but focuses on what is on the canvas. With an empty canvas, Generate hypotheses is disabled.
- Canvases are saved per graph version, so an edited graph (a new version) starts without them. Edit base graph works from the graph on the server, not from changes made on the canvas.
- Nothing on the canvas brings new literature into the graph: All Triples covers the graph as it was built. New papers come in only through Edit base graph or a new build.
- Concepts just added to the canvas can appear unlinked even when the graph connects them. Asking the chat to find paths between them fills that in.
- A canvas link gives each person who opens it their own copy; edits don't sync between people.

**Evidence and papers**
- Clicking a relation shows its summary; opening its evidence shows each paper with the quoted snippet behind the claim.
- The build reads what it can find in the literature, mostly abstracts and open-access full text. A paper the researcher knows may be missing because it is paywalled or wasn't found.
- Viewing a paper's PDF works only when there is an open-access copy; otherwise the page says "We don't have an open-access PDF for it." The citation still points to the source, and the `pdf-download` skill can fetch papers the researcher has access to.

**The chat**
- The chat agent sees the graph, the canvas, the current selection and the hypotheses list. It can propose relations to add, find paths, summarize the evidence for a relation, read a paper, and start, revise or read hypotheses. It is the best place for questions about what the graph says.
- It answers from the graph, its tools and its own background knowledge, but it doesn't add literature to the graph. A question the graph doesn't cover, such as another disease for a graph built for one, gets an answer limited to what the graph holds.
- It is not told about the rest of the page (the tutorial, export, the build form, Edit base graph, credits); answer those yourself.
- It has its own model picker. Some models decline biomedical questions by mistake; the note it shows suggests rephrasing or another model.
- **Local Agent**, in the chat header, connects the chat to Claude Code on the researcher's own computer through a local `asta-bridge` daemon, so Claude Code can use the page's tools. It is in early access: without the daemon, the panel says so and to contact the Asta team.

**Hypotheses**
- Generate hypotheses (in the Hypotheses panel on the right, or ask the chat) makes about five candidates per run. Each run, including Make Predictions and Revise, draws on the researcher's credits when credits are on, usually a few credits per run. Only one run at a time per researcher and graph. A bar at the top shows the run's time with a Stop button, and new records appear about once a minute while it runs. Stopping a run keeps the records already written.
- Runs differ, even on the same canvas; that is expected. The hypothesis agent reads the whole graph and can also search the literature.
- If the hypotheses miss the researcher's question, the question is often about something the graph doesn't contain. Suggest asking the chat what the graph covers on it first, then generating with that question written in the generation dialog.
- New candidates are skeletons (see `fresh` above). If the researcher asks why a hypothesis has no predictions, it hasn't been developed yet: opening it and choosing **Make Predictions** goes deeper. If they ask why its scores are low, or why they changed, the first scores are drafts that going deeper revises. Scores are words, not numbers.
- **Revise** changes a record from the researcher's note, and may split it into several. Make Predictions and Revise are disabled while any run is going.
- ✓ marks a record interesting and ✕ dismisses it; the agent sees these marks. The list starts filtered to "To review", so dismissed records are hidden until the filter changes.
- Hypotheses are private to each researcher: a collaborator opening the same graph sees their own, empty list. **Export** (PDF or JSON) and its Share link are how to show them to someone else.

**When something looks broken**, the **Feedback** button in the page header sends a report to the team. Problems with this skill or the `asta` commands go to the `feedback` skill.

## Other commands

- `asta pathways credits` shows the researcher's credits balance and what is available.
- `asta pathways list [--status completed] [--format text]` lists jobs you can read.
- `asta pathways hypotheses <job-id> [-o file.md]` lists the hypotheses the researcher generated for a job's graph.
- `asta pathways open <job-id>` prints the Causal UI link; add `--launch` to also open it in the browser on this computer.
