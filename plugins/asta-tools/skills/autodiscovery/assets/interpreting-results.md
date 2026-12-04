## Interpreting Results

The outcome of an auto-discovery run is a set of experiment (node) descriptions: the hypothesis, generated code, and outcome.
These are in machine-readable form and need summarization for the user. Note the following definitions:

- **`prior` / `posterior`**: how likely the hypothesis looked before and after the experiment (0 to 1). A large shift means the experiment changed the model's beliefs. In `mcts_nodes.json` these are objects; use their `mean`.
- **`belief_change`**: the size of the shift between prior and posterior. `belief_dir` says whether belief went up (`pos`) or down (`neg`).
- **Surprising**: true when the shift is large enough to count as a surprise. It is the `surprisal` column in `mcts_nodes.csv` and `surprising` in `mcts_nodes.json`.
- **`success`**: whether the experiment ran to a result.

## Presenting Results

When showing results to the user:
1. Read `mcts_nodes.csv` in the run's output directory
2. Give some high-level statistics: experiments run, and how many have `success` false
3. Summarize a few of the most surprising experiments
4. Point the user to `report/index.html`
5. Offer to drill deeper into specific experiments

When showing experiment details, focus on the hypothesis, analysis, and review fields. Show code and code_output only if specifically asked.

