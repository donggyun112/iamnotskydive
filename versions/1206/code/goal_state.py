"""One goal contract shared by all screen-based tasks."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator

class Criterion(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    name:str=Field(min_length=1)
    state:Literal['met','missing','partial','unknown']
    evidence:str=Field(min_length=1)

class GestureReview(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True,strict=True)
    step:int=Field(gt=0)
    outcome:Literal['achieved','not_achieved','uncertain']
    evidence:str=Field(min_length=1)

class Goal(BaseModel):
    model_config=ConfigDict(extra='forbid',str_strip_whitespace=True)
    action:Literal['observe']
    visible:str=Field(min_length=1)
    criteria:list[Criterion]=Field(min_length=1)

    @field_validator('criteria')
    @classmethod
    def unique_names(cls,items):
        if len({c.name for c in items})!=len(items):
            raise ValueError('duplicate criterion')
        return items

    def matches(self,names):
        return not names or [c.name for c in self.criteria]==names

    @property
    def complete(self):
        return all(c.state=='met' for c in self.criteria)

CONTRACT="""
Every response starts with a single observation JSON line. First describe only the visible outcome in the latest full screenshot. Distinguish requested and actual results. Look for absent, partial, clipped or reversed changes. Ignore intentions and delivery receipts as evidence. Give a separate criterion for each requested outcome. Use the exact names and order from criterion_names once set. Reassess every criterion from current pixels, even those previously met. Schema:
{"action":"observe","visible":"brief current screen facts","criteria":[{"name":"short outcome name","state":"missing","evidence":"specific visible clue or absence"}]}
Allowed states: met, missing, partial, unknown. Then stream the next action JSON lines. Only issue done if every criterion is met. If a previous selection has visibly changed and the expected effect is absent, check the control and restore it if appropriate. Do not just repeat ineffective commands. Respect visible boundaries. Use wait when you need evidence for pending actions.
"""


class Progress(Goal):
    # Empty criteria carry no claim of completion.
    criteria:list[Criterion]

    @property
    def complete(self):
        return bool(self.criteria) and super().complete
