#!/usr/bin/env python3
"""Closed-loop long-context load: N concurrent users, each re-sending its ~131K-token
archive prompt with a fresh nonce prefix (defeats prefix caching, so every request
does a full prefill), max 768 output tokens, until DURATION_S elapses or STOP_FILE
appears. One JSON line per request in OUT. No dependencies."""
import concurrent.futures as cf, gzip, hashlib, json, re, sys, threading, time, urllib.request
from pathlib import Path

URL, MODEL = sys.argv[1], sys.argv[2]
PROMPTS, OUT, DURATION, STOP_FILE = Path(sys.argv[3]), Path(sys.argv[4]), float(sys.argv[5]), Path(sys.argv[6])
USERS = 4
lock = threading.Lock()
deadline = time.monotonic() + DURATION


def stopped():
    return time.monotonic() >= deadline or STOP_FILE.exists()


def chat(label, content, codes):
    payload = {'model': MODEL, 'messages': [{'role': 'user', 'content': content}], 'max_tokens': 768,
               'temperature': 0, 'reasoning_effort': 'none', 'chat_template_kwargs': {'reasoning_effort': 'none'},
               'stream': True, 'stream_options': {'include_usage': True}}
    req = urllib.request.Request(URL + '/v1/chat/completions', data=json.dumps(payload).encode(),
                                 headers={'Content-Type': 'application/json'})
    t0 = time.monotonic(); wall = time.time(); first = None; answer = ''; usage = {}; finish = None; error = None
    try:
        with urllib.request.urlopen(req, timeout=1800) as r:
            for raw in r:
                if not raw.startswith(b'data:'):
                    continue
                body = raw[5:].strip()
                if body == b'[DONE]':
                    break
                x = json.loads(body)
                if x.get('usage'):
                    usage = x['usage']
                for ch in x.get('choices', []):
                    d = ch.get('delta', {})
                    if (d.get('content') or d.get('reasoning') or d.get('reasoning_content')) and first is None:
                        first = time.monotonic() - t0
                    answer += d.get('content') or ''
                    finish = ch.get('finish_reason') or finish
                if STOP_FILE.exists():
                    raise RuntimeError('stop file')
    except Exception as e:
        error = repr(e)
    row = {'label': label, 'start_epoch': wall, 'duration_s': time.monotonic() - t0, 'ttft_s': first,
           'prompt_tokens': usage.get('prompt_tokens'), 'completion_tokens': usage.get('completion_tokens'),
           'finish_reason': finish, 'codes_found': None if error else all(c in answer for c in codes), 'error': error}
    with lock, OUT.open('a') as f:
        f.write(json.dumps(row) + '\n')


def worker(u):
    text = gzip.open(PROMPTS / f'prompt-long-131072-user{u}.txt.gz', 'rt').read()
    codes = [re.search(r'Verification ANCHOR_' + k + r': ([0-9a-f]+)\.', text)[1] for k in 'ABC']
    i = 0
    while not stopped():
        nonce = hashlib.sha256(f'spark-chill-{time.time()}-{u}-{i}'.encode()).hexdigest()[:16]
        chat(f'user{u}-iter{i}', f'Independent request {nonce}. User {u}, iteration {i}.\n' + text, codes)
        i += 1


with cf.ThreadPoolExecutor(USERS) as pool:
    list(pool.map(worker, range(USERS)))
