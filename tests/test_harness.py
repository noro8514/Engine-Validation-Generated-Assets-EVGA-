"""Checks that the harness detects the defects planted in the fixtures.

The engine test starts Unreal, so it only runs when EVGA_ENGINE points to an install.
"""
import json
import os
from pathlib import Path

import pytest

from harness import make_fixtures, mesh_checks, run

CLEAN = {"non_finite_vertices": 0, "has_uvs": True, "degenerate_faces": 0, "boundary_edges": 0,
         "non_manifold_edges": 0, "inconsistent_edges": 0, "uv_overlap_fraction": 0.0}
EXPECTED = {
    "good_cube": {}, "good_sphere": {}, "flipped": {}, "tiny": {},
    "hole": {"boundary_edges": 32},
    "mixed_winding": {"inconsistent_edges": 64},
    "overlapping_uvs": {"uv_overlap_fraction": 1.0},
    "no_uvs": {"has_uvs": False, "uv_overlap_fraction": None},
    "non_manifold": {"non_manifold_edges": 1, "boundary_edges": 2},
    "degenerate": {"degenerate_faces": 50},
    "nan_positions": {"non_finite_vertices": 1, "boundary_edges": 5},
}


@pytest.fixture(scope="module")
def fixtures(tmp_path_factory):
    return make_fixtures.write_all(tmp_path_factory.mktemp("fixtures"))


@pytest.mark.parametrize("name", EXPECTED)
def test_source_checks_find_only_the_planted_defect(fixtures, name):
    found = mesh_checks.measure(fixtures / f"{name}.glb")
    assert {k: found[k] for k in CLEAN} == {**CLEAN, **EXPECTED[name]}
    assert (found["signed_volume_m3"] < 0) == (name == "flipped")


def test_truncated_file_is_rejected(fixtures):
    with pytest.raises(ValueError):
        mesh_checks.measure(fixtures / "truncated.glb")


@pytest.mark.parametrize("code, expected", [(3, "crash (exit 3)"), ("timeout", "timeout")])
def test_run_continues_after_engine_failure(fixtures, tmp_path, monkeypatch, code, expected):
    """The second asset takes the engine down; the rest must still be processed."""
    def fake_launch(engine, project, job, log, *_):
        for a in json.loads(job.read_text())["assets"]:
            Path(a["started"]).touch()
            if a["id"] == "a00001":
                return code
            Path(a["result"]).write_text('{"import_succeeded": true}')
        return 0

    monkeypatch.setattr(run, "engine_version", lambda _: (run.PINNED_ENGINE, 0))
    monkeypatch.setattr(run, "launch", fake_launch)
    records = run.run(fixtures, Path("unused"), tmp_path / "run")
    assert [r["id"] for r in records if not r["engine"]["import_succeeded"]] == ["a00001"]
    assert records[1]["engine"]["engine_failure"] == expected


@pytest.mark.skipif("EVGA_ENGINE" not in os.environ, reason="set EVGA_ENGINE to run Unreal")
def test_engine_behaviour(fixtures, tmp_path):
    records = run.run(fixtures, Path(os.environ["EVGA_ENGINE"]), tmp_path / "run")
    engine = {Path(r["asset"]).stem: r["engine"] for r in records}
    assert [n for n, e in engine.items() if not e["import_succeeded"]] == ["truncated"]
    mesh = {n: e["meshes"][0] for n, e in engine.items() if e["import_succeeded"]}
    assert all(m["stage_errors"] == {} for m in mesh.values())

    assert mesh["good_cube"]["imported"]["size_cm"] == pytest.approx([100] * 3)
    assert mesh["flipped"]["imported"]["signed_volume_cm3"] < 0
    assert mesh["good_cube"]["lightmap"]["uv_area"] > 0.5
    assert mesh["no_uvs"]["lightmap"]["uv_area"] == 0
    errors = [level["mean_error"] for level in mesh["good_sphere"]["lods"]["levels"]]
    assert 1e-6 < errors[0] < errors[1] < errors[2] < 0.05
    assert mesh["hole"]["lods"]["levels"][0]["max_error"] < 1e-3
    assert mesh["good_cube"]["collision"]["hulls"] == 1
    # Voxel-based decomposition inflates hulls by about half a voxel (1.1% here).
    assert mesh["good_cube"]["collision"]["max_error"] < 0.02
    assert mesh["tiny"]["collision"]["hulls"] == 0
    assert any("NAN" in i["message"] for i in engine["nan_positions"]["log_issues"])
    assert engine["good_cube"]["log_issues"] == []
