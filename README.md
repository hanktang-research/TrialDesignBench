# TrialDesignBench

Code and data for **TrialDesignBench: Benchmarking Language Models for Phase-I
Trial Design Against Clinical Knowledge**, a benchmark for evaluating large
language models on the selection of a dose-finding design for Phase I and
Phase I/II oncology trials.

Yihan Hank Tang\*, Peng Yang\*, Jiayi Xin\*, Tianqi Shang, Xuyang Chen,
Ying Yuan, Yi Lian†, Qi Long†
(\* co-first authors, † co-senior authors)
University of Pennsylvania · The University of Texas MD Anderson Cancer Center

Presented at the NeurIPS 2026 Workshop on World Models for High-Stakes Health
(WMHS). This is a non-archival workshop contribution.

This is **version 2** of the release and matches the revised manuscript. The
release that accompanied the first version of the paper is kept under the git
tag `v1.0`; see [Changes since v1.0](#changes-since-v10).

## What is here

```
data/
  reference_standard.csv     617 trials: whether the trial is dose-finding, and for the 490
                             dose-finding trials the reference design, its class members and
                             the decision-tree path that produced it
  structured_fields.csv      617 trials: the fields shown to the models
code/
  prompts.py                 builds the prompt for a trial under configurations A to E
  tree_walker.py             the decision tree as data, and the deterministic walker that maps
                             a model's node answers to a leaf
  labels.py                  method vocabulary, name normalisation, method-to-class map
  models.py                  the five serving endpoints and their output-token caps
  run.py                     calls the models; fixed retry policy; resumable
  score.py                   computes every table in the paper
prompts/
  direct_recommendation_ABC.md   verbatim system prompt and user templates, configurations A, B, C
  decision_tree_DE.md            verbatim system prompt and user templates, configurations D, E
results/
  per_cell.csv               one row per model output: 5 models x 5 configurations x 617 trials
                             x 3 runs = 46,275 rows
  *.csv                      the tables computed from it (see below)
```

## Reproducing the tables in the paper

```
pip install -r requirements.txt
python code/score.py
```

This reads `results/per_cell.csv` and rewrites the other files in `results/`.
It needs no model access and takes about a minute. The bootstrap seed is fixed,
so the files come out identical.

| Paper | File |
|---|---|
| Table 1, metrics averaged over models, and the always-BOIN-class baseline | `results/summary_by_config.csv` |
| Tables 2, 4 and 5, per-model metrics with 95% intervals | `results/recommendation_task.csv` |
| Table 3, label distribution | `data/reference_standard.csv`, column `label_primary` |
| Table 6, node-level deviation | `results/node_deviation.csv` |
| Table 7, non-dose-finding detection | `results/non_dose_finding_task.csv` |
| Accuracy outside the BOIN class and within the late-onset class (Section 4.2) | `results/class_accuracy.csv` |
| Malformed responses (Section 3.4) | `results/output_validity.csv` |

`summary_by_config.csv` averages unrounded per-model values. The paper's
averages are taken over the rounded per-model values, so a few entries differ
by 0.001.

## Running the models

```
export TRIALDESIGNBENCH_EXCERPT_DIR=/path/to/protocol_excerpts
export DATABRICKS_HOST=https://<workspace>
export DATABRICKS_PROFILE=<profile>
python code/run.py --run 1
python code/run.py --run 1 --check
python code/score.py --results runs
```

`run.py` writes one JSON file per output under `runs/run1/`, apart from the
released `results/`, and `score.py --results runs` writes its tables there.
Scoring stops if any run, model and configuration does not hold exactly one
output per trial. Each run of the full matrix is 15,425 model calls.

Two things are needed that this repository does not contain:

- **Protocol excerpts.** Each prompt includes the background, rationale and
  objectives text of the trial's posted protocol, one file per trial named
  `<nct_id>.txt`. This text is not redistributed here. It can be retrieved for
  each trial from ClinicalTrials.gov using the NCT ID in `data/`. Leading lines
  that start with `#` are dropped; registry identifiers and names of dose-finding
  designs are masked by `prompts.py` before the text is shown to a model.
- **Model access.** The models were called through Databricks Model Serving.
  The endpoint names are in `code/models.py`.

No decoding parameter is sent, so each endpoint runs at its default settings
and outputs vary from run to run. The paper reports the mean of three runs.

## How outputs are scored

- Configurations A, B and C return a design method. D and E return an answer
  for each node of the decision tree plus a method; the walker follows the
  node answers to a leaf, and the output is unusable if the answers do not form
  a path to a leaf.
- The method is mapped to its class (`code/labels.py`) and compared with the
  class of the reference design, over the 490 dose-finding trials.
- An output with no usable class counts as wrong. This covers a response that
  is still malformed after three attempts, a dose-finding trial that the model
  calls not dose-finding, a walk that does not reach a leaf, and a method
  outside Classes 1 to 10.
- Non-dose-finding detection is scored on all 617 trials for configurations A,
  B and D. C and E are left out because their extra inputs are blank for every
  non-dose-finding trial.

The `outcome` column of `results/per_cell.csv` records which of these applied
to each output, and `node_path` records the node answers for D and E.

## Data notes

- `reference_standard.csv`: `status` is `leaf` for the 490 dose-finding trials
  and `out_of_scope` for the 127 others. `label_primary` is the reference
  design, `admissible_set` all members of its class, `tree_path` the
  reference answer at each node. `ai_ratio`, `interval_basis` and `m2_gate`
  are the late-onset quantities given to the models in configurations C and E.
- `structured_fields.csv`: the first fourteen fields after `nct_id` are shown
  in configurations B to E. The remaining fields are shown in C and E only,
  except `dec-dose-source` and `dec-dose-status`, which record how the dose
  levels were obtained and are never shown.
- The reference standard is rule-derived and expert-reviewed, as described in
  the paper. The scripts that built it are not part of this version.

## Known limitations

These were found in a review of the code and prompts after the runs were
completed. The released results were produced with the prompts exactly as
they are here, so the points below apply to every reported number.

- **Output-format example.** The system prompts end with a filled-in example.
  For A to C it names BOIN as the top method; for D and E it shows a
  combination trial and omits the `dose_optimization` node, so it is not a
  valid walk. Llama returned the example's top-3 list in 3,449 of its 5,553
  A to C outputs.
- **Fields in configuration B.** `B1.phase_i_goal` and the three
  interpatient-interval fields were filled in by curators and take the value
  `not_applicable` mostly for non-dose-finding trials. A two-line rule on
  these fields alone detects non-dose-finding trials with 0.857 accuracy, so
  the detection results for B and D partly reflect these fields.
- **Escalation-gate text (C and E).** The text keeps a bracketed basis, which
  for eight trials reads `accelerated_titration`.
- **Protocol excerpts.** The section-marker lines of the excerpt files
  (`--- [BACKGROUND] (...) ---`) are passed to the model. Masking of design
  names covers the common names and spellings, not every variant.
- **Method list.** A to C are given a flat method list; D and E are given the
  same methods grouped into classes.
- **Token caps.** GPT-5 and o3 have a cap of 6,144 output tokens for A to C
  and 10,240 for D and E; the other models have 8,192 throughout
  (`code/models.py`).
- **Response parsing.** A JSON object inside a code fence or followed by
  extra text is accepted; a response with text before the object is not, and
  is requested again.
- **Scoring.** Macro-F1 averages over every class that appears in the
  reference or in the predictions. A tree walk that does not reach a leaf is
  wrong even when the named method is right; counting the named method
  instead would raise gpt-oss from 0.607 to 0.665 in D and from 0.845 to 0.869 in
  E, and change every other entry by less than 0.02.
- **Reference file.** Four non-dose-finding rows still carry a `tree_path`
  (not used in scoring). NCT03340974 has `obd_utility=Yes` on its path while
  its `B1.obd_basis` field says `non_utility_function`. Some `ai_ratio` ranges
  are written high to low.

## Changes since v1.0

- Reference standard: 490 trials are dose-finding (475 before). A trial is a
  combination when two or more agents each take more than one planned dose
  level, which gives 93 combination labels. The late-onset accrual cut-off is
  3. Class 1 trials are labelled BOIN; the separate 3+3 label is no longer used.
- Prompts: design names and registry identifiers in the protocol excerpt are
  masked. The combination and late-onset nodes of the tree prompt are reworded.
  Configurations C and E receive the dose-escalated agents and their planned
  dose levels in place of the regimen-modality field.
- Evaluation: three runs of every model and configuration, bootstrap
  intervals, a fixed retry policy, and a non-dose-finding detection task.
- Code: reduced to the six modules above. The model outputs are released as
  `results/per_cell.csv`.

## Data provenance

The trial population and registry-derived fields are drawn from the public
Aggregate Analysis of ClinicalTrials.gov (AACT) database (Tasneem et al., 2012;
doi:10.1371/journal.pone.0033677). See the paper's corpus-construction section
for the selection method.

## Intended use

TrialDesignBench is an evaluation benchmark, not a clinical decision tool. Its
reference-standard designs formalize one specified expert workflow for
contemporary Phase-I dose-finding methodology. Agreement with the reference is
not evidence that a design is clinically optimal, and nothing here should
inform a real trial without review by a qualified biostatistician.

## Citation

```bibtex
@inproceedings{tang2026trialdesignbench,
  title     = {TrialDesignBench: Benchmarking Language Models for Phase-I Trial Design Against Clinical Knowledge},
  author    = {Tang, Yihan Hank and Yang, Peng and Xin, Jiayi and Shang, Tianqi and Chen, Xuyang and Yuan, Ying and Lian, Yi and Long, Qi},
  booktitle = {NeurIPS 2026 Workshop on World Models for High-Stakes Health (WMHS)},
  year      = {2026},
  note      = {Non-archival}
}
```

## License

Code (`code/`) is released under the MIT License. Data (`data/`), results
(`results/`) and prompt templates (`prompts/`) are released under CC BY 4.0.
See `LICENSE`. The reference-standard labels and structured fields are derived
from the public AACT database; see AACT's own terms for the underlying
registry data.
