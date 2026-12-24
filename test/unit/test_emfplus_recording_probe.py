"""The GDI+ recording probe calls the flat API with arguments that fit, checked without Windows."""

import ctypes

import pytest


class Function:
    """Stands in for a foreign function: converts the arguments as ctypes would, and succeeds."""

    def __init__(self, name, calls):
        self.name = name
        self.calls = calls
        self.restype = self.argtypes = None

    def __call__(self, *args):
        assert len(args) == len(self.argtypes), self.name
        for kind, value in zip(self.argtypes, args, strict=True):
            kind.from_param(value)
        self.calls.append((self.name, args))
        if self.name == "GdipRecordMetafileFileName":
            with open(args[0], "wb") as target:
                target.write(bytes(108))
        return self.calls.status(self.name)


class Calls(list):
    failing = ()

    def status(self, name):
        return 6 if name in self.failing else 0


class Library:
    def __init__(self, calls):
        self.calls = calls

    def __getattr__(self, name):
        return Function(name, self.calls)


@pytest.fixture
def probe(load_script, monkeypatch, tmp_path):
    calls = Calls()
    monkeypatch.setattr(ctypes, "WinDLL", lambda *args, **options: Library(calls), raising=False)
    module = load_script("probe-windows-emfplus-recording.py")
    monkeypatch.setitem(module["main"].__globals__, "module_versions", dict)
    monkeypatch.chdir(tmp_path)
    return module, calls, tmp_path / module["OUTPUT"]


@pytest.mark.parametrize("version", (1, 2))
def test_every_recording_is_made(probe, capsys, version):
    module, calls, output = probe
    assert module["main"](version) == 0
    assert "FAILED" not in capsys.readouterr().out
    written = {path.name for path in output.glob("*.emf")}
    assert written == {f"{name}.emf" for name, *_ in module["recordings"](version)}
    assert names_of(calls).count("GdipDeleteGraphics") == len(written)


def names_of(calls):
    return [name for name, _ in calls]


def test_every_function_is_called(probe):
    module, calls, _ = probe
    module["main"]()
    assert {name.removeprefix("Gdip") for name in names_of(calls)} >= set(module["SIGNATURES"])


def test_a_failing_scenario_does_not_stop_the_others(probe, capsys):
    module, calls, _ = probe
    calls.failing = {"GdipCreateEffect"}
    assert module["main"]() == 1
    out = capsys.readouterr().out
    failed = out.count("FAILED GdipCreateEffect: NotImplemented")
    assert failed == 2 + sum(name.startswith("image-blur") for name in module["BOUNDS"])
    assert out.count(" bytes") == len(list(module["recordings"](2))) - failed
