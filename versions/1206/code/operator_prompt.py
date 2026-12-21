"""Load only the bundled operator policy, once per browser session."""
from pathlib import Path
from hashlib import sha256
import os

POLICY = Path(__file__).resolve().parent / 'operator_policy' / 'AGENTS.md'

def compose(contract):
    policy = POLICY.read_text(encoding='utf-8').strip()
    if not policy:
        raise ValueError('Empty desktop operator policy')
    if os.getenv('INPUT_CONTRACT')=='skydive':
        # The remaining sections describe the legacy schema and normalized coordinates.
        policy=policy.partition('## Read the timeline')[0].strip()
    system = contract + '\n\n' + policy
    return system, sha256(system.encode('utf-8')).hexdigest()

def situation(state):
    """Summarize recorded timing without inferring the application's state."""
    start = state['latest']
    end = start.get('after_capture')
    now = state['executor_now']
    def describe(sample):
        if sample is None:
            return 'unknown'
        pos = ','.join(map(str, sample['cursor']))
        button = 'down' if sample['left_down'] else 'up'
        running = sample['running']
        motion = 'no active input' if running is None else f'running #{running}'
        return f'({pos}) {button}, {motion}, finished through #{sample["finished"]}'
    parts = [f'F{state["latest_frame"]} at {state["capture_ms"]}ms, capture start {describe(start)}']
    if end != start:
        parts.append(f'capture end {describe(end)}')
    parts.append('planning unchanged' if now == end else f'planning {describe(now)}')
    updates = [f"#{r['step']} {r['action']['action']} {r['status']}" for r in state['history']
               if r['step'] > start['finished']]
    if updates:
        parts.append('unresolved at capture start or submitted later ' + ', '.join(updates))
    elif state['history']:
        row = state['history'][-1]
        parts.append(f"last input #{row['step']} {row['action']['action']} {row['status']}")
    return '. '.join(parts) + '.'
