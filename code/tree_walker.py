"""The decision tree as data, and a deterministic walker over a model's node answers."""
import re

TREE = {'dose_finding_gate': {'In scope': {'goto': 'dose_optimization'},
                       'Out of scope': {'leaf': ['OUT_OF_SCOPE'], 'class': 'OUT_OF_SCOPE'}},
 'dose_optimization': {'OBD': {'goto': 'obd_utility'}, 'MTD': {'goto': 'mtd_modality'}},
 'obd_utility': {'Yes': {'goto': 'obd_mtd_secondary'},
                 'No': {'leaf': ['BOIN-ET', 'STEIN'], 'class': 'Class 8, OBD designs without a utility function'}},
 'obd_mtd_secondary': {'Yes': {'leaf': ['U-BOIN'], 'class': 'Class 10, OBD designs with MTD as a secondary endpoint'},
                       'No': {'goto': 'obd_late_onset'}},
 'obd_late_onset': {'Yes': {'leaf': ['TITE-BOIN12'], 'class': 'Class 7, OBD time-to-event designs'},
                    'No': {'leaf': ['BOIN12', 'EffTox'], 'class': 'Class 9, OBD utility-based designs'}},
 'mtd_modality': {'Single agent': {'goto': 'mtd_prior_info'},
                  'One': {'goto': 'mtd_prior_info'},
                  'Combination': {'goto': 'mtd_comb_target'},
                  'Two': {'goto': 'mtd_comb_target'}},
 'mtd_prior_info': {'Yes': {'leaf': ['iBOIN', 'iKeyboard', 'iCRM'], 'class': 'Class 4, informative-prior designs'},
                    'No': {'goto': 'mtd_tox_multiplicity'}},
 'mtd_tox_multiplicity': {'Single': {'goto': 'mtd_late_onset'},
                          'Multiple/continuous': {'leaf': ['MT-BOIN', 'gBOIN', 'MC-CRM'],
                                                  'class': 'Class 3, multiple or continuous toxicity designs'}},
 'mtd_late_onset': {'A/I < 3': {'leaf': ['BOIN', 'Keyboard', '3+3', 'CRM', 'BMA-CRM', 'EWOC', 'BLRM'],
                                'class': 'Class 1, standard single-agent MTD designs'},
                    'A/I >= 3': {'leaf': ['TITE-BOIN', 'TITE-Keyboard', 'TITE-CRM'],
                                 'class': 'Class 2, time-to-event single-agent MTD designs'}},
 'mtd_comb_target': {'Single MTD': {'leaf': ['BOIN Comb', 'Keyboard Comb'], 'class': 'Class 5, combination single-MTD designs'},
                     'MTD contour': {'leaf': ['Waterfall'], 'class': 'Class 6, combination MTD-contour designs'}}}
ROOT = 'dose_finding_gate'


def normalize(s):
    s = re.sub(r'\s+', ' ', str(s).strip().lower())
    return re.sub('[\u2010\u2011\u2012\u2013\u2014]', '-', s)


def match_branch(node, answer):
    """Name of the branch that an answer selects at a node, or None. Exact match first, then containment."""
    a = normalize(answer or '')
    if not a:
        return None
    for key in TREE[node]:
        if normalize(key) == a:
            return key
    for key in TREE[node]:
        if normalize(key) in a or a in normalize(key):
            return key
    return None


def walk(node_answers):
    """Follow node_answers from the root. Each entry must name the node the walk is currently at and give an
    answer that selects one of its branches. Returns ok, leaf (list of methods), class, error, stopped_at."""
    fail = lambda error, at: {'ok': False, 'leaf': None, 'class': None, 'error': error, 'stopped_at': at}
    if not node_answers:
        return fail('empty node_answers', None)
    current = ROOT
    for i, entry in enumerate(node_answers):
        stated = entry.get('node', '')
        if normalize(stated) != normalize(current):
            return fail(f"step {i}: expected node '{current}', model recorded '{stated}' -- path desyncs from tree", current)
        answer = entry.get('answer')
        if not str(answer or '').strip():
            return fail(f'step {i}: no "answer" given at node \'{current}\'', current)
        key = match_branch(current, answer)
        if key is None:
            return fail(f"step {i}: answer '{answer}' at node '{current}' doesn't match any valid branch", current)
        branch = TREE[current][key]
        if 'leaf' in branch:
            return {'ok': True, 'leaf': branch['leaf'], 'class': branch['class'], 'error': None, 'stopped_at': current}
        current = branch['goto']
    return fail(f"node_answers ended without reaching a leaf (stopped at '{current}', expected more steps)", current)
