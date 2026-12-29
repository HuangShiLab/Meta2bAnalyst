"""A step of a module that cannot run without a grouping, in a plan that names none.

The marker wrappers grouped by a column of the demo dataset ('Visit') when a step named no grouping
column; on a session whose metadata holds no such column the module then failed with "Group column
'Visit' not found" (the sample-data acceptance on the CRC shotgun table, once the planner planned with
the session's metadata in hand and so named no column). The executor now names the session's own grouping
for such a step, disclosed as a correction, or refuses it in one sentence.
"""
import pandas as pd
import pytest

from app.agent.executor import DataValidationFailed, WorkflowExecutor
from app.agent.planner import PlanStep


def _executor(metadata):
    features = pd.DataFrame([[1, 2, 3, 4, 5, 6], [2, 1, 2, 3, 5, 4], [3, 3, 1, 2, 4, 5], [4, 2, 2, 1, 3, 3]],
                            index=[f"taxon{i}" for i in range(4)], columns=[f"S{i}" for i in range(6)])
    metadata.index = features.columns          # samples are matched by the metadata index
    ex = WorkflowExecutor(session_id="s-default-group")
    ex.set_session_data(features, None, metadata)
    return ex


@pytest.mark.parametrize("module", ["microbiome_marker", "metabolome_marker", "permanova", "volcano"])
def test_a_grouping_left_unnamed_is_taken_from_the_session(module):
    metadata = pd.DataFrame({"sample_id": [f"S{i}" for i in range(6)], "Group": ["CRC"] * 3 + ["Control"] * 3})
    ex = _executor(metadata)
    kwargs = {}
    corrections = ex._normalize_step_params(PlanStep(id="s1", module=module, params={}), kwargs)
    assert kwargs["group_column"] == "Group"
    assert {"parameter": "group_column", "from": "(none named)", "to": "Group", "kind": "default_group"} in corrections


def test_the_sessions_time_column_is_the_grouping_when_it_has_one():
    metadata = pd.DataFrame({"subject": ["a", "a", "b", "b", "c", "c"], "day": [0, 14, 0, 14, 0, 14],
                             "Group": ["CRC", "CRC", "Control", "Control", "Control", "CRC"]})
    ex = _executor(metadata)
    kwargs = {}
    ex._normalize_step_params(PlanStep(id="s1", module="microbiome_marker", params={}), kwargs)
    assert kwargs["group_column"] == "day"      # the planner's own default rule: the visit or time column first


def test_a_grouping_named_by_the_plan_is_never_second_guessed():
    metadata = pd.DataFrame({"Visit": [1, 2, 1, 2, 1, 2], "Group": ["CRC"] * 3 + ["Control"] * 3})
    ex = _executor(metadata)
    kwargs = {"group_column": "Group"}
    corrections = ex._normalize_step_params(PlanStep(id="s1", module="microbiome_marker", params={}), kwargs)
    assert kwargs["group_column"] == "Group" and not [c for c in corrections if c["kind"] == "default_group"]


def test_a_session_without_any_grouping_is_refused_in_one_sentence():
    metadata = pd.DataFrame({"age": [30, 40, 50, 60, 70, 80]})
    ex = _executor(metadata)
    with pytest.raises(DataValidationFailed) as refused:
        ex._normalize_step_params(PlanStep(id="s1", module="microbiome_marker", params={}), {})
    assert "names no grouping column" in str(refused.value) and "age" in str(refused.value)


def test_a_module_that_runs_ungrouped_is_left_alone():
    metadata = pd.DataFrame({"Group": ["CRC"] * 3 + ["Control"] * 3})
    ex = _executor(metadata)
    kwargs = {}
    ex._normalize_step_params(PlanStep(id="s1", module="microbiome_alpha", params={}), kwargs)
    assert "group_column" not in kwargs


@pytest.mark.asyncio
async def test_the_marker_step_runs_where_it_failed_on_the_demo_default():
    metadata = pd.DataFrame({"sample_id": [f"S{i}" for i in range(6)], "Group": ["CRC"] * 3 + ["Control"] * 3})
    ex = _executor(metadata)
    result = await ex._execute_step(PlanStep(id="s1", module="microbiome_marker", params={}))
    assert "error" not in result and "'Visit'" not in str(result)
