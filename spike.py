"""Create commits through the REST Git database API and report how GitHub verifies them.

Environment: REPO (owner/name), TOKEN, LABEL (branch suffix), AUTHOR ("none" or "custom").
"""

import base64
import hashlib
import json
import os
import sys
import urllib.error
import urllib.request

API = os.environ.get('GITHUB_API_URL', 'https://api.github.com')
REPO, TOKEN, LABEL = os.environ['REPO'], os.environ['TOKEN'], os.environ['LABEL']
CUSTOM_AUTHOR = os.environ.get('AUTHOR') == 'custom'


def call(method, path, body=None):
    request = urllib.request.Request(
        f'{API}/repos/{REPO}/{path}', method=method,
        data=None if body is None else json.dumps(body).encode(),
        headers={'Authorization': f'Bearer {TOKEN}', 'Accept': 'application/vnd.github+json',
                 'X-GitHub-Api-Version': '2022-11-28'})
    try:
        with urllib.request.urlopen(request) as response:
            return response.status, json.load(response)
    except urllib.error.HTTPError as error:
        raw = error.read()
        return error.code, json.loads(raw) if raw else {}


def git_sha(kind, data):
    return hashlib.sha1(kind.encode() + b' ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def tree_sha(entries):
    # Flat tree only: git orders plain file names bytewise.
    body = b''.join(mode.lstrip('0').encode() + b' ' + name.encode() + b'\0' + bytes.fromhex(sha)
                    for name, (mode, sha) in sorted(entries.items(), key=lambda item: item[0].encode()))
    return git_sha('tree', body)


def commit(parent, files, deleted, message):
    status, base = call('GET', f'git/commits/{parent}')
    status, tree = call('GET', f'git/trees/{base["tree"]["sha"]}')
    expected = {row['path']: (row['mode'], row['sha']) for row in tree['tree']}
    entries = []
    for path, (mode, data) in files.items():
        status, blob = call('POST', 'git/blobs', {'content': base64.b64encode(data).decode(), 'encoding': 'base64'})
        local = git_sha('blob', data)
        assert blob.get('sha') == local, ('blob', status, blob, local)
        entries.append({'path': path, 'mode': mode, 'type': 'blob', 'sha': local})
        expected[path] = (mode, local)
    for path in deleted:
        entries.append({'path': path, 'mode': '100644', 'type': 'blob', 'sha': None})
        expected.pop(path)
    status, created = call('POST', 'git/trees', {'base_tree': base['tree']['sha'], 'tree': entries})
    body = {'message': message, 'tree': created['sha'], 'parents': [parent]}
    if CUSTOM_AUTHOR:
        body['author'] = {'name': 'Synthetic Person', 'email': 'synthetic@example.invalid'}
    status, made = call('POST', 'git/commits', body)
    return {'commit': made.get('sha'), 'status': status,
            'tree_matches_local_git': created.get('sha') == tree_sha(expected),
            'verification': made.get('verification'), 'author': made.get('author'),
            'committer': made.get('committer')}


def main():
    status, ref = call('GET', 'git/ref/heads/main')
    base = ref['object']['sha']
    first = commit(base, {
        'notes.txt': ('100644', f'synthetic {LABEL}\n'.encode()),
        'tool.sh': ('100755', b'#!/bin/sh\necho synthetic\n'),
        'data.bin': ('100644', bytes(range(256))),
        'link': ('120000', b'notes.txt'),
    }, ['remove-me.txt'], f'Synthetic first commit ({LABEL})\n\nCo-Authored-By: Synthetic <synthetic@example.invalid>\n')
    branch = 'refs/heads/spike-' + LABEL
    status, created = call('POST', 'git/refs', {'ref': branch, 'sha': first['commit']})
    first['create_ref'] = {'status': status, 'message': created.get('message')}
    second = commit(first['commit'], {'notes.txt': ('100644', b'revised\n')}, [], f'Synthetic revision ({LABEL})\n')
    status, moved = call('PATCH', f'git/{branch}', {'sha': second['commit'], 'force': False})
    second['fast_forward_ref'] = {'status': status, 'message': moved.get('message')}
    status, listed = call('GET', f'commits/{first["commit"]}')
    first['author_login'] = (listed.get('author') or {}).get('login')
    first['committer_login'] = (listed.get('committer') or {}).get('login')
    print(json.dumps({'label': LABEL, 'custom_author': CUSTOM_AUTHOR, 'first': first, 'second': second}, indent=2))


if __name__ == '__main__':
    sys.exit(main())
