"""Runs inside Unreal. Imports each asset in the job and records engine behaviour.

Each result is written as soon as it is ready, so a crash loses only one asset.
"""
import json
import os
import traceback

import unreal

with open(os.environ["EVGA_JOB"], encoding="utf-8") as f:
    JOB = json.load(f)
CFG = JOB["config"]
GS_LOD = unreal.GeometryScriptLODType
SUCCESS = unreal.GeometryScriptOutcomePins.SUCCESS


def read_mesh(asset, lod_type, index=0):
    lod = unreal.GeometryScriptMeshReadLOD()
    lod.set_editor_property("lod_type", lod_type)
    lod.set_editor_property("lod_index", index)
    mesh, outcome = unreal.GeometryScript_AssetUtils.copy_mesh_from_static_mesh_v2(
        asset, unreal.DynamicMesh(), unreal.GeometryScriptCopyMeshFromAssetOptions(), lod)
    if outcome != SUCCESS:
        raise RuntimeError(f"could not read {lod_type} {index}")
    # Stray vertices with no faces would otherwise count as surface in distance().
    return unreal.GeometryScript_MeshRepair.remove_unused_vertices(mesh)


def distance(a, b, diagonal):
    """Two-way surface distance as a fraction of the bounding-box diagonal."""
    _, worst, _, mean, _ = unreal.GeometryScript_MeshComparison.measure_distances_between_meshes(
        a, b, unreal.GeometryScriptMeasureMeshDistanceOptions())
    return {"max_error": worst / diagonal, "mean_error": mean / diagonal}


def imported(asset, editor):
    box = asset.get_bounding_box()
    size = box.max.subtract(box.min)
    area, volume = unreal.GeometryScript_MeshQueries.get_mesh_volume_area(
        read_mesh(asset, GS_LOD.SOURCE_MODEL))
    return {"triangles": asset.get_num_triangles(0),
            "material_slots": editor.get_number_materials(asset),
            "size_cm": [size.x, size.y, size.z],
            "surface_area_cm2": area, "signed_volume_cm3": volume}


def lightmap(asset, editor):
    settings = editor.get_lod_build_settings(asset, 0)
    settings.set_editor_property("generate_lightmap_u_vs", True)
    settings.set_editor_property("src_lightmap_index", 0)
    settings.set_editor_property("dst_lightmap_index", 1)
    editor.set_lod_build_settings(asset, 0, settings)
    mesh = read_mesh(asset, GS_LOD.RENDER_DATA)
    channels = unreal.GeometryScript_MeshQueries.get_num_uv_sets(mesh)
    out = {"uv_channels": channels, "uv_area": 0.0}
    if channels > 1:
        info = unreal.GeometryScript_UVs.get_mesh_uv_size_info(
            mesh, 1, unreal.GeometryScriptMeshSelection())
        out["uv_area"] = info[2]
    return out


def lods(asset, editor, diagonal):
    reductions = []
    for percent in [1.0] + CFG["lod_percents"]:
        r = unreal.StaticMeshReductionSettings()
        r.set_editor_property("percent_triangles", percent)
        reductions.append(r)
    options = unreal.StaticMeshReductionOptions()
    options.set_editor_property("auto_compute_lod_screen_size", True)
    options.set_editor_property("reduction_settings", reductions)
    count = editor.set_lods(asset, options)
    full = read_mesh(asset, GS_LOD.SOURCE_MODEL)
    levels = []
    for i in range(1, max(count, 1)):
        level = {"triangles": asset.get_num_triangles(i)}
        level.update(distance(full, read_mesh(asset, GS_LOD.RENDER_DATA, i), diagonal))
        levels.append(level)
    return {"count": count, "levels": levels}


def collision(asset, editor, diagonal):
    c = CFG["collision"]
    ok = editor.set_convex_decomposition_collisions(
        asset, c["hull_count"], c["max_hull_verts"], c["hull_precision"])
    out = {"call_succeeded": ok, "hulls": editor.get_convex_collision_count(asset)}
    if out["hulls"]:  # Unreal can report success and still create no hulls
        hulls = unreal.GeometryScript_Primitives.append_simple_collision_shapes(
            unreal.DynamicMesh(), unreal.GeometryScriptPrimitiveOptions(), unreal.Transform(),
            unreal.GeometryScript_Collision.get_simple_collision_from_static_mesh(asset),
            unreal.GeometryScriptSimpleCollisionTriangulationOptions())
        out.update(distance(read_mesh(asset, GS_LOD.SOURCE_MODEL), hulls, diagonal))
    return out


def stage(result, name, function, *args):
    """Run one measurement; a failure is recorded and does not stop the others."""
    try:
        result[name] = function(*args)
    except Exception:
        result[name] = None
        result["stage_errors"][name] = traceback.format_exc()


def process(item):
    editor = unreal.get_editor_subsystem(unreal.StaticMeshEditorSubsystem)
    task = unreal.AssetImportTask()
    for key, value in {"filename": item["path"], "destination_path": f"/Game/EVGA/{item['id']}",
                       "automated": True, "async_": False, "save": False}.items():
        task.set_editor_property(key, value)
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    objects = [o for o in task.get_objects() if o]
    meshes = []
    for asset in (o for o in objects if isinstance(o, unreal.StaticMesh)):
        r = {"name": asset.get_name(), "stage_errors": {}}
        nanite = editor.get_nanite_settings(asset)
        r["nanite_on_by_default"] = nanite.get_editor_property("enabled")
        # Off, so LOD 0 is the real mesh and not Nanite's simplified fallback.
        nanite.set_editor_property("enabled", False)
        editor.set_nanite_settings(asset, nanite)
        stage(r, "imported", imported, asset, editor)
        if r["imported"]:
            diagonal = sum(s * s for s in r["imported"]["size_cm"]) ** 0.5 or 1.0
            stage(r, "lightmap", lightmap, asset, editor)
            stage(r, "lods", lods, asset, editor, diagonal)
            stage(r, "collision", collision, asset, editor, diagonal)
        meshes.append(r)
    return {"import_succeeded": bool(meshes),
            "objects": sorted(o.get_class().get_name() for o in objects), "meshes": meshes}


for item in JOB["assets"]:
    unreal.log(f"EVGA_BEGIN {item['id']}")
    with open(item["started"], "w"):
        pass
    try:
        result = process(item)
    except Exception:
        result = {"import_succeeded": False, "harness_error": traceback.format_exc()}
    unreal.log(f"EVGA_END {item['id']}")
    with open(item["result"] + ".tmp", "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    os.replace(item["result"] + ".tmp", item["result"])
    unreal.SystemLibrary.collect_garbage()
