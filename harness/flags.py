"""Turn an asset's measurements and Unreal's log into named readiness flags.

Two kinds of flag:
- native: Unreal itself logged a warning or error that matches a known message.
- measured: Unreal stayed silent, so the harness compares a measurement with a
  threshold. Thresholds are starting points to be tuned against real assets.
"""
import re

# Unreal message -> native flag. Text is from UE 5.8.4 (glTF importer, mesh build, map check).
NATIVE = {
    "degenerate_triangles": r"has primitive with degenerate triangles",
    "no_material": r"primitives with no materials assigned",
    "invalid_texture": r"Invalid texture source index",
    "unsupported_extension": r"Extension (is )?not supported",
    "invalid_header": r"Invalid GLTF header",
    "invalid_json": r"Invalid Json Token|Problem loading JSON",
    "buffer_too_small": r"Buffer from BIN chunk is (too small|missing)",
    "nothing_imported": r"nothing to import",
    "invalid_primitive": r"invalid primitive",
    "nan_data": r"Invalid mesh data \(NAN\)",
    "normals_fallback": r"Normal accessor declared but produced no data",
    "zero_normals": r"nearly zero normals",
    "zero_tangents": r"nearly zero tangents",
    "zero_binormals": r"nearly zero bi-normals",
    "degenerate_tangents": r"degenerate tangent bases",
    "empty_sections": r"element\(s\) with zero triangles",
    "no_collision": r"has no simple or complex collision",
    "invalid_lightmap": r"invalid lightmap settings",
    "nanite_build_failed": r"Failed to build Nanite",
    "unsupported_primitive": r"Primitive Mode.*not supported",
}
# Messages caused by the harness itself, not by the asset.
IGNORED = re.compile(r"FindConsoleObject")

THRESHOLDS = {
    "triangle_budget": 100_000,       # triangles in LOD 0
    "scale_min_cm": 1.0,              # largest side
    "scale_max_cm": 10_000.0,         # largest side (100 m)
    "pivot_outside": 0.05,            # distance outside bounds / diagonal
    "uv_overlap": 0.05,               # share of used texels covered twice
    "texel_density_ratio": 4.0,       # 95th / 5th percentile texels per metre
    "uv_islands_per_triangle": 0.25,
    "self_union_area_loss": 0.01,     # share of surface inside the mesh
    "lightmap_min_area": 0.1,         # share of lightmap UV space used
    "lightmap_overlap": 0.05,
    "lod_mean_error": 0.005,          # at the lowest LOD, / diagonal
    "lod_max_error": 0.05,
    "collision_volume_ratio": 1.5,    # hull volume / mesh volume, closed meshes only
    "draw_calls": 8,                  # material sections in LOD 0, one draw call each
    "gpu_ms": 1.0,                    # depth, base and shadow passes, 25 copies at 1080p
}
PBR_CORE = {"baseColorTexture", "metallicRoughnessTexture", "normalTexture"}

# flag id -> (readiness category, what trips it)
MEASURED = {
    "non_manifold_edges": ("non_manifold_edges", "an edge shared by more than two faces"),
    "open_boundary": ("holes", "an edge with one face, or an open border loop in Unreal"),
    "degenerate_faces": ("degenerate_faces", "a triangle with zero area"),
    "self_intersection": ("self_intersections",
                          f"over {THRESHOLDS['self_union_area_loss']:.0%} of the surface is inside the mesh"),
    "triangle_budget": ("face_count", f"over {THRESHOLDS['triangle_budget']:,} triangles"),
    "scale_out_of_range": ("scale", f"largest side under {THRESHOLDS['scale_min_cm']:g} cm "
                                    f"or over {THRESHOLDS['scale_max_cm'] / 100:g} m"),
    "pivot_outside_bounds": ("pivot", "the pivot lies outside the bounding box"),
    "inside_out": ("normals", "negative volume: faces point inwards"),
    "inconsistent_winding": ("normals", "neighbouring faces wound in opposite directions"),
    "zero_normals": ("normals", "a vertex normal of zero length (Unreal silently recomputes it)"),
    "uv_overlap": ("uv_material_overlap", f"over {THRESHOLDS['uv_overlap']:.0%} of used texels overlap"),
    "coincident_faces": ("uv_material_overlap", "two faces on the same three vertices (z-fighting)"),
    "texel_density_spread": ("texel_density",
                             f"texel density varies more than {THRESHOLDS['texel_density_ratio']:g}x"),
    "uv_fragmentation": ("island_count",
                         f"over {THRESHOLDS['uv_islands_per_triangle']:g} UV islands per triangle"),
    "floating_parts": ("island_count", "a disconnected part with under 1% of the surface"),
    "pbr_incomplete": ("pbr_coverage", "no base colour, metallic-roughness and normal textures"),
    "import_failed": ("import_success", "Unreal created no static mesh"),
    "empty_mesh": ("import_success", "Unreal created a static mesh with no triangles"),
    "engine_crash": ("import_success", "Unreal crashed or stalled while processing the asset"),
    "missing_uvs": ("lightmap_uvs", "no UV channel in the file"),
    "lightmap_unusable": ("lightmap_uvs", f"generated lightmap UVs cover under "
                                          f"{THRESHOLDS['lightmap_min_area']:.0%} or overlap"),
    "lod_error": ("lod_error", f"lowest LOD deviates over {THRESHOLDS['lod_mean_error']:.1%} "
                               f"on average or {THRESHOLDS['lod_max_error']:.0%} at most"),
    "collision_missing": ("collision", "convex decomposition produced no hulls"),
    "collision_poor_fit": ("collision", "convex hulls hold over "
                                        f"{THRESHOLDS['collision_volume_ratio']:g}x the mesh's volume"),
    "draw_calls": ("render_cost", f"over {THRESHOLDS['draw_calls']} draw calls"),
    "gpu_time": ("render_cost", f"over {THRESHOLDS['gpu_ms']} ms of GPU time to draw 25 copies"),
}


def normalise(message):
    """Strip names, paths and numbers, so one kind of message groups together."""
    message = re.sub(r"\[[^\]]*\]|'[^']*'|\"[^\"]*\"|[A-Za-z]:/\S+", "<x>", message)
    return re.sub(r"\d+(\.\d+)?", "#", message).strip()


def native_flags(log_issues):
    found = {}
    for issue in log_issues:
        if IGNORED.search(issue["message"]):
            continue
        name = next((k for k, pattern in NATIVE.items() if re.search(pattern, issue["message"])),
                    None)
        key = f"native:{name}" if name else f"native:other:{normalise(issue['message'])}"
        found.setdefault(key, {"id": key, "kind": "native", "level": issue["level"],
                               "category_log": issue["category"], "message": issue["message"]})
    return list(found.values())


def _get(data, *path):
    for key in path:
        if data is None:
            return None
        data = data[key] if isinstance(data, list) and isinstance(key, int) and key < len(data) \
            else data.get(key) if isinstance(data, dict) else None
    return data


def measured_values(record):
    """The value behind each measured flag, or None where it could not be measured."""
    src, eng, t = record.get("source", {}), record.get("engine", {}), THRESHOLDS
    mesh = _get(eng, "meshes", 0) or {}
    size = _get(mesh, "imported", "size_cm")
    lowest = (_get(mesh, "lods", "levels") or [None])[-1]
    pbr = src.get("pbr") or {}
    uv_islands, triangles = src.get("uv_islands"), src.get("triangles")
    loss = _get(mesh, "topology", "self_union_area_loss")
    hulls = _get(mesh, "collision", "hulls")
    lightmap = mesh.get("lightmap")
    gpu = _get(record, "profile", "mesh_passes_ms")
    return {
        "non_manifold_edges": (src.get("non_manifold_edges"), lambda v: v > 0),
        "open_boundary": ((src.get("boundary_edges"), _get(mesh, "topology", "open_border_loops")),
                          lambda v: any(x for x in v if x)),
        "degenerate_faces": (src.get("degenerate_faces"), lambda v: v > 0),
        "self_intersection": (loss, lambda v: v > t["self_union_area_loss"]),
        "triangle_budget": (_get(mesh, "imported", "triangles"), lambda v: v > t["triangle_budget"]),
        "scale_out_of_range": (max(size) if size else None,
                               lambda v: v < t["scale_min_cm"] or v > t["scale_max_cm"]),
        "pivot_outside_bounds": (_get(mesh, "imported", "pivot_outside"),
                                 lambda v: v > t["pivot_outside"]),
        "inside_out": (src.get("signed_volume_m3") if not src.get("boundary_edges") else None,
                       lambda v: v < 0),
        "inconsistent_winding": (src.get("inconsistent_edges"), lambda v: v > 0),
        "zero_normals": (src.get("zero_normals"), lambda v: v > 0),
        "uv_overlap": (src.get("uv_overlap_fraction"), lambda v: v > t["uv_overlap"]),
        "coincident_faces": (src.get("coincident_faces"), lambda v: v > 0),
        "texel_density_spread": (src.get("texel_density_ratio"),
                                 lambda v: v > t["texel_density_ratio"]),
        "uv_fragmentation": (uv_islands / triangles if uv_islands and triangles else None,
                             lambda v: v > t["uv_islands_per_triangle"]),
        "floating_parts": (src.get("small_parts"), lambda v: v > 0),
        "pbr_incomplete": (pbr.get("texture_slots") if pbr else None,
                           lambda v: not PBR_CORE <= set(v)),
        "import_failed": (eng.get("import_succeeded"), lambda v: not v),
        "empty_mesh": (_get(mesh, "imported", "triangles"), lambda v: v == 0),
        "engine_crash": ((eng.get("engine_failure"), eng.get("failed_in_stage"))
                         if eng.get("engine_failure") else None, lambda v: True),
        "missing_uvs": (src.get("has_uvs"), lambda v: v is False),
        "lightmap_unusable": (
            (lightmap.get("uv_area"), lightmap.get("overlap")) if lightmap else None,
            lambda v: v[0] < t["lightmap_min_area"] or (v[1] or 0) > t["lightmap_overlap"]),
        "lod_error": ((lowest["mean_error"], lowest["max_error"]) if lowest else None,
                      lambda v: v[0] > t["lod_mean_error"] or v[1] > t["lod_max_error"]),
        "collision_missing": (hulls, lambda v: v == 0),
        "collision_poor_fit": (_get(mesh, "collision", "volume_ratio")
                               if _get(mesh, "topology", "closed") else None,
                               lambda v: v > t["collision_volume_ratio"]),
        "draw_calls": (_get(mesh, "imported", "sections"), lambda v: v > t["draw_calls"]),
        "gpu_time": (gpu, lambda v: v > t["gpu_ms"]),
    }


def evaluate(record):
    """All flags an asset trips: native ones from the log, measured ones from thresholds."""
    flags = native_flags(_get(record, "engine", "log_issues") or [])
    for name, (value, trips) in measured_values(record).items():
        if value is not None and trips(value):
            category, rule = MEASURED[name]
            flags.append({"id": name, "kind": "measured", "category": category,
                          "rule": rule, "value": value})
    return flags
