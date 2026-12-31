"""The three offline renderers must agree on when a week can be inferred."""
import ast
import inspect
import json

import pytest

from test_dashboard_cli import CLI as dashboard, NOW, SCN
from test_gameday_cli import CLI as gameday
from test_report_cli import R as report, no_network


@pytest.fixture(params=[dashboard, gameday, report], ids=["dashboard", "gameday", "report"])
def cli(request):
    return request.param


@pytest.fixture
def render(tmp_path, monkeypatch, no_network):
    """Run with writes enabled, including the decision archive and starter log."""
    monkeypatch.delenv("GRIDIRON_WEEK", raising=False)
    out = tmp_path / "out"
    out.mkdir()
    monkeypatch.setattr(report, "OUTPUTS", out)

    def run(script, *extra):
        args = ["--cache-root", str(tmp_path), "--owner", "fixture_owner", "--write"]
        if script is not report:
            args += ["--now", NOW.isoformat(), "--out-dir", str(out),
                     "--archive-root", str(out / "archive")]
        if script is dashboard:
            args += ["--feed-log", str(out / "feed.csv")]
        return script.main([*args, *extra])

    return run


def snapshot(root, kind, week, *, season=2026, matchup_week=None):
    manifest = SCN.build_scenario(root, "complete")
    path = manifest.file("sleeper_league")
    data = json.loads(path.read_text("utf-8"))
    data["week"] = week if matchup_week is None else matchup_week
    data["state"].update(season=season, week=week, season_type=kind)
    if kind is None:
        del data["state"]["season_type"]
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


@pytest.mark.parametrize("kind,week", [("post", 1), ("off", 0), ("pre", 1)])
def test_outside_regular_season_writes_nothing(cli, render, tmp_path, capsys, kind, week):
    snapshot(tmp_path, kind, week)
    assert render(cli) == 4
    captured = capsys.readouterr()
    lines = (captured.out + captured.err).splitlines()
    assert len(lines) == 1 and kind in lines[0] and "Sleeper" in lines[0]
    assert not list((tmp_path / "out").iterdir())


@pytest.mark.parametrize("kind,week,extra", [
    ("post", 1, ["--week", "3"]), ("regular", 3, []), (None, 3, []), ("unknown", 3, []),
])
def test_week_three_still_renders(cli, render, tmp_path, kind, week, extra):
    snapshot(tmp_path, kind, week)
    assert render(cli, *extra) == 0
    out = tmp_path / "out"
    if cli is report:
        assert "**2026 week 3 (" in (out / "week03_report.md").read_text("utf-8")
        assert (out / "weekly_report_latest.csv").is_file()
    else:
        name = "dashboard" if cli is dashboard else "gameday"
        assert "week 3" in (out / f"week03_{name}.html").read_text("utf-8").lower()
        assert json.loads((out / f"{name}_latest.json").read_text("utf-8"))["week"] == 3


def test_postseason_dispatch_is_explicit_and_still_validated(render, tmp_path, monkeypatch):
    snapshot(tmp_path, "post", 1)
    monkeypatch.setenv("GRIDIRON_WEEK", "3")
    assert render(dashboard) == 0
    assert (tmp_path / "out" / "week03_dashboard.html").is_file()
    monkeypatch.setenv("GRIDIRON_WEEK", "bad")
    with pytest.raises(SystemExit, match="REFUSING"):
        render(dashboard)


@pytest.mark.parametrize("kind,cached", [("post", 1), ("post", 3), ("regular", 3), ("off", 0)])
@pytest.mark.parametrize("bad", ["0", "-1", "23"])
def test_a_week_that_is_not_one_is_refused_and_writes_nothing(
        cli, render, tmp_path, capsys, kind, cached, bad):
    """0 used to mean "no week given", which in the playoffs was week 1 again."""
    snapshot(tmp_path, kind, cached)
    with pytest.raises(SystemExit) as stop:
        render(cli, f"--week={bad}")
    assert stop.value.code == 2
    assert f"--week: '{bad}' is outside weeks 1-22" in capsys.readouterr().err
    assert not list((tmp_path / "out").iterdir())


@pytest.mark.parametrize("asked", [{"explicit_week": 0}, {"explicit_week": None, "dispatched_week": 0}])
@pytest.mark.parametrize("kind", ["regular", "post", None])
def test_a_requested_zero_never_becomes_the_cached_week(asked, kind):
    from gridiron.render_week import resolve_render_week

    assert resolve_render_week({"week": 1, "season_type": kind}, matchup_week=3, **asked) == 0


def test_gameday_matchup_week_is_a_default_not_an_override(render, tmp_path):
    path = snapshot(tmp_path, "post", 1, matchup_week=3)
    assert render(gameday) == 4
    assert not list((tmp_path / "out").iterdir())
    data = json.loads(path.read_text("utf-8"))
    data["state"]["season_type"] = "regular"
    path.write_text(json.dumps(data), encoding="utf-8")
    assert render(gameday) == 0
    assert (tmp_path / "out" / "week03_gameday.html").is_file()


@pytest.mark.parametrize("kind", ["regular", "post"])
def test_season_mismatch_wins(cli, render, tmp_path, capsys, kind):
    snapshot(tmp_path, kind, 1, season=2025)
    assert render(cli) == 2
    assert "season 2025" in capsys.readouterr().err
    assert not list((tmp_path / "out").iterdir())


def test_bad_inputs_are_never_a_season_stop(cli, render, tmp_path, monkeypatch):
    assert render(cli) == 2  # no manifest
    path = snapshot(tmp_path, "post", 1)
    assert render(cli, "--owner", "absent") == 2
    with monkeypatch.context() as patch:
        patch.setattr(cli, "SETTINGS_VERIFIED", False)
        assert render(cli) == 3
    data = json.loads(path.read_text("utf-8"))
    if cli is report:
        path.write_text(json.dumps({**data, "rosters": []}), encoding="utf-8")
        assert render(cli) == 2
    del data["week"], data["state"]["week"]
    path.write_text(json.dumps(data), encoding="utf-8")
    assert render(cli) == 2
    path.write_text('{"state":{"season_type":"post"}', encoding="utf-8")
    with pytest.raises(json.JSONDecodeError):
        render(cli)
    path.unlink()
    assert render(cli) == 2
    assert not list((tmp_path / "out").iterdir())


@pytest.mark.parametrize("kind", ["regular", None, "unknown"])
def test_unusable_week_is_still_a_refusal(cli, render, tmp_path, kind):
    snapshot(tmp_path, kind, 0)
    assert render(cli) == 2
    assert not list((tmp_path / "out").iterdir())


def test_season_over_exit_is_reserved(cli):
    from gridiron.render_week import EXIT_SEASON_OVER

    # Include both branches of the conditional --fail-on-degraded returns.
    returns = [n.value for n in ast.walk(ast.parse(inspect.getsource(cli.main)))
               if isinstance(n, ast.Return)]
    codes = {n.value for value in returns for n in ast.walk(value)
             if isinstance(n, ast.Constant) and isinstance(n.value, int)}
    assert codes == ({0, 2, 3} if cli is gameday else {0, 1, 2, 3})
    assert EXIT_SEASON_OVER == 4 and EXIT_SEASON_OVER not in codes
