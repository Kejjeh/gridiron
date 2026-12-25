"""The parallel suite runner: no test file is ever left out, and a failing
part fails the run."""
import importlib.util
from types import SimpleNamespace

import pytest

from gridiron.paths import REPO_ROOT


@pytest.fixture
def suite():
    spec = importlib.util.spec_from_file_location("parallel_suite",
                                                  REPO_ROOT / "scripts/ci/parallel_suite.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.mark.parametrize("n,parts", [(1, 4), (4, 4), (91, 4), (7, 1), (5, 0)])
def test_every_file_goes_to_exactly_one_part(suite, n, parts):
    files = [f"tests/test_{i}.py" for i in range(n)]
    groups = suite.split(files, parts)
    assert sorted(f for g in groups for f in g) == sorted(files)
    assert all(groups) and len(groups) == max(1, min(parts, n))


@pytest.mark.parametrize("codes,want", [((0, 0), 0), ((0, 1), 1), ((5, 0), 1), ((-9, 0), 1)])
def test_one_failing_part_fails_the_run_and_shows_its_log(suite, monkeypatch, tmp_path, capsys,
                                                          codes, want):
    (tmp_path / "tests").mkdir()
    for name in ("test_a.py", "test_b.py"):
        (tmp_path / "tests" / name).write_text("", encoding="utf-8")
    left, seen = list(codes), []

    def popen(cmd, *, stdout, **kw):
        code = left.pop(0)
        seen.append(cmd[-1])
        stdout.write(f"boom {code}\n".encode() if code else b"=== 1 passed in 0.1s ===\n")
        return SimpleNamespace(wait=lambda: code)
    monkeypatch.setattr(suite, "REPO", tmp_path)
    monkeypatch.setattr(suite.subprocess, "Popen", popen)
    assert suite.main(["2"]) == want
    out = capsys.readouterr().out
    assert [s.replace("\\", "/") for s in seen] == ["tests/test_a.py", "tests/test_b.py"]
    assert all(f"boom {c}" in out for c in codes if c) and ("PASS" in out) == (want == 0)


def test_no_test_file_at_all_is_a_failure(suite, monkeypatch, tmp_path):
    monkeypatch.setattr(suite, "REPO", tmp_path)
    assert suite.main([]) == 2


def test_a_part_that_stops_early_with_code_0_fails_the_run(suite, monkeypatch, tmp_path, capsys):
    """A real pytest: its first file ends the process, so the second never runs."""
    (tmp_path / "tests").mkdir()
    (tmp_path / "tests/test_a.py").write_text("import os\ndef test_a(): os._exit(0)\n", "utf-8")
    (tmp_path / "tests/test_b.py").write_text("def test_b(): pass\n", "utf-8")
    monkeypatch.setattr(suite, "REPO", tmp_path)
    assert suite.main(["1"]) == 1
    assert "exit 0, but it stopped before the end" in capsys.readouterr().out
    (tmp_path / "tests/test_a.py").write_text("def test_a(): pass\n", "utf-8")
    assert suite.main(["1"]) == 0
