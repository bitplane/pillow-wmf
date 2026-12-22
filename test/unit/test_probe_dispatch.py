"""The dispatcher of the reference workflow's probes."""

import os
import sys
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/update-goldens.yml"


@pytest.fixture
def dispatcher(load_script):
    return load_script("run-probe.py")


def test_every_probe_writes_where_its_artifact_is_taken_from(dispatcher):
    for name, probe in dispatcher["PROBES"].items():
        script, *arguments = probe.command()
        source = (ROOT / script).read_text()
        for argument in arguments:
            if argument.startswith("--"):
                assert f'"{argument}"' in source, (name, argument)
        if "--output" in arguments:
            assert arguments[arguments.index("--output") + 1] == probe.output, name
        else:
            assert probe.output is None or probe.tee, name


def test_workflow_choices_dispatch_through_one_step(dispatcher):
    workflow = yaml.safe_load(WORKFLOW.read_text())
    triggers = workflow[True]  # YAML 1.1 reads the ``on`` key as True.
    choices = triggers["workflow_dispatch"]["inputs"]["probe"]["options"]
    assert choices[0] == "none" and set(choices[1:]) == set(dispatcher["PROBES"])
    assert len(choices) == len(set(choices))
    # Pushes still only react to reference inputs; probes need a dispatch.
    assert triggers["push"] == {
        "branches": ["master"],
        "paths": [
            "test/compatibility/wmf/**/*.wmf",
            "test/compatibility/wmf/**/*.png",
            "test/compatibility/emf/**/*.emf",
            "test/compatibility/emf/**/*.png",
        ],
    }
    update = workflow["jobs"]["update"]
    assert "inputs.probe != 'none'" in update["if"]
    assert "needs.preflight.outputs.missing == 'true'" in update["if"]
    runs = [step.get("run", "") for step in update["steps"]]
    assert sum("run-probe.py run" in run for run in runs) == 1
    assert not any("probe-windows-" in run for run in runs)


def test_run_tees_output_and_describe_sets_outputs(dispatcher, monkeypatch, tmp_path, capfd):
    script = tmp_path / "scripts" / "probe.py"
    script.parent.mkdir()
    script.write_text("import sys\nprint('seen', sys.argv[1:])\nsys.exit(3)\n")
    probe = dispatcher["Probe"]("probe.py", ("--output", "out", "-x"), "out")
    monkeypatch.chdir(tmp_path)
    assert dispatcher["run"](probe) == 3
    expected = f"seen ['--output', 'out', '-x']{os.linesep}"
    assert (tmp_path / "out/observations.txt").read_bytes() == expected.encode()
    assert capfd.readouterr().out == expected

    outputs = tmp_path / "github-output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(outputs))
    assert dispatcher["main"](["describe", "text"]) == 0
    assert outputs.read_bytes() == b"artifact=text-probe\nupload-on-failure=false\n"
    assert dispatcher["main"](["describe", "patblt"]) == 0
    assert outputs.read_bytes().endswith(b"artifact=\nupload-on-failure=true\n")
    assert dispatcher["main"](["run", "unknown"]) == 2


def test_printed_probes_run_with_the_current_interpreter(dispatcher, monkeypatch):
    calls = []

    class Completed:
        returncode = 0

    def run(command, check):
        calls.append(command)
        return Completed()

    monkeypatch.setattr(dispatcher["subprocess"], "run", run)
    assert dispatcher["run"](dispatcher["PROBES"]["patblt"]) == 0
    assert calls == [(sys.executable, "scripts/probe-windows-patblt.py")]
