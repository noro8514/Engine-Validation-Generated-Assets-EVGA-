"""Runs inside Unreal. Imports each asset in the job and records engine behaviour.

Each result is written as soon as it is ready, so a crash loses only one asset.
"""
import json
import os
import struct
import traceback

import unreal

with open(os.environ["EVGA_JOB"], encoding="utf-8") as f:
    JOB = json.load(f)
CFG = JOB["config"]
GS_LOD = unreal.GeometryScriptLODType
SUCCESS = unreal.GeometryScriptOutcomePins.SUCCESS
Q = unreal.GeometryScript_MeshQueries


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
    mesh = read_mesh(asset, GS_LOD.SOURCE_MODEL)
    area, volume = Q.get_mesh_volume_area(mesh)
    origin = [-box.min.x, -box.min.y, -box.min.z, box.max.x, box.max.y, box.max.z]
    return {"triangles": asset.get_num_triangles(0),
            "sections": asset.get_num_sections(0),
            "material_slots": editor.get_number_materials(asset),
            "size_cm": [size.x, size.y, size.z],
            # How far the pivot lies outside the bounds, as a fraction of the diagonal.
            "pivot_outside": max(0.0, -min(origin)) / (size.length() or 1.0),
            "surface_area_cm2": area, "signed_volume_cm3": volume}


def welded(asset):
    """The imported mesh with UV and normal seams joined, so seams do not read as holes."""
    mesh = read_mesh(asset, GS_LOD.SOURCE_MODEL)
    box = asset.get_bounding_box()
    options = unreal.GeometryScriptWeldEdgesOptions()
    options.set_editor_property("tolerance", box.max.subtract(box.min).length() * 1e-6)
    return unreal.GeometryScript_MeshRepair.weld_mesh_edges(mesh, options)


def topology(asset):
    """Mesh and UV structure as Unreal stores it after import."""
    mesh = welded(asset)
    loops, ambiguous = Q.get_num_open_border_loops(mesh)
    closed, parts = Q.get_is_closed_mesh(mesh), Q.get_num_connected_components(mesh)
    islands, valid = Q.get_num_uv_islands(mesh, 0)
    area, _ = Q.get_mesh_volume_area(mesh)
    options = unreal.GeometryScriptMeshSelfUnionOptions()
    options.set_editor_property("fill_holes", False)
    options.set_editor_property("trim_flaps", False)
    unreal.GeometryScript_MeshBooleans.apply_mesh_self_union(mesh, options)
    union_area, _ = Q.get_mesh_volume_area(mesh)
    return {"open_border_loops": loops, "ambiguous_topology": ambiguous,
            "closed": closed, "parts": parts,
            "uv_islands": islands if valid else None,
            # Surface hidden inside the mesh, removed by a self-union.
            "self_union_area_loss": (area - union_area) / area if area else None}


def materials(asset, editor):
    stats = []
    for slot in range(editor.get_number_materials(asset)):
        material = asset.get_material(slot)
        if material is None:
            stats.append(None)
            continue
        s = unreal.MaterialEditingLibrary.get_statistics(material)
        stats.append({"name": material.get_name(),
                      "pixel_instructions": s.num_pixel_shader_instructions,
                      "vertex_instructions": s.num_vertex_shader_instructions,
                      "samplers": s.num_samplers})
    return stats


def export_uvs(mesh, channel, path):
    """Write one UV channel as a 2D triangle mesh, for measuring overlap outside Unreal."""
    uv_mesh = unreal.DynamicMesh()
    result = unreal.GeometryScript_UVs.copy_mesh_uv_layer_to_mesh(mesh, channel, uv_mesh)
    if not result[-1]:
        return False
    _, points, _ = Q.get_all_vertex_positions(uv_mesh, False)
    _, triangles, _ = Q.get_all_triangle_indices(uv_mesh, True)
    points = unreal.GeometryScript_List.convert_vector_list_to_array(points)
    triangles = unreal.GeometryScript_List.convert_triangle_list_to_array(triangles)
    with open(path, "wb") as f:
        f.write(struct.pack("<II", len(points), len(triangles)))
        f.write(struct.pack(f"<{2 * len(points)}f", *[c for p in points for c in (p.x, p.y)]))
        f.write(struct.pack(f"<{3 * len(triangles)}i",
                            *[c for t in triangles for c in (t.x, t.y, t.z)]))
    return True


def lightmap(asset, editor, uv_file):
    settings = editor.get_lod_build_settings(asset, 0)
    settings.set_editor_property("generate_lightmap_u_vs", True)
    settings.set_editor_property("src_lightmap_index", 0)
    settings.set_editor_property("dst_lightmap_index", 1)
    editor.set_lod_build_settings(asset, 0, settings)
    mesh = read_mesh(asset, GS_LOD.RENDER_DATA)
    channels = Q.get_num_uv_sets(mesh)
    out = {"uv_channels": channels, "uv_area": 0.0, "uv_file": None}
    if channels > 1:
        info = unreal.GeometryScript_UVs.get_mesh_uv_size_info(
            mesh, 1, unreal.GeometryScriptMeshSelection())
        out["uv_area"] = info[2]
        if export_uvs(mesh, 1, uv_file):
            out["uv_file"] = uv_file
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
        # Hull volume over mesh volume: well above 1 means hulls fill empty space.
        _, hull_volume = Q.get_mesh_volume_area(hulls)
        _, mesh_volume = Q.get_mesh_volume_area(welded(asset))
        out["volume_ratio"] = hull_volume / mesh_volume if mesh_volume > 0 else None
    return out


def map_check(asset):
    """Place the mesh in the level and run Unreal's map check, which logs its warnings."""
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
    actor = actors.spawn_actor_from_object(asset, unreal.Vector(0, 0, 0))
    try:
        # Without the world argument, MAP CHECK crashes the editor in this headless mode.
        world = unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
        unreal.SystemLibrary.execute_console_command(world, "MAP CHECK")
    finally:
        actors.destroy_actor(actor)
    return True


def stage(result, name, function, *args):
    """Run one measurement; a failure is recorded and does not stop the others."""
    unreal.log(f"EVGA_STAGE {name}")  # names the step if Unreal crashes in it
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
    unreal.log("EVGA_STAGE import")
    unreal.AssetToolsHelpers.get_asset_tools().import_asset_tasks([task])
    objects = [o for o in task.get_objects() if o]
    meshes = []
    for n, asset in enumerate(o for o in objects if isinstance(o, unreal.StaticMesh)):
        r = {"name": asset.get_name(), "stage_errors": {}}
        nanite = editor.get_nanite_settings(asset)
        r["nanite_on_by_default"] = nanite.get_editor_property("enabled")
        # Off, so LOD 0 is the real mesh and not Nanite's simplified fallback.
        nanite.set_editor_property("enabled", False)
        editor.set_nanite_settings(asset, nanite)
        stage(r, "imported", imported, asset, editor)
        if r["imported"]:
            diagonal = sum(s * s for s in r["imported"]["size_cm"]) ** 0.5 or 1.0
            stage(r, "topology", topology, asset)
            stage(r, "materials", materials, asset, editor)
            stage(r, "lightmap", lightmap, asset, editor, f"{item['result']}.uv1_{n}.bin")
            stage(r, "lods", lods, asset, editor, diagonal)
            stage(r, "collision", collision, asset, editor, diagonal)
            stage(r, "map_check", map_check, asset)
        meshes.append(r)
    return {"import_succeeded": bool(meshes),
            "objects": sorted(o.get_class().get_name() for o in objects),
            "textures": sum(isinstance(o, unreal.Texture) for o in objects),
            "meshes": meshes}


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
