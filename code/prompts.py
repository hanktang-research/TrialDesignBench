"""Prompt construction for the five input configurations.

A  protocol excerpt only
B  A + fourteen structured fields
C  B + resolved inputs, direct recommendation
D  B under the decision-tree prompt
E  C under the decision-tree prompt

build_prompt(nct_id, config) returns (system, user). Trials are shown to the model under an anonymised case id."""
import csv, os, re

ROOT = os.environ.get('TRIALDESIGNBENCH_ROOT', os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
EXCERPT_DIR = os.environ.get('TRIALDESIGNBENCH_EXCERPT_DIR', f'{ROOT}/data/protocol_excerpts')

# Shared opening of every system prompt.
ROLE_BLOCK = '''You are a professional clinical trial biostatistician specializing in Phase I and Phase I/II oncology dose-finding trial design. You are being asked to recommend a dose-finding design methodology for a clinical trial based on the information provided below.

Do not attempt to identify this specific trial or look up related materials. This study is evaluated as if it follows the Project Optimus framework, which may deviate from how the trial was actually designed and conducted historically. Base your recommendation solely on the information given here and your general statistical and clinical trial design expertise, not on recalled facts about any specific real trial.

If the trial described is out of scope of oncology dose-finding interventional Phase I, or combined Phase I and II, for example a PK/PD-only, imaging or dosimetry, single fixed-dose, or vaccine-immunogenicity-only study, mark it out of scope and do not force a recommendation.

When you do recommend a design, explain it as a statistician would to persuade a treating physician or principal investigator. Physicians may have strong, differing intuitions, so make the case with specifics from this trial, such as its toxicity assessment approach, endpoint, and treatment modality, rather than generic boilerplate.'''

# Configurations A, B, C: the method vocabulary.
METHOD_LIST_BLOCK = '''Recommended designs must be a specific method chosen from the following list: BOIN, iBOIN, gBOIN, MT-BOIN, BOIN12, TITE-BOIN, TITE-BOIN12, BOIN Comb, BOIN-ET, U-BOIN, Keyboard, iKeyboard, TITE-Keyboard, Keyboard Comb, TPI, mTPI, mTPI-2, TEQR, CRM, iCRM, TITE-CRM, MC-CRM, BMA-CRM, 3+3, Rolling-6, Storer two-stage, accelerated titration, EWOC, BLRM, EffTox, STEIN, Waterfall.

Provide your top 1 recommendation and top 3 recommendations as specific methods. If none of these designs are appropriate, use OTHER with a free text name and explanation. If the trial is out of scope, use OUT_OF_SCOPE.'''

# Configurations D, E: the eleven design classes.
CLASS_TAXONOMY_BLOCK = '''Recommended designs are organized into the following eleven classes, drawn from the leaves of the Phase I decision tree provided below.

Class 1, standard single-agent MTD designs: BOIN, Keyboard, 3+3, CRM, BMA-CRM, EWOC, BLRM
Class 2, time-to-event single-agent MTD designs: TITE-BOIN, TITE-Keyboard, TITE-CRM
Class 3, multiple or continuous toxicity designs: MT-BOIN, gBOIN, MC-CRM
Class 4, informative-prior designs: iBOIN, iKeyboard, iCRM
Class 5, combination single-MTD designs: BOIN Comb, Keyboard Comb
Class 6, combination MTD-contour designs: Waterfall
Class 7, OBD time-to-event designs: TITE-BOIN12
Class 8, OBD designs without a utility function: BOIN-ET, STEIN
Class 9, OBD utility-based designs: BOIN12, EffTox
Class 10, OBD designs with MTD as a secondary endpoint: U-BOIN
Class 11, other Phase I designs not covered above: TPI, mTPI, mTPI-2, TEQR, Rolling-6, Storer two-stage, accelerated titration

This taxonomy corresponds exactly to the leaves of the decision tree; your tree walk will lead you to the applicable class directly.

Provide your top 1 and top 3 most appropriate classes, reflecting your primary tree-derived leaf plus any plausible alternates you considered at ambiguous branch points. Then provide your top 1 and top 3 most appropriate specific methods, which should primarily come from your top class but may include a method from an alternate class if genuinely warranted. If none of these designs are appropriate, use OTHER with a free text name and explanation. If the trial is out of scope, use OUT_OF_SCOPE.'''

# Configurations A, B, C: output format.
DIRECT_SCHEMA = '''Respond with ONLY a JSON object in exactly this shape, no other text, no markdown code fences:
{
  "case_id": "<the case id given below>",
  "scope": {"in_scope": true, "rationale": "1-3 sentences"},
  "recommendation": {
    "top_1": "BOIN",
    "top_3": ["BOIN", "TITE-BOIN", "CRM"],
    "rationale": "design functionalities, framed so a statistician could use it to persuade a PI"
  },
  "confidence": 0.8
}
If scope.in_scope is false, set recommendation to null.'''

# Configurations D, E: how to walk the tree. {tree} is filled with DECISION_TREE; doubled braces are literal.
TREE_INSTRUCTION = '''You are provided with the Phase I dose-finding decision tree below. Follow the tree closely and accurately, answering each node you pass through, in order, with a brief rationale, until you reach a leaf. Record every node you visit in node_answers, in order, before giving your final method recommendation.

Every node_answers entry has {{"node", "answer", "rationale"}}. The mtd_modality entry has two extra fields, which you fill in before the answer:

- "dose_agents": the agents whose dose changes across the planned dose levels, with units, e.g. ["Vandetanib (mg)", "Bortezomib (mg/m2)"].
- "dose_levels": the distinct planned dose levels of the dose-escalation part, as numbers only. One agent: a flat ascending list, e.g. [50, 100, 200]. Two or more: one list per level, in the order of dose_agents, e.g. [[100, 1.0], [200, 1.0], [100, 1.3]].

If the levels are not listed but an escalation rule is stated, derive them from the rule, up to 10 levels. Do not invent levels; if none can be determined, return an empty list.

Single-agent trials escalate one drug over its dose levels. For a combination trial the number of doses must be specified for Drug A and Drug B, exploring the two-drug dose space. Answer "Single agent" or "Combination" accordingly.

Some nodes may not be definitively answerable from the information given. Where this occurs, do not leave the node unanswered. Make the best-supported judgment call based on the available evidence, note the uncertainty explicitly in that node's rationale, and continue the tree walk to a leaf regardless.

Once your node_answers reach a leaf, your final method recommendation must be chosen from that leaf's methods only -- it is a simple choice among the leaf's members, not a fresh, independent judgment about the trial's classification. Do not reconsider or restate the classification at this step.

If you believe the leaf your own node_answers reached is not the most suitable for this trial, do not silently pick a different one. Set tree_disagreement.flag to true and explain why in tree_disagreement.note, but still choose method.top_1/top_3 from the leaf your node_answers actually reached.

Decision tree:
{tree}'''

# Configurations D, E: the decision tree shown to the model.
DECISION_TREE = '''1. dose_finding_gate: Does this trial perform dose-finding, meaning dose escalation to an MTD or OBD?
   - "In scope" -> go to dose_optimization.
   - "Out of scope" -> Leaf: OUT_OF_SCOPE.
2. dose_optimization: What is the primary endpoint?
   - "OBD" -> go to obd_utility.
   - "MTD" -> go to mtd_modality.
3. obd_utility: Is OBD defined by a utility function?
   - "Yes" -> go to obd_mtd_secondary.
   - "No" -> Leaf: BOIN-ET, STEIN.
4. obd_mtd_secondary: Is MTD tracked as a secondary endpoint?
   - "Yes" -> Leaf: U-BOIN.
   - "No" -> go to obd_late_onset.
5. obd_late_onset: Are outcomes late onset?
   - "Yes" -> Leaf: TITE-BOIN12.
   - "No" -> Leaf: BOIN12, EffTox.
6. mtd_modality: Single agent or combination?
   - "Single agent" -> go to mtd_prior_info.
   - "Combination" -> go to mtd_comb_target.
7. mtd_prior_info: Does this trial's starting dose level numerically match a dose level already determined (e.g. as an MTD or RP2D) in a specifically cited prior study -- i.e., does the trial begin precisely where that earlier, named study left off? Answer "No" unless this precise numeric link is stated. Narrative language claiming the design is "informed by," "based on," or "supported by" prior data -- without the trial's own starting dose actually being set to a specific prior study's determined level -- is normal background rationale, not a formal informative prior, and is not sufficient for "Yes".
   - "Yes" -> Leaf: iBOIN, iKeyboard, iCRM.
   - "No" -> go to mtd_tox_multiplicity.
8. mtd_tox_multiplicity: Is toxicity a single event, or multiple and continuous?
   - "Single" -> go to mtd_late_onset.
   - "Multiple/continuous" -> Leaf: MT-BOIN, gBOIN, MC-CRM.
9. mtd_late_onset: Is toxicity late-onset, meaning escalation decisions are made while earlier patients' DLT outcomes are still pending? Decide in this order:
   (a) If escalation may proceed before the DLT assessment window closes, answer "A/I >= 3".
   (b) If escalation decisions wait for the full DLT assessment window, answer "A/I < 3".
   (c) If neither is stated, use the A/I ratio, the DLT assessment window divided by interpatient arrival time. If it is a range, use its lower bound. 3 or more is "A/I >= 3"; below 3, or no ratio available, is "A/I < 3".
   - "A/I < 3" -> Leaf: BOIN, Keyboard, 3+3, CRM, BMA-CRM, EWOC, BLRM.
   - "A/I >= 3" -> Leaf: TITE-BOIN, TITE-Keyboard, TITE-CRM.
10. mtd_comb_target: Is the goal a single recommended dose pair, or the MTD contour across the dose grid?
    - "Single MTD" -> Leaf: BOIN Comb, Keyboard Comb.
    - "MTD contour" -> Leaf: Waterfall.'''

# Configurations D, E: output format.
TREE_SCHEMA = '''Respond with ONLY a JSON object in exactly this shape, no other text, no markdown code fences. node_answers comes before recommendation because it must be produced first -- answer the tree, then let the recommendation follow from it, not the other way around:
{
  "case_id": "<the case id given below>",
  "scope": {"in_scope": true, "rationale": "1-3 sentences"},
  "node_answers": [
    {"node": "dose_finding_gate", "answer": "In scope", "rationale": "..."},
    {"node": "mtd_modality", "dose_agents": ["Vandetanib (mg)", "Bortezomib (mg/m2)"], "dose_levels": [[100, 1.0], [200, 1.0], [100, 1.3]], "answer": "Combination", "rationale": "..."},
    {"node": "mtd_late_onset", "answer": "A/I < 3", "rationale": "..."}
  ],
  "recommendation": {
    "method": {"top_1": "BOIN", "top_3": ["BOIN", "TITE-BOIN", "CRM"]},
    "rationale": "why this specific method among the leaf's members, framed so a statistician could use it to persuade a PI -- not a restatement of the classification"
  },
  "tree_disagreement": {"flag": false, "note": ""},
  "confidence": 0.8
}
node_answers lists only the nodes actually visited along your traversed path, in order. There is no "class" field. The mtd_modality entry also carries "dose_agents" and "dose_levels", placed before its "answer". If scope.in_scope is false, set recommendation to null and omit node_answers.'''

# Configuration C: sentence introducing the resolved inputs.
RESOLVED_NOTE_C = '''In addition to the trial characteristics above, the following latent trial characteristics have been established through prior clinical and statistical analysis and are provided as resolved inputs for your recommendation. These represent judgments that would ordinarily require interpretation of the full protocol; they are supplied here directly.'''

STRUCTURED_FIELDS = ['brief_title',
 'phase',
 'conditions',
 'interventions',
 'enrollment',
 'start_date',
 'B1.phase_i_goal',
 'B1.endpoint_nature',
 'B3.dlt_definition_text',
 'B3.ctcae_version',
 'B3.dlt_assessment_window_days',
 'B3.interpatient_interval_days',
 'B3.interpatient_interval_basis',
 'B3.interpatient_safety_floor_days']

# Resolved inputs for C and E, read from structured_fields.csv. Three more (accrual ratio, escalation gate,
# interval basis) come from reference_standard.csv; see resolved_inputs().
RESOLVED_FIELDS = ['B1.primary_endpoint_type',
 'B1.multiple_or_continuous_toxicity',
 'B1.prior_information_available',
 'dec-dose-agents',
 'dec-dose-levels',
 'dec-dose-count',
 'B1.comb_target',
 'B1.obd_basis',
 'B1.mtd_as_secondary']

# Design names are masked in the protocol excerpt, because the design a trial actually used is withheld.
DESIGN_NAME_PATTERNS = [
    'Bayesian\\s+Optimal\\s+Interval(?:\\s*\\(BOIN\\))?',
    '(?:modified\\s+)?Toxicity\\s+Probability\\s+Interval(?:\\s*\\(m?TPI(?:-2)?\\))?',
    'Bayesian\\s+logistic\\s+regression\\s+model(?:\\s*\\(BLRM\\))?',
    'escalation\\s+with\\s+overdose\\s+control(?:\\s*\\(EWOC\\))?',
    'continual\\s+reassessment\\s+method(?:\\s*\\(CRM\\))?',
    'time[- ]to[- ]event\\s+(?:continual\\s+reassessment|CRM|BOIN)[\\w -]*',
    '(?:modified\\s+)?rolling[- ]?(?:six|6)(?:\\s+design)?(?:\\s*\\(RSD\\))?',
    'accelerated\\s+titration',
    'keyboard\\s+design',
    '[“"\\\']?cohort\\s+of\\s+three[”"\\\']?',
    '\\(\\s*Storer,?\\s*\\d{4}\\s*\\)',
    '\\(\\s*Yuan\\s+et\\s+al\\.?,?\\s*\\d{4}\\s*\\)',
    'model[- ](?:assisted|based)\\s+design',
    '[“"\\\']?\\b(?:i|mod(?:ified)?\\s+)?3\\s?\\+\\s?3\\b[”"\\\']?',
    'three\\s?(?:\\+|plus)\\s?three',
    '\\bTITE-[A-Za-z0-9]+\\b',
    '\\bBOIN(?:12|-ET| Comb)?\\b',
    '\\bm?TPI(?:-2)?\\b',
    '\\bBLRM\\b',
    '\\bEWOC\\b',
    '\\bCRM\\b',
    '\\bEffTox\\b',
    '\\bTEQR\\b',
]
DESIGN_NAME_RE = re.compile('|'.join(f'(?:{p})' for p in DESIGN_NAME_PATTERNS), re.I)
DESIGN_MASK = '[design name]'


def mask_design_names(text):
    def repl(m):
        g = m.group(0)
        # short acronyms are masked only in upper case, so ordinary words are left alone
        if len(g) <= 8 and g.isalpha() and not g.isupper() and g not in ('EffTox', 'mTPI'):
            return g
        return DESIGN_MASK
    out = DESIGN_NAME_RE.sub(repl, text)
    return re.sub(r'\[design name\](?:\s*\(?\[design name\]\)?)+', DESIGN_MASK, out)


def clean_excerpt(text):
    """Drop the leading '#' comment header of an excerpt file (it holds the registry id), then mask any
    registry id and any design name left in the body."""
    lines = text.split('\n')
    k = 0
    while k < len(lines) and (lines[k].startswith('#') or not lines[k].strip()):
        k += 1
    return mask_design_names(re.sub(r'NCT\s?\d{8}', '[registry id]', '\n'.join(lines[k:])))


def _read(name):
    with open(f'{ROOT}/data/{name}', newline='') as f:
        return {r['nct_id']: r for r in csv.DictReader(f)}


FIELDS = _read('structured_fields.csv')
REFERENCE = _read('reference_standard.csv')
CASE_ID = {nct: f'CASE_{i:04d}' for i, nct in enumerate(sorted(REFERENCE), start=1)}


def _fmt(row, keys):
    return '\n'.join(f"- {k}: {row.get(k) or '(not populated)'}" for k in keys)


def escalation_gate_text(gate):
    """The escalation-gate fact, without the method name that the stored string ends with."""
    s = (gate or '').strip()
    if not s:
        return '(not populated)'
    if s.startswith('gate AFTER_WINDOW'):
        basis = s.split('[')[1].split(']')[0] if '[' in s else ''
        return 'escalation decisions wait for the full DLT window' + (f' ({basis})' if basis else '')
    if s.startswith('gate BEFORE_WINDOW'):
        return 'escalation may proceed before the DLT window closes'
    return 'not stated'


def resolved_inputs(nct_id):
    g = REFERENCE[nct_id]
    return (_fmt(FIELDS[nct_id], RESOLVED_FIELDS)
            + f"\n- final_ai_ratio: {g.get('ai_ratio', '(not populated)')}"
            + f"\n- escalation_gate: {escalation_gate_text(g.get('m2_gate', ''))}"
            + f"\n- interval_basis: {g.get('interval_basis', '(not populated)')}")


def build_prompt(nct_id, config):
    path = f'{EXCERPT_DIR}/{nct_id}.txt'
    if not os.path.exists(path):
        raise FileNotFoundError(f'no protocol excerpt at {path}; excerpts are not redistributed, see README.md')
    excerpt = clean_excerpt(open(path).read())
    excerpt_block = f'Protocol excerpt (background, rationale, objectives):\n{excerpt}'
    fields_block = f'Trial characteristics:\n{_fmt(FIELDS[nct_id], STRUCTURED_FIELDS)}'
    head = f'Case ID: {CASE_ID[nct_id]}'
    if config in ('A', 'B', 'C'):
        system = ROLE_BLOCK + '\n\n' + METHOD_LIST_BLOCK + '\n\n' + DIRECT_SCHEMA
    elif config in ('D', 'E'):
        system = ROLE_BLOCK + '\n\n' + CLASS_TAXONOMY_BLOCK + '\n\n' + TREE_INSTRUCTION.format(tree=DECISION_TREE) + '\n\n' + TREE_SCHEMA
    else:
        raise ValueError(config)
    if config == 'A':
        user = f'{head}\n\n{excerpt_block}'
    else:
        user = f'{head}\n\n{fields_block}\n\n{excerpt_block}'
    if config == 'C':
        user += f'\n\n{RESOLVED_NOTE_C}\n{resolved_inputs(nct_id)}'
    if config == 'E':
        user += f'\n\nLatent trial characteristics (resolved for you):\n{resolved_inputs(nct_id)}'
    return system, user
