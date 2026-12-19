from pathlib import Path
def edit(file,a,b):
 p=Path(file);s=p.read_text();assert a in s,a;p.write_text(s.replace(a,b,1))
p=Path('rolling.py')
s=p.read_text()
s=s[:s.index('from scheduling')]+'from incremental import Buffer\n\n'+s[s.index('async def run'):]
s=s[:s.index("        state['provisional_commands']")]+"""        state.update(journal=s.journal.copy(),journal_seq=len(s.journal),future_plan=buf.plan.copy(),plan_version=buf.version,
            active_turns=sorted(int(j.get_name()) for j in active if not j.done() and j!=aio.current_task()))
        s.log('plan',step=i,frames=[f.n],revision=len(s.history),seq=len(s.journal),version=buf.version)
        v.snapshot(i,state,f)
        observe=v.observe_goal
        def read(turn,act):
            clean=dict(act)
            future=clean.pop('future',None)
            observe(turn,clean)
            if isinstance(future,list) and all(isinstance(x,str) for x in future):
                v.future=future
        v.observe_goal=read
        body=c.chat.prepare(i,state)
"""+s[s.index('        body.update'):]
s=s[:s.index('        if not v.count')]+"""        if hasattr(v,'future'):
            buf.update(v,i,v.future)
            if i==buf.version:s.criteria=v.criteria
"""+s[s.index('        s.reported_inputs'):]
p.write_text(s)
edit('watch.py','        self.frames=deque','        self.journal=[]\n        self.frames=deque')
edit('watch.py','        print(json.dumps(record','''        if os.getenv("ROLLING_TRIAL")=="1":
            from incremental import record as append_event
            append_event(self.journal,record)
        print(json.dumps(record''')
edit('watch.py','            self.effects.update(frame,self.history)','''            previous=len(self.effects.changes)
            self.effects.update(frame,self.history)
            if os.getenv("ROLLING_TRIAL")=="1":
                for change in self.effects.changes[previous:]:self.log('visual_effect',**change)''')
edit('freefall_input.py',"    view['history']=[command(row) for row in recent]","    view['history']=rows if 'journal' in state else [command(row) for row in recent]")
edit('integrated_stream.py',"    cmd=node['properties'].pop('command')","""    if compact and os.getenv('ROLLING_TRIAL')=='1':
        observation=node['properties']['observation']
        observation['properties']['future']=dict(type='array',items=dict(type='string'))
        observation['required'].append('future')
    cmd=node['properties'].pop('command')""")
edit('operator_policy/AGENTS.md','Each request contains the current screen, recent commands, pending inputs and feedback. Earlier screenshots and assistant replies are not attached.', '''Each request includes the current screen, full execution_history and chronological journal through journal_seq. The journal records earlier observations, proposals, plan changes, deliveries and effects. Use turn and frame to distinguish delayed observations. A queued proposal references execution_history by input_step. active_turns are unresolved model requests. Never treat old observations or intentions as current facts.''')
edit('operator_policy/AGENTS.md','Read execution_history for recent input records.', '''Read execution_history for all issued inputs. Emit observation.future as a short list of remaining intentions after the immediate commands. Keep the valid prefix of future_plan and replace only the changed suffix. Empty means no future intentions. Future intentions never execute by themselves. Send ready commands once now without waiting for another decision. Check their status before repeating.''')
for name in ('status.py','view29.py','stats.py'):
 p=Path(name);q=Path(name.replace('29','30'));p.rename(q);q.write_text(q.read_text().replace('1129','1130'))
