"""Import a folder of GLB files into Unreal headlessly and record the results.

Usage: python -m harness.run <folder> [--engine D:/UE5/UE_5.8] [--no-profile]
"""
import argparse
import hashlib
import json
import os
import platform
import re
import statistics
import struct
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

import numpy as np

from harness import flags, mesh_checks

ROOT = Path(__file__).resolve().parent.parent
PINNED_ENGINE = "5.8.4"
CONFIG = {"lod_percents": [0.5, 0.25, 0.125],
          "collision": {"hull_count": 8, "max_hull_verts": 16, "hull_precision": 100000},
          "profile": {"width": 1920, "height": 1080, "warmup_frames": 60, "repeats": 3, "grid": 5}}
PLUGINS = ["PythonScriptPlugin", "EditorScriptingUtilities", "GeometryScripting",
           "Interchange", "InterchangeEditor"]
ISSUE = re.compile(r"(?:\[[^\]]*\]\[[^\]]*\])?(\w+): (Warning|Error): (.*)")
# Passes that draw the mesh itself, as named in Unreal's ProfileGPU table.
MESH_PASSES = re.compile(r"^(PrePass|BasePass$|ShadowDepths$)")


def engine_version(engine):
    v = json.loads((engine / "Engine/Build/Build.version").read_text())
    return f"{v['MajorVersion']}.{v['MinorVersion']}.{v['PatchVersion']}", v["Changelist"]


def log_issues(log):
    """Map asset id to the warnings and errors logged while it was processed,
    and to the last stage it reached (which names the step if Unreal crashed)."""
    issues, stages, current = {}, {}, None
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if mark := re.search(r"EVGA_(BEGIN|END) (\S+)", line):
            current = mark[2] if mark[1] == "BEGIN" else None
            issues.setdefault(mark[2], [])
        elif current and (stage := re.search(r"EVGA_STAGE (\S+)", line)):
            stages[current] = stage[1]
        elif current and (m := ISSUE.match(line)) and m[1] != "LogWindows":  # skip crash dumps
            issues[current].append({"category": m[1], "level": m[2].lower(), "message": m[3]})
    return issues, stages


def gpu_profiles(log):
    """Map asset id to the mesh passes of each ProfileGPU table logged for it."""
    profiles, current, table = {}, None, None
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if mark := re.search(r"EVGA_PROFILE_(BEGIN|END) (\S+)", line):
            current = mark[2] if mark[1] == "BEGIN" else None
            profiles.setdefault(mark[2], [])
        elif current and "GPU Profile for Frame" in line:
            table = {"in_capture": False, "passes": {}}
            profiles[current].append(table["passes"])
        elif current and table and line.count("┃") >= 3:
            columns = line.split("┃")
            name = columns[3].strip()
            cells = [c.strip() for c in columns[2].split("│")]
            if len(cells) < 6 or not cells[0].isdigit():
                continue
            if name.startswith("SceneCapture2D"):
                table["in_capture"] = True
            elif table["in_capture"] and MESH_PASSES.match(name) and name not in table["passes"]:
                table["passes"][name] = {"draws": int(cells[0]), "primitives": int(cells[2]),
                                         "ms": float(cells[5].split()[0])}
    return profiles


def summarise_profile(tables):
    tables = [t for t in tables if t]
    if not tables:
        return None
    totals = [sum(p["ms"] for p in t.values()) for t in tables]
    # Unreal batches identical copies, so draw counts here are not per copy.
    return {"mesh_passes_ms": statistics.median(totals), "samples_ms": totals,
            "copies": CONFIG["profile"]["grid"] ** 2, "passes": tables[-1]}


def lightmap_overlap(path):
    """Overlap of the lightmap UVs Unreal generated, from the file the worker wrote."""
    data = Path(path).read_bytes()
    points, triangles = struct.unpack_from("<II", data)
    uv = np.frombuffer(data, "<f4", 2 * points, 8).reshape(-1, 2).astype(float)
    tri = np.frombuffer(data, "<i4", 3 * triangles, 8 + 8 * points).reshape(-1, 3)
    return mesh_checks.uv_overlap(uv, tri)


def launch(engine, project, args, job, log, results, startup_timeout, asset_timeout):
    """Run the editor once. Returns its exit code, or 'timeout' if it stalled."""
    process = subprocess.Popen(
        [str(engine / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"), str(project), *args,
         f"-abslog={log}", "-unattended", "-nosplash", "-nosound", "-nopause"],
        env={**os.environ, "EVGA_JOB": str(job)},
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    seen, deadline = 0, time.monotonic() + startup_timeout
    try:
        while process.poll() is None:
            count = len(list(results.iterdir()))
            if count != seen:
                seen, deadline = count, time.monotonic() + asset_timeout
            if time.monotonic() > deadline:
                return "timeout"
            time.sleep(0.5)
        return process.returncode
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def run_pass(name, project, args, assets, engine, out, timeouts):
    """Process every asset in a pass. An asset that crashes or stalls Unreal is recorded and skipped."""
    results = out / name
    results.mkdir()
    items = [dict(a, started=str(results / f"{a['id']}.started"),
                  result=str(results / f"{a['id']}.json")) for a in assets]
    failures, logs, pending, attempt = {}, [], items, 0
    while pending:
        job, log = out / f"{name}_job_{attempt}.json", out / f"{name}_{attempt}.log"
        job.write_text(json.dumps({"config": CONFIG, "assets": pending}))
        code = launch(engine, project, args, job, log, results, *timeouts)
        if log.exists():
            logs.append(log)
        unfinished = [a for a in pending if not Path(a["result"]).exists()]
        # The asset that was started but never finished is the one that broke the engine.
        culprit = [a for a in unfinished if Path(a["started"]).exists()]
        if unfinished and not culprit:
            raise SystemExit(f"Unreal exited ({code}) before processing an asset. See {log}")
        for a in culprit:
            failures[a["id"]] = "timeout" if code == "timeout" else f"crash (exit {code})"
        pending = [a for a in unfinished if a not in culprit]
        attempt += 1
    return {a["id"]: a["result"] for a in items}, failures, logs


def make_project(folder, startup_script=None):
    project = folder / "EVGA.uproject"
    folder.mkdir()
    project.write_text(json.dumps({
        "FileVersion": 3, "EngineAssociation": "5.8",
        "Plugins": [{"Name": p, "Enabled": True} for p in PLUGINS]}))
    if startup_script:
        python = folder / "Content/Python"
        python.mkdir(parents=True)
        (python / "init_unreal.py").write_text(startup_script, encoding="utf-8")
    return project


def run(folder, engine, out, profile=True, startup_timeout=900, asset_timeout=600):
    version, changelist = engine_version(engine)
    if version != PINNED_ENGINE:
        raise SystemExit(f"Engine is {version}, but results are pinned to {PINNED_ENGINE}.")
    folder = Path(folder).resolve()
    files = sorted(folder.rglob("*.glb"))
    if not files:
        raise SystemExit(f"No .glb files in {folder}")
    out.mkdir(parents=True)  # fails if it exists, so old runs are never overwritten
    (out / "config.json").write_text(json.dumps({
        "engine": version, "changelist": changelist, "config": CONFIG,
        "thresholds": flags.THRESHOLDS, "python": platform.python_version(),
        "input": str(folder)}, indent=1))

    assets = [{"id": f"a{i:05d}", "path": str(p)} for i, p in enumerate(files)]
    timeouts = (startup_timeout, asset_timeout)
    # Forward slashes, because Unreal reads a backslash before "ue_worker" as an escape.
    worker = (ROOT / "harness/ue_worker.py").as_posix()
    measured, failed, logs = run_pass(
        "engine", make_project(out / "project"), [f"-ExecutePythonScript={worker}", "-nullrhi"],
        assets, engine, out, timeouts)
    issues, stages = {}, {}
    for log in logs:
        found, reached = log_issues(log)
        issues.update(found)
        stages.update(reached)

    profiles, profile_failed = {}, {}
    if profile:
        # The profiler must keep the editor ticking, so it runs as the project's
        # start-up script rather than through -ExecutePythonScript, which quits at once.
        script = (ROOT / "harness/ue_profile.py").read_text(encoding="utf-8")
        _, profile_failed, logs = run_pass(
            "profile", make_project(out / "profile_project", script), ["-RenderOffscreen"],
            assets, engine, out, timeouts)
        for log in logs:
            profiles.update(gpu_profiles(log))
        # GPU timings only compare within one graphics card, so record which one.
        if logs and (gpu := re.search(r"LogRHI:\s+Name: (.+)", logs[0].read_text(errors="replace"))):
            config = json.loads((out / "config.json").read_text())
            config["gpu"] = gpu[1].strip()
            (out / "config.json").write_text(json.dumps(config, indent=1))

    records = []
    for a in assets:
        path = Path(a["path"])
        record = {"asset": path.relative_to(folder).as_posix(), "id": a["id"],
                  "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        try:
            record["source"] = mesh_checks.measure(path)
        except Exception as e:
            record["source"] = {"error": f"{type(e).__name__}: {e}"}
        if a["id"] in failed:
            record["engine"] = {"import_succeeded": False, "engine_failure": failed[a["id"]],
                                "failed_in_stage": stages.get(a["id"])}
        else:
            record["engine"] = json.loads(Path(measured[a["id"]]).read_text(encoding="utf-8"))
        for mesh in record["engine"].get("meshes", []):
            lightmap = mesh.get("lightmap") or {}
            if lightmap.get("uv_file"):
                lightmap["overlap"] = lightmap_overlap(lightmap.pop("uv_file"))
        record["engine"]["log_issues"] = issues.get(a["id"], [])
        if profile:
            record["profile"] = ({"engine_failure": profile_failed[a["id"]]}
                                 if a["id"] in profile_failed
                                 else summarise_profile(profiles.get(a["id"], [])))
        record["flags"] = flags.evaluate(record)
        records.append(record)
    (out / "results.json").write_text(json.dumps(records, indent=1), encoding="utf-8")
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--engine", type=Path, default=Path("D:/UE5/UE_5.8"))
    parser.add_argument("--out", type=Path, help="new folder for this run")
    parser.add_argument("--no-profile", action="store_true",
                        help="skip the GPU profiling pass, which needs a graphics card")
    args = parser.parse_args()
    out = (args.out or ROOT / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")).resolve()
    records = run(args.folder, args.engine, out, profile=not args.no_profile)
    for r in records:
        e = r["engine"]
        status = e.get("engine_failure") or ("imported" if e["import_succeeded"] else "FAILED")
        print(f"{r['asset']:32} {status:20} {', '.join(f['id'] for f in r['flags']) or '-'}")
    print(f"Results: {out / 'results.json'}")


if __name__ == "__main__":
    sys.exit(main())
