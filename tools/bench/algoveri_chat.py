#!/usr/bin/env python3
# Copyright 2026 Open Rattle contributors
# SPDX-License-Identifier: Apache-2.0
"""Optional hosted transport for algoveri.py. Send one text prompt. Do not persist reasoning or session events."""
import json
import os
import subprocess
import sys

SYSTEM = 'Answer the Rattle verification task in the requested fenced format. Use no tools, files or search.'


def complete(client, model):
    env = os.environ.copy()
    for key in ('OPENAI_API_KEY', 'CODEX_API_KEY'):
        env.pop(key, None)
    if client == 'omp':
        cmd = ['omp', '--no-tools', '--no-rules', '--no-context-files', '--no-skills', '--no-extensions',
               '--no-title', '--no-session', '--no-prewalk', '--offline', '--mode', 'json', '--print',
               '--model', 'openai-codex/' + model, '--thinking', 'high', '--system-prompt', SYSTEM]
    elif client == 'codex':
        cmd = ['codex', 'exec', '--ignore-user-config', '--ephemeral', '--skip-git-repo-check', '--json',
               '--sandbox', 'read-only', '--disable', 'shell_tool', '--disable', 'unified_exec',
               '--disable', 'multi_agent', '--disable', 'plugins', '-c', 'web_search="disabled"',
               '-c', 'model_reasoning_effort="high"', '-c', 'developer_instructions=' + json.dumps(SYSTEM),
               '--model', model, '-']
    else:
        raise ValueError('unknown transport')
    raw = subprocess.check_output(cmd, env=env, stdin=sys.stdin, timeout=570)
    events = [json.loads(line) for line in raw.splitlines() if line.strip()]
    if client == 'omp':
        message, = [e['message'] for e in events if e['type'] == 'message_end' and e['message']['role'] == 'assistant']
        if (message['model'] != model or message['provider'] != 'openai-codex' or message['stopReason'] != 'stop'
                or any(c['type'] == 'toolCall' for c in message['content'])):
            raise ValueError('not a single text completion from the requested model')
        usage = message['usage']
        text = ''.join(c['text'] for c in message['content'] if c['type'] == 'text')
        inputs = usage['input'] + usage['cacheRead'] + usage['cacheWrite']
        outputs = usage['output']
    else:
        items = [e['item'] for e in events if e['type'] == 'item.completed']
        if any(item['type'] not in ('agent_message', 'reasoning') for item in items):
            raise ValueError('unexpected tool use')
        text, = [item['text'] for item in items if item['type'] == 'agent_message']
        usage, = [e['usage'] for e in events if e['type'] == 'turn.completed']
        inputs, outputs = usage['input_tokens'], usage['output_tokens']
    return {'model': model, 'answer': text, 'input_tokens': inputs, 'output_tokens': outputs}


if __name__ == '__main__':
    print(json.dumps(complete(*sys.argv[1:])))
