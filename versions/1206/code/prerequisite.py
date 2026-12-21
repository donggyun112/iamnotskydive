"""Keep speculative commands separate from the gestures already being delivered."""
import os

def enabled():
    return os.getenv('INPUT_CAUSALITY')=='1'

def pending(rows,cut):
    return [r for r in rows[cut:] if r['status']!='superseded'
            and r['action']['action'] not in ('wait',)]

def describe(rows,cut):
    return [dict(step=r['step'],intent=r['action'].get('intent'),prediction=r['action'].get('prediction'))
            for r in pending(rows,cut)]

def reason(rows,cut,act):
    if act['action'] in ('up','release','done','blocked','inspect','defer'):return
    parents=pending(rows,cut)
    if not parents:return
    intent=lambda a:' '.join(a.get('intent','').lower().split())
    same=any(intent(act) and intent(act)==intent(r['action']) for r in parents)
    if act.get('independent') is True and not same:return
    ids=[r['step'] for r in parents]
    return f"Input {ids} unresolved at capture. Reconsider '{act.get('intent','')}' using a later screen. Do not assume success or repeat the prerequisite."

RULE=""" The unobserved_inputs list includes intended effects without a post-delivery screen. For each proposed input set independent=true only if it remains useful and correct even if every unobserved input and earlier command in this response had no effect or changed the wrong state. Consider mode, focus, selection and destination. Do not select the same target again while its result is unknown. Stream independent work first. For dependent work retain its purpose and use a later view, or end with commands: []. Always release a held button when needed."""
