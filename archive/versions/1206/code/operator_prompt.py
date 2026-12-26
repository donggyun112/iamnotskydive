"""Load only the bundled operator policy, once per browser session."""
from pathlib import Path
from hashlib import sha256
import os

POLICY = Path(__file__).resolve().parent / 'operator_policy' / 'AGENTS.md'

def compose(contract):
    import skydive_prompt
    if skydive_prompt.enabled():
        system=skydive_prompt.system()
        return system,sha256(system.encode('utf-8')).hexdigest()
    policy = POLICY.read_text(encoding='utf-8').strip()
    if not policy:
        raise ValueError('Empty desktop operator policy')
    if os.getenv('INPUT_CONTRACT')=='skydive':
        # The remaining sections describe the legacy schema and normalized coordinates.
        policy=policy.partition('## Read the timeline')[0].strip()
        if os.getenv('QWEN_E')=='1':
            motion=(POLICY.parents[2]/'qwen_motion.md').read_text(encoding='utf-8')
            policy+='\n\n'+motion.partition('Keep observation.visible')[0].strip()
            policy+="""

Locate each control in the latest screenshot and aim at its center. Distinguish the
active work area from the rest of the screen. Keep gestures within the target region.
Send one complete gesture, then end your response to see the result. If the UI is
still updating, request another observation with an empty response.
For example, a click at an illustrative location takes two separate lines:
{"action":"move","x":120,"y":80}
{"action":"click"}
Choose coordinates from the screenshot. Put a real newline after each object."""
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
