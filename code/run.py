"""Run the evaluation: five configurations x five models x 617 trials, one output folder per run.

Usage:  python run.py --run 1 [--models a,b] [--configs A,B] [--trials NCT...,NCT...] [--workers 10] [--pools gpt-5=28,o3=8] [--out runs]
        python run.py --run 1 --check        (completeness check only, no model calls)

Needs DATABRICKS_HOST and a Databricks CLI profile (DATABRICKS_PROFILE) with access to the endpoints in models.py.
Writes <out>/run<N>/<model>/<config>/<nct_id>.json. Finished cells are skipped, so the command can be re-run.

Retry policy, identical for every model, configuration and run:
  - no response from the service: retried with back-off, up to 5 tries per output attempt; not counted against the
    model. A cell that still has no response is saved as 'service_error' and is run again on the next start.
  - malformed or empty output: the same prompt is asked again, at most 3 output attempts in total. All are saved.
  - still invalid after 3 attempts: status 'invalid_after_3', scored as wrong.
One leniency: valid JSON followed by stray text is accepted (flag trailing_text_dropped)."""
import argparse, collections, hashlib, json, os, re, subprocess, sys, threading, time
from concurrent.futures import ThreadPoolExecutor
import requests
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from prompts import build_prompt, CASE_ID
from models import MODELS, CONFIGS, TREE_CONFIGS, max_tokens_for
from labels import normalize_label
import tree_walker

MAX_OUTPUT_ATTEMPTS = 3
MAX_SERVICE_TRIES = 5
HOST = os.environ.get('DATABRICKS_HOST', '')
PROFILE = os.environ.get('DATABRICKS_PROFILE', 'DEFAULT')
RATE_LIMIT_MARKERS = ('429', 'RESOURCE_EXHAUSTED', 'rate limit', 'Too Many Requests', 'RateLimitExceeded', 'REQUEST_LIMIT_EXCEEDED')
THROTTLED = collections.Counter()      # model -> rate-limit responses seen
SERVICE_ERRORS = collections.Counter()
_session = requests.Session()
_token = {'value': None, 'at': 0.0, 'ttl': 0, 'lock': threading.Lock()}


def get_token(force=False):
    with _token['lock']:
        if force or not _token['value'] or time.monotonic() - _token['at'] > _token['ttl'] - 300:
            out = subprocess.run(['databricks', 'auth', 'token', '--profile', PROFILE], capture_output=True, text=True, timeout=30)
            data = json.loads(out.stdout)
            _token.update(value=data['access_token'], at=time.monotonic(), ttl=data.get('expires_in', 3600))
        return _token['value']


def call(endpoint, system, user, max_tokens, model=''):
    """One response from the endpoint. Returns (json or None, error, tries). Rate-limit responses are counted and
    retried with back-off without using up a try (after 12 waits one try is used)."""
    payload = {'messages': [{'role': 'system', 'content': system}, {'role': 'user', 'content': user}], 'max_tokens': max_tokens}
    url = f'{HOST}/serving-endpoints/{endpoint}/invocations'
    err, tries, waits = None, 0, 0
    while tries < MAX_SERVICE_TRIES:
        try:
            resp = _session.post(url, json=payload, headers={'Authorization': f'Bearer {get_token()}'}, timeout=240)
        except Exception as e:
            tries += 1; err = f'{type(e).__name__}: {e}'[:500]; SERVICE_ERRORS[model] += 1
            time.sleep(min(60, 5 * 2 ** tries)); continue
        if resp.status_code == 200:
            return resp.json(), None, tries + 1
        text = resp.text
        if resp.status_code == 429 or any(m in text for m in RATE_LIMIT_MARKERS):
            THROTTLED[model] += 1; waits += 1; err = text[:500]
            if waits > 12:
                tries += 1; waits = 0
            time.sleep(min(60, 2 * 2 ** min(waits, 5))); continue
        if resp.status_code in (401, 403):
            get_token(force=True)
        tries += 1; err = text[:500]; SERVICE_ERRORS[model] += 1
        time.sleep(min(60, 5 * 2 ** tries))
    return None, err, tries


def text_of(content):
    """Message content as text (some endpoints return a list of blocks)."""
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        for block in content:
            if isinstance(block, dict) and block.get('type') == 'text':
                return block.get('text', '')
        return ' '.join(str(b) for b in content)
    return '' if content is None else str(content)


def parse_output(content):
    """Returns (dict or None, error, trailing_text_dropped)."""
    if content is None or not str(content).strip():
        return None, 'empty output', False
    text = content.strip()
    m = re.match(r'^```(?:json)?\s*\n(.*)\n```\s*$', text, re.DOTALL)
    text = m.group(1) if m else text
    try:
        obj = json.loads(text, strict=False)
    except json.JSONDecodeError as e:
        if 'Extra data' in str(e):
            try:
                obj, _ = json.JSONDecoder(strict=False).raw_decode(text.lstrip())
                return (obj, None, True) if isinstance(obj, dict) else (None, 'output is not a JSON object', False)
            except json.JSONDecodeError as e2:
                return None, f'parse failed: {e2}', False
        return None, f'parse failed: {e}', False
    if not isinstance(obj, dict):
        return None, 'output is not a JSON object', False
    return obj, None, False


def is_final(path):
    try:
        return json.load(open(path)).get('status') in ('ok', 'invalid_after_3')
    except Exception:
        return False


def run_cell(out_root, run_no, model, config, nct):
    path = f'{out_root}/{model}/{config}/{nct}.json'
    if is_final(path):
        return 'skipped'
    system, user = build_prompt(nct, config)
    endpoint, cap = MODELS[model]['endpoint'], max_tokens_for(model, config)
    out = {'run': run_no, 'model': model, 'config': config, 'nct_id': nct, 'pseudo_id': CASE_ID[nct], 'endpoint': endpoint, 'served_model': None,
           'max_tokens': cap, 'prompt_sha256': hashlib.sha256((system + '\n\n' + user).encode()).hexdigest(), 'status': None,
           'first_attempt_valid': None, 'n_output_attempts': 0, 'trailing_text_dropped': False, 'attempts': [], 'parsed': None,
           'in_scope': None, 'method_top1': None, 'walk': None}
    for a in range(1, MAX_OUTPUT_ATTEMPTS + 1):
        t0 = time.time()
        resp, err, tries = call(endpoint, system, user, cap, model)
        att = {'attempt': a, 'service_tries': tries, 'latency_ms': int((time.time() - t0) * 1000), 'kind': None, 'error': '', 'finish_reason': '', 'usage': None, 'raw_content': None}
        if resp is None:
            att['kind'] = 'service_error'; att['error'] = str(err)[:500]
            out['attempts'].append(att); out['status'] = 'service_error'
            break
        out['n_output_attempts'] = a
        choice = (resp.get('choices') or [{}])[0]
        att['finish_reason'] = choice.get('finish_reason', '')
        att['usage'] = {k: v for k, v in (resp.get('usage') or {}).items() if not isinstance(v, (dict, list))}
        out['served_model'] = resp.get('model')
        att['raw_content'] = text_of((choice.get('message') or {}).get('content'))
        parsed, perr, dropped = parse_output(att['raw_content'])
        if a == 1:
            out['first_attempt_valid'] = parsed is not None
        if parsed is None:
            att['kind'] = 'invalid_output'; att['error'] = perr
            out['attempts'].append(att); out['status'] = 'invalid_after_3'
            continue
        att['kind'] = 'ok'
        out['attempts'].append(att)
        out['status'] = 'ok'; out['parsed'] = parsed; out['trailing_text_dropped'] = dropped
        break
    p = out['parsed']
    if p is not None:
        scope = p.get('scope') if isinstance(p.get('scope'), dict) else {}
        out['in_scope'] = scope.get('in_scope')
        rec = p.get('recommendation') if isinstance(p.get('recommendation'), dict) else {}
        if config in TREE_CONFIGS:
            meth = rec.get('method') if isinstance(rec.get('method'), dict) else {}
            out['method_top1'] = normalize_label(str(meth.get('top_1') or '')) or None
            na = p.get('node_answers')
            if out['in_scope'] and isinstance(na, list) and na and all(isinstance(e, dict) for e in na):
                out['walk'] = tree_walker.walk(na)
        else:
            out['method_top1'] = normalize_label(str(rec.get('top_1') or '')) or None
    os.makedirs(os.path.dirname(path), exist_ok=True)
    json.dump(out, open(path + '.tmp', 'w'), indent=1)
    os.replace(path + '.tmp', path)
    return out['status']


def completeness(out_root, models, configs, ncts):
    count, bad = collections.Counter(), []
    for m in models:
        for c in configs:
            for n in ncts:
                path = f'{out_root}/{m}/{c}/{n}.json'
                if not os.path.exists(path):
                    count['missing'] += 1; bad.append((m, c, n, 'missing')); continue
                o = json.load(open(path)); st = o.get('status')
                count[st] += 1
                if st == 'service_error':
                    bad.append((m, c, n, st))
                if st == 'invalid_after_3' and o.get('n_output_attempts') != MAX_OUTPUT_ATTEMPTS:
                    bad.append((m, c, n, 'invalid without 3 saved attempts'))
    print(f'COMPLETENESS {out_root}: {len(models) * len(configs) * len(ncts)} cells expected; ' + ', '.join(f'{k}={v}' for k, v in sorted(count.items(), key=str)))
    print('COMPLETE' if not bad else f'NOT COMPLETE: {len(bad)} cells need attention, e.g. {bad[:5]}')
    return not bad


if __name__ == '__main__':
    ap = argparse.ArgumentParser()
    ap.add_argument('--run', type=int, required=True)
    ap.add_argument('--models', default=','.join(MODELS))
    ap.add_argument('--configs', default=','.join(CONFIGS))
    ap.add_argument('--trials', default='', help='comma-separated NCT ids; default is all 617')
    ap.add_argument('--workers', type=int, default=10, help='concurrent calls per model')
    ap.add_argument('--pools', default='', help='per-model override of --workers, e.g. gpt-5=28,o3=8')
    ap.add_argument('--out', default=f'{HERE}/../runs', help='folder for raw outputs, kept apart from the released results/')
    ap.add_argument('--check', action='store_true')
    a = ap.parse_args()
    models, configs = a.models.split(','), a.configs.split(',')
    ncts = a.trials.split(',') if a.trials else list(CASE_ID)
    out_root = f'{a.out}/run{a.run}'
    if a.check:
        sys.exit(0 if completeness(out_root, models, configs, ncts) else 1)
    if not HOST:
        sys.exit('set DATABRICKS_HOST')
    todo = {m: [(c, n) for n in ncts for c in configs if not is_final(f'{out_root}/{m}/{c}/{n}.json')] for m in models}
    total = sum(len(v) for v in todo.values())
    print(f'{len(models) * len(configs) * len(ncts)} cells, {total} still to run -> {out_root}', flush=True)
    done, status, lock = collections.Counter(), collections.Counter(), threading.Lock()

    def work(m, c, n):
        try:
            st = run_cell(out_root, a.run, m, c, n)
        except Exception as e:
            st = 'runner_exception'; print(f'{(m, c, n)}: {type(e).__name__}: {e}', flush=True)
        with lock:
            done[m] += 1; status[st] += 1

    size = {m: a.workers for m in models}
    size.update({k: int(v) for k, v in (x.split('=') for x in a.pools.split(',') if x)})
    pools = {m: ThreadPoolExecutor(max_workers=size[m]) for m in models}   # one pool per model
    for m in models:
        for c, n in todo[m]:
            pools[m].submit(work, m, c, n)
    t0 = time.time()
    while sum(done.values()) < total:
        time.sleep(60)
        print(f"[{int(time.time() - t0)}s] {dict(status)} | " + ' | '.join(f'{m}: {done[m]}/{len(todo[m])} throttled={THROTTLED[m]} service_errors={SERVICE_ERRORS[m]}' for m in models), flush=True)
    for p in pools.values():
        p.shutdown()
    print(f'FINISHED {dict(status)} in {int(time.time() - t0)}s', flush=True)
    completeness(out_root, models, configs, ncts)
