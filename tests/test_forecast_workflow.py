"""The scheduled workflow tries every comparator and stays red when one is missing."""

import os
import re
import subprocess
import textwrap
from pathlib import Path

import pytest

WORKFLOW = Path(__file__).parents[1] / ".github" / "workflows" / "forecast.yml"
MODELS = ["naive_previous_day", "naive_previous_week", "naive_similar_day"]


def step(name):
    """One step's text, up to the next step."""
    text = WORKFLOW.read_text(encoding="utf-8")
    return re.split(r"\n      - ", text.split(f"- name: {name}\n", 1)[1], maxsplit=1)[0]


@pytest.mark.parametrize("failing", [[], MODELS[:1], MODELS[1:2], MODELS])
def test_every_comparator_is_tried_and_a_missing_one_fails_the_step(tmp_path, failing):
    script = textwrap.dedent(
        step("Issue the naive comparators on the same inputs").split("run: |\n", 1)[1]
    )
    calls = tmp_path / "calls"
    stub = tmp_path / "gpa"
    stub.write_text(
        '#!/bin/sh\necho "$5" >> "$CALLS"\ncase " $FAILING " in *" $5 "*) exit 1;; esac\n',
        encoding="utf-8",
    )
    stub.chmod(0o755)
    result = subprocess.run(
        ["bash", "-e", "-c", script],
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "CALLS": str(calls),
            "FAILING": " ".join(failing),
            "FORECAST_COMPARATORS": " ".join(MODELS),
            "ATTEMPT_ID": "test",
        },
        check=False,
    )
    assert calls.read_text(encoding="utf-8").split() == MODELS
    assert result.returncode == (1 if failing else 0)


def test_comparators_depend_on_the_model_step_being_reached_not_on_its_success():
    assert "id: forecast\n" in step("Issue the forecast")
    condition = re.search(r"if: (.+)", step("Issue the naive comparators on the same inputs"))
    assert condition is not None
    assert condition[1] == (
        "${{ !cancelled() && (steps.forecast.outcome == 'success' "
        "|| steps.forecast.outcome == 'failure') }}"
    )
    assert "continue-on-error" not in WORKFLOW.read_text(encoding="utf-8")
