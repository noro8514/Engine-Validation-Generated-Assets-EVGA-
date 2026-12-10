"""Write the readiness flag catalog from a harness run of the fixtures.

Usage: python -m harness.report runs/<run> [--out docs/warning-flags.md]
"""
import argparse
import json
import re
from pathlib import Path

from harness import flags, make_fixtures

CATEGORIES = {
    "non_manifold_edges": "Non-manifold edges", "holes": "Holes",
    "degenerate_faces": "Degenerate faces", "self_intersections": "Self-intersections",
    "face_count": "Face count", "scale": "Scale", "pivot": "Pivot sanity",
    "uv_material_overlap": "UV / material overlap", "texel_density": "Texel density uniformity",
    "island_count": "Island count", "pbr_coverage": "PBR channel coverage",
    "import_success": "Import success", "lightmap_uvs": "Lightmap UV generation",
    "lod_error": "Auto-LOD geometric error", "collision": "Collision generation quality",
    "render_cost": "Render cost from profiling", "normals": "Normals and winding (extra)",
}


def clean(message, limit=160):
    """Drop local folders and actor ids, so the report shows only what matters."""
    message = re.sub(r"[A-Za-z]:/[^:'\]]*/", "", message)
    message = re.sub(r"StaticMeshActor_UAID_\w+ ", "", message)
    message = message.replace("|", "/")
    return message if len(message) <= limit else message[:limit - 3] + "..."


def fmt(value):
    if isinstance(value, float):
        return f"{value:.3g}"
    if isinstance(value, (list, tuple)):
        return ", ".join(fmt(v) for v in value)
    return str(value)


def build(run):
    records = json.loads((run / "results.json").read_text(encoding="utf-8"))
    config = json.loads((run / "config.json").read_text(encoding="utf-8"))
    by_name = {Path(r["asset"]).stem: r for r in records}
    native_seen = {}
    for r in records:
        for f in r["flags"]:
            if f["kind"] == "native":
                native_seen.setdefault(f["id"], (f, []))[1].append(Path(r["asset"]).stem)

    lines = [
        "# Readiness flags for generated 3D assets",
        "",
        f"Produced by `python -m harness.report` from run `{run.name}`, Unreal Engine "
        f"{config['engine']} (changelist {config['changelist']}), GPU timings on "
        f"{config.get('gpu', 'an unrecorded GPU')}. Each test mesh carries one "
        "planted defect; the tables show what actually happened when Unreal processed it.",
        "",
        "There are two kinds of flag:",
        "",
        "- **Native:** Unreal itself logged a warning or error. These come straight from the engine.",
        "- **Measured:** Unreal stayed silent, so the harness measured the asset and compared the "
        "value with a threshold. The thresholds are starting points, to be tuned on real "
        "generator output.",
        "",
    ]

    caught = sum(not (set(spec[1]) - {f["id"] for f in by_name[n]["flags"]})
                 for n, spec in make_fixtures.FIXTURES.items() if spec[1] and n in by_name)
    planted = sum(1 for spec in make_fixtures.FIXTURES.values() if spec[1])
    controls = [n for n, spec in make_fixtures.FIXTURES.items() if spec[0] == "control"]
    controls_clean = all(not by_name[n]["flags"] for n in controls)
    defective = [n for n, spec in make_fixtures.FIXTURES.items() if spec[1] and n in by_name]
    silent = [n for n in defective if not any(f["kind"] == "native" for f in by_name[n]["flags"])]
    imported = [n for n in defective if by_name[n]["engine"].get("import_succeeded")]
    lines += [f"**Result:** {caught} of {planted} defective test meshes tripped every flag "
              f"expected of them; the clean controls ({', '.join(controls)}) tripped "
              f"{'none' if controls_clean else 'some'}.", "",
              f"**Unreal is mostly silent.** It imported {len(imported)} of the {len(defective)} "
              f"defective meshes, and logged no warning or error at all for {len(silent)} of them: "
              f"{', '.join(f'`{n}`' for n in silent)}. For those, only the measured flags "
              "record the defect.", ""]

    lines += ["## By category", "",
              "| Category | Test mesh | Unreal said | Measured flags | Expected flags caught |",
              "|---|---|---|---|---|"]
    for key, title in CATEGORIES.items():
        for name, (category, expected, _, _) in make_fixtures.FIXTURES.items():
            if category != key or name not in by_name:
                continue
            got = by_name[name]["flags"]
            native = "<br>".join(f"{f['level']}: {clean(f['message'], 110)}" for f in got
                                 if f["kind"] == "native") or "nothing"
            measured = ", ".join(f"`{f['id']}`" for f in got if f["kind"] == "measured") or "-"
            ids = {f["id"] for f in got}
            status = "yes" if set(expected) <= ids else \
                f"**missed {', '.join(sorted(set(expected) - ids))}**"
            lines.append(f"| {title} | `{name}` | {native} | {measured} | {status} |")
            title = ""
    lines.append("")

    lines += ["## Measured flags", "",
              "| Flag | Category | Trips when | Tripped by |", "|---|---|---|---|"]
    for flag_id, (category, rule) in flags.MEASURED.items():
        hits = [f"`{Path(r['asset']).stem}` ({fmt(f['value'])})" for r in records
                for f in r["flags"] if f["id"] == flag_id]
        lines.append(f"| `{flag_id}` | {CATEGORIES.get(category, category)} | {rule} | "
                     f"{', '.join(hits) or 'no test mesh'} |")
    lines.append("")

    lines += ["## Native Unreal messages seen", "",
              "| Flag | Level | Log category | Example message | Test meshes |", "|---|---|---|---|---|"]
    for flag_id, (f, names) in sorted(native_seen.items()):
        lines.append(f"| `{flag_id}` | {f['level']} | {f['category_log']} | "
                     f"{clean(f['message'])} | {', '.join(names)} |")
    lines.append("")

    lines += ["## Thresholds", "", "| Setting | Value |", "|---|---|"]
    lines += [f"| `{k}` | {v:g} |" for k, v in flags.THRESHOLDS.items()]
    lines.append("")
    return "\n".join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("run", type=Path)
    parser.add_argument("--out", type=Path, default=Path("docs/warning-flags.md"))
    args = parser.parse_args()
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(build(args.run), encoding="utf-8")
    print(args.out)


if __name__ == "__main__":
    main()
