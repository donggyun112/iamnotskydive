"""Attach observations to earlier forecasts without requiring a verdict."""
from pydantic import BaseModel,ConfigDict

class Forecast(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected:str
    unchanged:str

def batch(history,reported,boundary,frame):
    rows=[]
    for r in history[reported:boundary]:
        forecast=r['action'].get('prediction')
        if not forecast or r['status']=='superseded':continue
        item=dict(proposal_id=r['proposal_id'],input_step=r['step'],delivery=r['status'],
                  prediction=forecast,observed_frame=frame)
        if 'visual_result' in r:item['visual_result']=r['visual_result']
        rows.append(item)
    return rows

def configure(node):
    for cmd in node['properties']['commands']['items']['anyOf']:
        if cmd['properties']['action']['enum'][0] in ('inspect','defer'):continue
        cmd['properties']['prediction']=Forecast.model_json_schema()
        cmd['required'].append('prediction')
