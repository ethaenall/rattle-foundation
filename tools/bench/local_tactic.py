#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""A four-tactic baseline for proposals.py. Talk only to an explicitly named local llama.cpp socket."""
import json
import subprocess
import sys


def prompt(task):
    facts = '\n'.join(f"{f['name']} : {f['text']}" for f in task['facts'])
    lines = ['Fill the last AnTT proof in this Rattle program. Choose one tactic:',
             'grind (reasoning), grind_qf (quantifier-free), omega (linear arithmetic), refl (equality).',
             task['function'], 'Known:', facts, 'Goal: ' + task['message']]
    if task['broken_by']:
        lines.append(task['broken_by']['text'])
    if task['examples']:
        lines.extend(['Examples from other proofs:', *task['examples']])
    if task['previous']:
        lines.append(f"Previous attempt: {task['previous']['term']}. {task['previous']['refused']}")
    return '\n'.join([*lines, task['answer'].rstrip()])


def main():
    request = {'prompt': prompt(json.load(sys.stdin)), 'temperature': 0, 'seed': 1, 'n_predict': 12,
               'grammar': 'root ::= "grind" | "grind_qf" | "omega" | "refl"'}
    reply = subprocess.check_output(['curl', '-q', '-fsS', '--noproxy', '*', '--unix-socket', sys.argv[1],
                                     '--max-time', '110', '-H', 'Content-Type: application/json',
                                     '--data-binary', '@-', 'http://localhost/completion'],
                                    input=json.dumps(request, ensure_ascii=False).encode())
    result = json.loads(reply)
    if result.get('truncated') or result.get('stop_type') == 'limit':
        sys.exit('incomplete prompt or completion')
    print(json.dumps({'proofs/Lib.antt': result['content']}))


if __name__ == '__main__':
    main()
