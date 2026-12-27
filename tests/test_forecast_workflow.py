"""The scheduled workflow waits for its inputs, tries every comparator and stays red without one."""

import os
import re
import shutil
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


@pytest.mark.parametrize(
    ("now", "waited"),
    [
        ("2026-12-10T23:36:00Z", 8640),  # 00:36 in winter
        ("2026-12-11T01:59:59Z", 1),
        ("2026-12-11T02:00:00Z", None),  # 03:00
        ("2026-12-11T09:46:00Z", None),
        ("2026-12-10T22:46:00Z", None),  # 23:46 the evening before
        ("2026-07-10T22:30:00Z", 9000),  # 00:30 in summer
        ("2026-03-28T23:00:00Z", 7200),  # the shortest night, from midnight
        ("2026-10-24T22:00:00Z", 14400),  # the longest
    ],
)
def test_a_run_soon_after_midnight_waits_until_three_in_the_morning(tmp_path, now, waited):
    """German time, whatever the clock change and the runner's own zone."""
    script = step("Wait for yesterday to be published").split("run: |\n", 1)[1]
    real_date = shutil.which("date")
    stubs = {
        "date": f"""#!/bin/sh
if [ "$1" = -d ]; then
  day=$({real_date} -d "$NOW" +%F)
  exec {real_date} -d "$day ${{2#today }}" "$3"
fi
exec {real_date} -d "$NOW" "$1"
""",
        "sleep": '#!/bin/sh\necho "$1" > "$SLEPT"\n',
    }
    for name, text in stubs.items():
        (tmp_path / name).write_text(text, encoding="utf-8")
        (tmp_path / name).chmod(0o755)
    slept = tmp_path / "slept"
    subprocess.run(
        ["bash", "-e", "-c", textwrap.dedent(script)],
        env={
            "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
            "NOW": now,
            "SLEPT": str(slept),
            "TZ": "UTC",
        },
        check=True,
    )
    assert (int(slept.read_text()) if slept.exists() else None) == waited


def test_the_wait_precedes_every_read_and_fits_the_time_limit():
    text = WORKFLOW.read_text(encoding="utf-8")
    wait = text.index("- name: Wait for yesterday")
    checkout = text.index("- uses: actions/checkout@v4")
    assert wait < checkout < text.index("forecast-attempt start")
    # A queued run was triggered before the one ahead of it committed its issue.
    assert "ref: ${{ github.ref_name }}" in text[checkout:]
    assert int(re.search(r"timeout-minutes: (\d+)", text)[1]) >= 240 + 30
    assert "cancel-in-progress: false" in text
