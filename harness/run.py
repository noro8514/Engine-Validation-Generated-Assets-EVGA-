"""Import a folder of GLB files into Unreal headlessly and record the results.

Usage: python -m harness.run <folder> [--engine D:/UE5/UE_5.8]
"""
import argparse
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from harness import mesh_checks

ROOT = Path(__file__).resolve().parent.parent
PINNED_ENGINE = "5.8.4"
CONFIG = {"lod_percents": [0.5, 0.25, 0.125],
          "collision": {"hull_count": 8, "max_hull_verts": 16, "hull_precision": 100000}}
PLUGINS = ["PythonScriptPlugin", "EditorScriptingUtilities", "GeometryScripting",
           "Interchange", "InterchangeEditor"]
ISSUE = re.compile(r"(?:\[[^\]]*\]\[[^\]]*\])?(\w+): (Warning|Error): (.*)")


def engine_version(engine):
    v = json.loads((engine / "Engine/Build/Build.version").read_text())
    return f"{v['MajorVersion']}.{v['MinorVersion']}.{v['PatchVersion']}", v["Changelist"]


def log_issues(log):
    """Map asset id to the warnings and errors logged while it was processed."""
    issues, current = {}, None
    for line in log.read_text(encoding="utf-8", errors="replace").splitlines():
        if mark := re.search(r"EVGA_(BEGIN|END) (\S+)", line):
            current = mark[2] if mark[1] == "BEGIN" else None
            issues.setdefault(mark[2], [])
        elif current and (m := ISSUE.match(line)):
            issues[current].append({"category": m[1], "level": m[2].lower(), "message": m[3]})
    return issues


def launch(engine, project, job, log, results, startup_timeout, asset_timeout):
    """Run the editor once. Returns its exit code, or 'timeout' if it stalled."""
    process = subprocess.Popen(
        [str(engine / "Engine/Binaries/Win64/UnrealEditor-Cmd.exe"), str(project),
         # Forward slashes, because Unreal reads a backslash before "ue_worker" as an escape.
         f"-ExecutePythonScript={(ROOT / 'harness/ue_worker.py').as_posix()}", f"-abslog={log}",
         "-unattended", "-nullrhi", "-nosplash", "-nosound", "-nopause"],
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


def run(folder, engine, out, startup_timeout=900, asset_timeout=600):
    version, changelist = engine_version(engine)
    if version != PINNED_ENGINE:
        raise SystemExit(f"Engine is {version}, but results are pinned to {PINNED_ENGINE}.")
    files = sorted(Path(folder).resolve().rglob("*.glb"))
    if not files:
        raise SystemExit(f"No .glb files in {folder}")
    results = out / "engine"
    results.mkdir(parents=True)  # fails if it exists, so old runs are never overwritten
    project = out / "project/EVGA.uproject"
    project.parent.mkdir()
    project.write_text(json.dumps({
        "FileVersion": 3, "EngineAssociation": "5.8",
        "Plugins": [{"Name": p, "Enabled": True} for p in PLUGINS]}))

    assets = [{"id": f"a{i:05d}", "path": str(p),
               "started": str(results / f"a{i:05d}.started"),
               "result": str(results / f"a{i:05d}.json")} for i, p in enumerate(files)]
    (out / "config.json").write_text(json.dumps({
        "engine": version, "changelist": changelist, "config": CONFIG,
        "python": platform.python_version(), "input": str(Path(folder).resolve())}, indent=1))

    failures, issues, pending, attempt = {}, {}, assets, 0
    while pending:
        job, log = out / f"job_{attempt}.json", out / f"unreal_{attempt}.log"
        job.write_text(json.dumps({"config": CONFIG, "assets": pending}))
        code = launch(engine, project, job, log, results, startup_timeout, asset_timeout)
        if log.exists():
            issues.update(log_issues(log))
        unfinished = [a for a in pending if not Path(a["result"]).exists()]
        # The asset that was started but never finished is the one that broke the engine.
        culprit = [a for a in unfinished if Path(a["started"]).exists()]
        if unfinished and not culprit:
            raise SystemExit(f"Unreal exited ({code}) before processing an asset. See {log}")
        for a in culprit:
            failures[a["id"]] = "timeout" if code == "timeout" else f"crash (exit {code})"
        pending = [a for a in unfinished if a not in culprit]
        attempt += 1

    records = []
    for a in assets:
        path = Path(a["path"])
        record = {"asset": path.relative_to(Path(folder).resolve()).as_posix(), "id": a["id"],
                  "sha256": hashlib.sha256(path.read_bytes()).hexdigest()}
        try:
            record["source"] = mesh_checks.measure(path)
        except Exception as e:
            record["source"] = {"error": f"{type(e).__name__}: {e}"}
        if a["id"] in failures:
            record["engine"] = {"import_succeeded": False, "engine_failure": failures[a["id"]]}
        else:
            record["engine"] = json.loads(Path(a["result"]).read_text(encoding="utf-8"))
        record["engine"]["log_issues"] = issues.get(a["id"], [])
        records.append(record)
    (out / "results.json").write_text(json.dumps(records, indent=1), encoding="utf-8")
    return records


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("folder", type=Path)
    parser.add_argument("--engine", type=Path, default=Path("D:/UE5/UE_5.8"))
    parser.add_argument("--out", type=Path, help="new folder for this run")
    args = parser.parse_args()
    out = (args.out or ROOT / "runs" / datetime.now().strftime("%Y%m%d-%H%M%S")).resolve()
    records = run(args.folder, args.engine, out)
    for r in records:
        e = r["engine"]
        status = e.get("engine_failure") or ("imported" if e["import_succeeded"] else "FAILED")
        print(f"{r['asset']:32} {status:20} {len(e['log_issues'])} log issues")
    print(f"Results: {out / 'results.json'}")


if __name__ == "__main__":
    sys.exit(main())
