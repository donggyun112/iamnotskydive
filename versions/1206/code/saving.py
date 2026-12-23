"""Save only what is new, so that saving costs the same late in a run as at its start."""
import json
import os

class Rows:
    """A list that is saved again and again while it grows. Most of its rows stay the same."""
    def __init__(self):
        self.rows=[]

    def delta(self,rows):
        """What to save now. Keeps the known row objects, so equal copies are not held in memory."""
        changed=[]
        kept=[]
        for i,row in enumerate(rows):
            if i<len(self.rows) and self.rows[i]==row:kept.append(self.rows[i])
            else:
                changed.append([i,row])
                kept.append(row)
        self.rows=kept
        return dict(count=len(rows),changed=changed)

    def apply(self,delta):
        rows=self.rows[:delta['count']]
        for i,row in delta['changed']:rows[i:i+1]=[row]
        self.rows=rows
        return rows

def append(path,data):
    """One line per call, on disk before it returns."""
    with path.open('ab') as f:
        f.write(data+b'\n')
        f.flush()
        os.fsync(f.fileno())

def lines(path):
    """The complete lines. One that was cut off by a crash is removed, so that the next one starts clean."""
    data=path.read_bytes()
    whole=data[:data.rfind(b'\n')+1]
    if len(whole)<len(data):os.truncate(path,len(whole))
    return [json.loads(line) for line in whole.splitlines()]
