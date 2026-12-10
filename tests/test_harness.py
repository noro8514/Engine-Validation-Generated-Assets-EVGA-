"""Checks that the harness detects the defects planted in the fixtures.

The engine test starts Unreal, so it only runs when EVGA_ENGINE points to an install.
"""
import json
import os
from pathlib import Path

import pytest

from harness import flags, make_fixtures, mesh_checks, run

SOURCE_ONLY = {  # flags decided from the file alone, so testable without Unreal
    "non_manifold_edges", "degenerate_faces", "inside_out", "inconsistent_winding",
    "zero_normals", "uv_overlap", "coincident_faces", "texel_density_spread",
    "uv_fragmentation", "floating_parts", "pbr_incomplete", "missing_uvs",
}


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory):
    return make_fixtures.write_all(tmp_path_factory.mktemp("fixtures"))


def source_flags(path):
    try:
        record = {"source": mesh_checks.measure(path)}
    except ValueError:
        return set()
    return {f["id"] for f in flags.evaluate(record)} & SOURCE_ONLY


@pytest.mark.parametrize("name", make_fixtures.FIXTURES)
def test_source_checks_trip_the_planted_flag(fixtures, name):
    expected = set(make_fixtures.FIXTURES[name][1]) & SOURCE_ONLY
    found = source_flags(fixtures / f"{name}.glb")
    assert expected <= found
    if name.startswith("good_"):
        assert found == set()


def test_broken_files_are_rejected(fixtures):
    for name in ("truncated", "invalid_json", "no_meshes", "points_primitive"):
        with pytest.raises(ValueError):
            mesh_checks.measure(fixtures / f"{name}.glb")


def test_native_messages_are_named():
    issues = [{"category": "LogInterchangeEngine", "level": "error",
               "message": "Invalid mesh data (NAN) was found and changed to zero."},
              {"category": "LogFoo", "level": "warning", "message": "Odd value 3 in 'x'"}]
    assert [f["id"] for f in flags.native_flags(issues)] == [
        "native:nan_data", "native:other:Odd value # in <x>"]


@pytest.mark.parametrize("code, expected", [(3, "crash (exit 3)"), ("timeout", "timeout")])
def test_run_continues_after_engine_failure(fixtures, tmp_path, monkeypatch, code, expected):
    """The second asset takes the engine down; the rest must still be processed."""
    def fake_launch(engine, project, args, job, *_):
        for a in json.loads(job.read_text())["assets"]:
            Path(a["started"]).touch()
            if a["id"] == "a00001":
                return code
            Path(a["result"]).write_text('{"import_succeeded": true}')
        return 0

    monkeypatch.setattr(run, "engine_version", lambda _: (run.PINNED_ENGINE, 0))
    monkeypatch.setattr(run, "launch", fake_launch)
    records = run.run(fixtures, Path("unused"), tmp_path / "run", profile=False)
    assert [r["id"] for r in records if not r["engine"]["import_succeeded"]] == ["a00001"]
    assert records[1]["engine"]["engine_failure"] == expected
    assert "engine_crash" in {f["id"] for f in records[1]["flags"]}


@pytest.mark.skipif("EVGA_ENGINE" not in os.environ, reason="set EVGA_ENGINE to run Unreal")
def test_every_fixture_trips_its_flags_in_unreal(fixtures, tmp_path):
    records = run.run(fixtures, Path(os.environ["EVGA_ENGINE"]), tmp_path / "run")
    tripped = {Path(r["asset"]).stem: {f["id"] for f in r["flags"]} for r in records}
    missed = {name: sorted(set(spec[1]) - tripped[name])
              for name, spec in make_fixtures.FIXTURES.items() if set(spec[1]) - tripped[name]}
    assert missed == {}
    assert tripped["good_cube"] == set() and tripped["good_sphere"] == set()
