"""Score the evaluation runs and write every table reported in the paper.

Usage: python score.py [--results ../results] [--runs 1,2,3] [--boot 5000]

Input, under <results>:
  run<N>/<model>/<config>/<nct_id>.json   raw outputs written by run.py. If present, per_cell.csv is rebuilt from them.
  per_cell.csv                            one row per model output. Used as is when there are no raw outputs
                                          (the released results/ folder ships this file only).
Output, under <results>:
  recommendation_task.csv     per model and configuration: the four class-wise metrics with intervals (Tables 2, 4, 5)
  summary_by_config.csv       the same metrics averaged over models, and the always-BOIN-class baseline (Table 1)
  class_accuracy.csv          accuracy within each reference class and outside Class 1
  node_deviation.csv          disagreement with the reference path at each tree node, D and E (Table 6)
  non_dose_finding_task.csv   detection of non-dose-finding trials, A, B and D (Table 7)
  walk_failure_categories.csv, output_validity.csv, token_usage.csv

Task 1, design recommendation (in-scope reference trials): class-wise accuracy, balanced accuracy, macro-F1 and
Cohen's kappa. Every in-scope trial counts; a trial with no usable class prediction (invalid output, called out of
scope, walk failure, method without a class) is scored as the extra class 'NONE', which is never correct.
Task 2, non-dose-finding detection (all trials; configurations A, B and D): the model's in_scope answer against the
reference; non-dose-finding is the positive class. C and E are left out because their resolved inputs are blank for
every non-dose-finding trial, which gives the answer away.
Intervals: percentile bootstrap over trials; with several runs, a run is drawn at random for each resampled trial.
Scoring stops if a run, model and configuration does not hold exactly one output for each of the 617 trials."""
import argparse, collections, csv, glob, json, os, sys
import numpy as np
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import tree_walker
from labels import CLASS_OF
from models import MODELS, CONFIGS

ap = argparse.ArgumentParser()
ap.add_argument('--results', default=f'{HERE}/../results'); ap.add_argument('--runs', default=''); ap.add_argument('--boot', type=int, default=5000)
a = ap.parse_args()
ROOT = a.results
OUT = ROOT
raw_runs = sorted(int(os.path.basename(d)[3:]) for d in glob.glob(f'{ROOT}/run[0-9]*'))
MODELS = list(MODELS)
NDF_CONFIGS = ['A', 'B', 'D']  # non-dose-finding task is reported on these only
ref = {r['nct_id']: r for r in csv.DictReader(open(f'{HERE}/../data/reference_standard.csv'))}


def descendants(node, seen=None):
    seen = seen if seen is not None else set()
    for br in tree_walker.TREE.get(node, {}).values():
        g = br.get('goto')
        if g and g not in seen:
            seen.add(g); descendants(g, seen)
    return seen


def classify_walk(node_answers):
    """Returns (ok, category, detail_node, walk_result)."""
    if not isinstance(node_answers, list) or not node_answers:
        return False, 'W1 no node answers', '', None
    if any(not isinstance(e, dict) for e in node_answers):
        return False, 'W7 malformed node entry', '', None
    try:
        w = tree_walker.walk(node_answers)
    except Exception:
        return False, 'W7 malformed node entry', '', None
    if w['ok']:
        return True, '', '', w
    err = w['error'] or ''
    cur = w.get('stopped_at') or ''
    if 'desyncs' in err:
        i = int(err.split('step ')[1].split(':')[0])
        stated = str(node_answers[i].get('node', ''))
        prev = node_answers[i - 1] if i > 0 else None
        if stated not in tree_walker.TREE:
            return False, 'W4 unknown node name', cur, w
        if prev is not None:
            pn = prev.get('node', '')
            other_gotos = {b.get('goto') for b in tree_walker.TREE.get(pn, {}).values()} - {cur}
            if stated in other_gotos:
                return False, 'W2 took a branch that contradicts its own answer', pn, w
        if stated in descendants(cur):
            return False, 'W3 skipped a node', cur, w
        return False, 'W5 other node-order error', cur, w
    if "doesn't match any valid branch" in err:
        return False, 'W6 answer is not one of the node\'s options', cur, w
    if 'ended without reaching a leaf' in err:
        return False, 'W8 stopped before a leaf', cur, w
    if 'no "answer" given' in err:
        return False, 'W9 no modality answer', cur, w
    return False, 'W5 other node-order error', cur, w


def node_path(node_answers):
    """The model's first recognised answer at each tree node, written like the reference tree_path."""
    canon = {'One': 'Single agent', 'Two': 'Combination'}
    seen = {}
    for e in node_answers if isinstance(node_answers, list) else []:
        node = e.get('node') if isinstance(e, dict) else None
        if isinstance(node, str) and node in tree_walker.TREE and node not in seen:
            key = tree_walker.match_branch(node, e.get('answer'))
            if key:
                seen[node] = canon.get(key, key)
    return ' -> '.join(f'{n}={b}' for n, b in seen.items())


def parse_path(path):
    return dict(part.strip().split('=', 1) for part in (path or '').split(' -> ') if '=' in part)


cells = []
for run in raw_runs:
    for m in MODELS:
        for c in CONFIGS:
            for f in sorted(glob.glob(f'{ROOT}/run{run}/{m}/{c}/*.json')):
                o = json.load(open(f)); g = ref[o['nct_id']]
                ins_ref = g['status'] == 'leaf'
                r = {'run': run, 'model': m, 'config': c, 'nct_id': o['nct_id'], 'ref_in_scope': ins_ref, 'ref_label': g['label_primary'],
                     'ref_class': CLASS_OF.get(g['label_primary'], '') if ins_ref else '', 'status': o['status'], 'first_attempt_valid': o.get('first_attempt_valid'),
                     'n_output_attempts': o.get('n_output_attempts'), 'model_in_scope': o.get('in_scope'), 'outcome': '', 'walk_fail_category': '', 'walk_fail_node': '',
                     'model_method': '', 'pred_class': 'NONE', 'method_in_leaf': '', 'node_path': '',
                     'finish_reasons': '|'.join(str(x.get('finish_reason')) for x in o['attempts']),
                     'prompt_tokens': sum((x.get('usage') or {}).get('prompt_tokens') or 0 for x in o['attempts']),
                     'completion_tokens': sum((x.get('usage') or {}).get('completion_tokens') or 0 for x in o['attempts'])}
                if c in ('D', 'E') and isinstance(o.get('parsed'), dict):
                    r['node_path'] = node_path(o['parsed'].get('node_answers'))
                if o['status'] != 'ok':
                    r['outcome'] = 'F no usable output'
                elif not o.get('in_scope'):
                    r['outcome'] = 'S called out of scope'
                else:
                    meth = o.get('method_top1') or ''
                    if c in ('D', 'E'):
                        ok, cat, node, w = classify_walk((o.get('parsed') or {}).get('node_answers'))
                        if not ok:
                            r['outcome'] = 'W walk failure'; r['walk_fail_category'] = cat; r['walk_fail_node'] = node
                        else:
                            r['model_method'] = meth; r['method_in_leaf'] = meth in (w['leaf'] or [])
                    else:
                        r['model_method'] = meth
                    if not r['outcome']:
                        if meth in CLASS_OF:
                            r['outcome'] = 'OK'; r['pred_class'] = CLASS_OF[meth]
                        else:
                            r['outcome'] = 'M no recognised method'
                cells.append(r)
PER_CELL = f'{OUT}/per_cell.csv'
if cells:
    with open(PER_CELL, 'w', newline='') as f:
        w = csv.DictWriter(f, fieldnames=list(cells[0])); w.writeheader(); w.writerows(cells)
elif not os.path.exists(PER_CELL):
    sys.exit(f'no raw outputs and no per_cell.csv under {ROOT}')
# Everything below is computed from per_cell.csv, so raw outputs and the released table give the same numbers.
cells = list(csv.DictReader(open(PER_CELL, newline='')))
for r in cells:
    r['run'] = int(r['run']); r['ref_in_scope'] = r['ref_in_scope'] == 'True'
    r['first_attempt_valid'] = r['first_attempt_valid'] == 'True'; r['model_in_scope'] = r['model_in_scope'] == 'True'
    r['pred_class'] = int(r['pred_class']) if r['pred_class'].isdigit() else 'NONE'
    r['prompt_tokens'] = int(r['prompt_tokens']); r['completion_tokens'] = int(r['completion_tokens'])
runs = sorted({r['run'] for r in cells})
if a.runs:
    runs = [int(x) for x in a.runs.split(',')]


def class_metrics(y_true, y_pred):
    """accuracy, balanced accuracy (mean recall over reference classes), macro-F1 and kappa over all classes seen."""
    y_true = np.asarray(y_true, dtype=object); y_pred = np.asarray(y_pred, dtype=object)
    n = len(y_true); acc = float(np.mean(y_true == y_pred))
    recalls, f1s = [], []
    for k in sorted(set(y_true), key=str):
        tp = np.sum((y_true == k) & (y_pred == k)); recalls.append(tp / np.sum(y_true == k))
    for k in sorted(set(y_true) | (set(y_pred) - {'NONE'}), key=str):
        tp = np.sum((y_true == k) & (y_pred == k)); fp = np.sum((y_true != k) & (y_pred == k)); fn = np.sum((y_true == k) & (y_pred != k))
        f1s.append(2 * tp / (2 * tp + fp + fn) if 2 * tp + fp + fn else 0.0)
    pe = sum(np.mean(y_true == k) * np.mean(y_pred == k) for k in set(y_true) | set(y_pred))
    kappa = (acc - pe) / (1 - pe) if pe < 1 else 0.0
    return acc, float(np.mean(recalls)), float(np.mean(f1s)), float(kappa)


def binary_metrics(y_true, y_pred):
    y_true = np.asarray(y_true, bool); y_pred = np.asarray(y_pred, bool)
    tp = np.sum(y_true & y_pred); fp = np.sum(~y_true & y_pred); fn = np.sum(y_true & ~y_pred); tn = np.sum(~y_true & ~y_pred)
    rec = tp / (tp + fn) if tp + fn else 0.0; prec = tp / (tp + fp) if tp + fp else 0.0; spec = tn / (tn + fp) if tn + fp else 0.0
    f1 = 2 * prec * rec / (prec + rec) if prec + rec else 0.0
    return float(rec), float(prec), float(f1), float((tp + tn) / len(y_true)), float((rec + spec) / 2)


def boot(fn, truth, pred_by_run, B, rng):
    """truth: array [n]; pred_by_run: array [n_runs, n]. Resample trials; draw a run per resampled trial."""
    n_runs, n = pred_by_run.shape
    stats = []
    for _ in range(B):
        idx = rng.integers(0, n, n); rr = rng.integers(0, n_runs, n)
        stats.append(fn(truth[idx], pred_by_run[rr, idx]))
    s = np.array(stats)
    return np.percentile(s, 2.5, axis=0), np.percentile(s, 97.5, axis=0)


rng = np.random.default_rng(20261203)
idx = collections.defaultdict(dict)
for r in cells:
    idx[(r['model'], r['config'], r['run'])][r['nct_id']] = r
# every run, model and configuration must hold exactly one output per trial
_seen = collections.Counter((r['model'], r['config'], r['run'], r['nct_id']) for r in cells)
if any(v > 1 for v in _seen.values()):
    sys.exit(f'duplicate outputs in {PER_CELL}: {[k for k, v in _seen.items() if v > 1][:3]}')
for _key, _got in idx.items():
    if _key[2] in runs and set(_got) != set(ref):
        sys.exit(f'incomplete: model {_key[0]}, configuration {_key[1]}, run {_key[2]} has {len(_got)} of {len(ref)} trials')
fmt = lambda v, lo, hi: f'{100 * v:.1f} [{100 * lo:.1f}, {100 * hi:.1f}]'
rec_rows, ndf_rows, val_rows, tok_rows, fail_rows, cls_rows, dev_rows = [], [], [], [], [], [], []
means = collections.defaultdict(list)   # config -> per-model metric means
truth_all = None
for m in MODELS:
    for c in CONFIGS:
        have = [run for run in runs if idx.get((m, c, run))]
        if not have:
            continue
        ncts = sorted(set.intersection(*[set(idx[(m, c, run)]) for run in have]))
        ins = [n for n in ncts if ref[n]['status'] == 'leaf']
        # task 1
        if ins:
            truth = np.array([CLASS_OF[ref[n]['label_primary']] for n in ins], dtype=object)
            preds = np.array([[idx[(m, c, run)][n]['pred_class'] for n in ins] for run in have], dtype=object)
            per_run = np.array([class_metrics(truth, p) for p in preds]); mean = per_run.mean(0)
            lo, hi = boot(class_metrics, truth, preds, a.boot, rng)
            oc = collections.Counter(idx[(m, c, run)][n]['outcome'] for run in have for n in ins)
            row = {'model': m, 'config': c, 'runs': len(have), 'in_scope_trials': len(ins)}
            for j, name in enumerate(['class_acc', 'balanced_acc', 'macro_f1', 'kappa']):
                row[name] = fmt(mean[j], lo[j], hi[j]) if name != 'kappa' else f'{mean[j]:.3f} [{lo[j]:.3f}, {hi[j]:.3f}]'
                row[name + '_run_min_max'] = f'{per_run[:, j].min():.3f}-{per_run[:, j].max():.3f}'
            for k in ['OK', 'S called out of scope', 'W walk failure', 'M no recognised method', 'F no usable output']:
                row['n_' + k.split(' ', 1)[0] + '_per_run'] = round(oc[k] / len(have), 1)
            rec_rows.append(row)
            means[c].append(mean); truth_all = truth
            subsets = [(f'class {k}', truth == k) for k in sorted(set(truth))] + [('outside class 1', truth != 1)]
            for name, mask in subsets:
                cls_rows.append({'model': m, 'config': c, 'reference_class': name, 'trials': int(mask.sum()),
                                 'accuracy': round(float(np.mean(preds[:, mask] == truth[mask])), 3)})
            # node-level deviation: usable in-scope outputs, first recognised answer at each node on the reference path
            if c in ('D', 'E'):
                tally = collections.defaultdict(lambda: [0, 0])
                for run in have:
                    for n in ins:
                        r = idx[(m, c, run)][n]
                        if r['status'] != 'ok' or not r['model_in_scope']:
                            continue
                        gold, got = parse_path(ref[n]['tree_path']), parse_path(r['node_path'])
                        for node, branch in gold.items():
                            if node in got:
                                for key in ((node, 'all'), (node, branch)):
                                    tally[key][0] += 1; tally[key][1] += got[node] != branch
                for (node, branch), (k, wrong) in sorted(tally.items()):
                    dev_rows.append({'model': m, 'config': c, 'node': node, 'reference_branch': branch, 'answers': k, 'deviation_rate': round(wrong / k, 3)})
            for (cat, node), k in sorted(collections.Counter((idx[(m, c, run)][n]['walk_fail_category'], idx[(m, c, run)][n]['walk_fail_node']) for run in have for n in ins if idx[(m, c, run)][n]['outcome'] == 'W walk failure').items()):
                fail_rows.append({'model': m, 'config': c, 'category': cat, 'at_node': node, 'trials_per_run': round(k / len(have), 1)})
        # task 2 (unusable output counts as the wrong answer)
        truth2 = np.array([ref[n]['status'] != 'leaf' for n in ncts])
        def pred2(run):
            out = []
            for n, t in zip(ncts, truth2):
                r = idx[(m, c, run)][n]
                out.append((not t) if r['status'] != 'ok' else (not r['model_in_scope']))
            return out
        preds2 = np.array([pred2(run) for run in have])
        if c in NDF_CONFIGS and truth2.any() and (~truth2).any():
            per_run = np.array([binary_metrics(truth2, p) for p in preds2]); mean = per_run.mean(0)
            lo, hi = boot(binary_metrics, truth2, preds2, a.boot, rng)
            row = {'model': m, 'config': c, 'runs': len(have), 'trials': len(ncts), 'non_dose_finding': int(truth2.sum())}
            for j, name in enumerate(['recall', 'precision', 'f1', 'accuracy', 'balanced_acc']):
                row[name] = fmt(mean[j], lo[j], hi[j])
            ndf_rows.append(row)
        allc = [idx[(m, c, run)][n] for run in have for n in ncts]
        val_rows.append({'model': m, 'config': c, 'cells': len(allc), 'first_attempt_valid_pct': round(100 * np.mean([x['first_attempt_valid'] for x in allc]), 2),
                         'valid_after_retries_pct': round(100 * np.mean([x['status'] == 'ok' for x in allc]), 2),
                         'cut_off_at_token_cap': sum('length' in x['finish_reasons'] for x in allc)})
        tok_rows.append({'model': m, 'config': c, 'cells': len(allc), 'prompt_tokens_mean': round(np.mean([x['prompt_tokens'] for x in allc])),
                         'completion_tokens_mean': round(np.mean([x['completion_tokens'] for x in allc])), 'completion_tokens_max': max(x['completion_tokens'] for x in allc)})
# averages over models
sum_rows = [{'config': c, 'models': len(v), **{k: round(float(x), 3) for k, x in zip(['class_acc', 'balanced_acc', 'macro_f1', 'kappa'], np.mean(v, axis=0))}}
            for c, v in means.items()]
if truth_all is not None:
    base = class_metrics(truth_all, np.array([1] * len(truth_all), dtype=object))
    sum_rows.append({'config': 'always-BOIN-class baseline', 'models': '', **{k: round(x, 3) for k, x in zip(['class_acc', 'balanced_acc', 'macro_f1', 'kappa'], base)}})


def model_mean(rows, keys, value, count):
    """Append rows averaging `value` over models (mean of the per-model figures) and summing `count`."""
    groups = collections.defaultdict(list)
    for r in rows:
        groups[tuple(r[k] for k in keys)].append(r)
    return rows + [{'model': 'mean over models', **dict(zip(keys, g)), count: sum(r[count] for r in v) if count != 'trials' else v[0][count],
                    value: round(float(np.mean([r[value] for r in v])), 3)} for g, v in groups.items()]


cls_rows = model_mean(cls_rows, ['config', 'reference_class'], 'accuracy', 'trials')
dev_rows = model_mean(dev_rows, ['config', 'node', 'reference_branch'], 'deviation_rate', 'answers')
for name, data in (('summary_by_config', sum_rows), ('class_accuracy', cls_rows), ('node_deviation', dev_rows), ('recommendation_task', rec_rows), ('non_dose_finding_task', ndf_rows), ('output_validity', val_rows), ('token_usage', tok_rows), ('walk_failure_categories', fail_rows)):
    if data:
        with open(f'{OUT}/{name}.csv', 'w', newline='') as f:
            w = csv.DictWriter(f, fieldnames=list(data[0])); w.writeheader(); w.writerows(data)
print(f'runs {runs}; wrote {OUT}')
for r in rec_rows:
    print(f"{r['model']:17}{r['config']:3} acc {r['class_acc']:20} bal {r['balanced_acc']:20} F1 {r['macro_f1']:20} kappa {r['kappa']}")
