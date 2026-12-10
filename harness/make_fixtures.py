"""Write small GLB files with one known defect each, to check the harness.

Each fixture lists the readiness category it tests and the flags it is meant
to trip, so tests and reports can check that the defect is actually caught.

Usage: python -m harness.make_fixtures [output_dir]
"""
import json
import struct
import sys
import zlib
from pathlib import Path

import numpy as np


# ---------------------------------------------------------------- geometry


def box(grid=16, size=(1, 1, 1), centre=(0, 0, 0)):
    """Closed box with outward winding and six non-overlapping UV islands.

    Vertices are split at box edges, as any UV-unwrapped GLB requires.
    """
    pos, nrm, uv, tri = [], [], [], []
    t = np.linspace(0, 1, grid + 1)
    a, b = (g.ravel() for g in np.meshgrid(t, t, indexing="ij"))
    i, j = (g.ravel() for g in np.meshgrid(range(grid), range(grid), indexing="ij"))
    v0 = i * (grid + 1) + j
    quads = np.stack([v0, v0 + grid + 1, v0 + grid + 2, v0, v0 + grid + 2, v0 + 1], 1)
    for side in range(6):
        axis, sign = side // 2, 1 if side % 2 else -1
        p = np.zeros((len(a), 3))
        p[:, axis] = sign * 0.5
        p[:, (axis + 1) % 3] = a - 0.5
        p[:, (axis + 2) % 3] = b - 0.5
        n = np.zeros_like(p)
        n[:, axis] = sign
        f = quads.reshape(-1, 3)
        cell = np.array([side % 3, side // 3])
        pos.append(p)
        nrm.append(n)
        uv.append((cell + 0.05 + 0.9 * np.stack([a, b], 1)) / [3, 2])
        tri.append((f if sign > 0 else f[:, ::-1]) + side * len(a))
    return {"pos": np.concatenate(pos) * size + centre, "nrm": np.concatenate(nrm),
            "uv": np.concatenate(uv), "tri": np.concatenate(tri), "material": 0}


def sphere(grid=16, bumps=0.0):
    """Box projected onto a sphere; bumps adds high-frequency radial noise."""
    p = box(grid)
    n = p["pos"] / np.linalg.norm(p["pos"], axis=1, keepdims=True)
    radius = 0.5 * (1 + bumps * np.sin(23 * n[:, 0]) * np.sin(19 * n[:, 1]) * np.sin(17 * n[:, 2]))
    p["pos"], p["nrm"] = n * radius[:, None], n
    return p


def spiky(spikes=30):
    """A closed star: 30 sharp spikes on a small sphere, too many for 8 convex hulls."""
    p = box(64)
    n = p["pos"] / np.linalg.norm(p["pos"], axis=1, keepdims=True)
    k = np.arange(spikes) + 0.5
    polar, turn = np.arccos(1 - 2 * k / spikes), np.pi * (1 + 5 ** 0.5) * k
    tips = np.stack([np.cos(turn) * np.sin(polar), np.sin(turn) * np.sin(polar), np.cos(polar)], 1)
    radius = 0.2 + 0.8 * (np.clip(n @ tips.T, 0, 1) ** 200).max(1)
    p["pos"], p["nrm"] = n * radius[:, None], n
    return p


def merge(*prims):
    out, base = dict(prims[0]), 0
    keys = ("pos", "nrm", "uv")
    parts = {k: [] for k in keys + ("tri",)}
    for p in prims:
        for k in keys:
            parts[k].append(p[k])
        parts["tri"].append(p["tri"] + base)
        base += len(p["pos"])
    out.update({k: np.concatenate(v) for k, v in parts.items()})
    return out


def shared_uv_space(p, cells):
    """Shrink a primitive's UVs into one cell of a cells x cells grid."""
    def place(index):
        q = dict(p)
        cell = np.array([index % cells, index // cells])
        q["uv"] = (cell + 0.05 + 0.9 * p["uv"]) / cells
        return q
    return place


# ---------------------------------------------------------------- textures


def png(rgb, size=64):
    """A flat-colour PNG, written with the standard library only."""
    raw = (b"\x00" + bytes(rgb) * size) * size

    def chunk(kind, data):
        return struct.pack(">I", len(data)) + kind + data + struct.pack(
            ">I", zlib.crc32(kind + data))
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", size, size, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


PBR_SLOTS = {"baseColorTexture": (200, 120, 80), "metallicRoughnessTexture": (0, 180, 0),
             "normalTexture": (128, 128, 255), "occlusionTexture": (255, 255, 255),
             "emissiveTexture": (20, 20, 20)}


def textured_material(slots):
    material, images = {"name": "pbr", "pbrMetallicRoughness": {}}, []
    for slot in slots:
        target = material["pbrMetallicRoughness"] if slot in (
            "baseColorTexture", "metallicRoughnessTexture") else material
        target[slot] = {"index": len(images)}
        images.append(png(PBR_SLOTS[slot]))
    if "emissiveTexture" in slots:
        material["emissiveFactor"] = [1, 1, 1]
    return material, images


# ---------------------------------------------------------------- GLB


def model(*prims):
    """A mesh with a full PBR material, so only the material tests lack textures."""
    material, images = textured_material(list(PBR_SLOTS))
    return {"prims": list(prims), "images": images, "materials": [material],
            "patch": None, "bytes_patch": None}


def glb_bytes(m):
    blob, views, accessors = b"", [], []

    def add(data, target=None):
        nonlocal blob
        blob += b"\x00" * (-len(blob) % 4)
        view = {"buffer": 0, "byteOffset": len(blob), "byteLength": len(data)}
        if target:
            view["target"] = target
        views.append(view)
        blob += data
        return len(views) - 1

    def accessor(array, dtype, component, kind, target):
        data = np.ascontiguousarray(array, dtype)
        accessors.append({"bufferView": add(data.tobytes(), target), "componentType": component,
                          "count": data.size if kind == "SCALAR" else len(data), "type": kind})
        return len(accessors) - 1

    primitives = []
    for p in m["prims"]:
        attributes = {}
        for name, key, kind in (("POSITION", "pos", "VEC3"), ("NORMAL", "nrm", "VEC3"),
                                ("TEXCOORD_0", "uv", "VEC2")):
            if p.get(key) is not None:
                attributes[name] = accessor(p[key], "<f4", 5126, kind, 34962)
        position = accessors[attributes["POSITION"]]
        position["min"] = np.nanmin(p["pos"], 0).tolist()
        position["max"] = np.nanmax(p["pos"], 0).tolist()
        prim = {"attributes": attributes,
                "indices": accessor(p["tri"].ravel(), "<u4", 5125, "SCALAR", 34963)}
        if p.get("material") is not None:
            prim["material"] = p["material"]
        if "mode" in p:
            prim["mode"] = p["mode"]
        primitives.append(prim)

    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"mesh": 0, "name": "mesh"}], "materials": m["materials"],
           "meshes": [{"name": "mesh", "primitives": primitives}]}
    if m["images"]:
        doc["images"] = [{"bufferView": add(i), "mimeType": "image/png"} for i in m["images"]]
        doc["textures"] = [{"source": k, "sampler": 0} for k in range(len(m["images"]))]
        doc["samplers"] = [{}]
    doc.update({"buffers": [{"byteLength": len(blob)}], "bufferViews": views,
                "accessors": accessors})
    if m["patch"]:
        m["patch"](doc)
    blob += b"\x00" * (-len(blob) % 4)
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), 0x4E4F534A) + text
    body += struct.pack("<II", len(blob), 0x004E4942) + blob
    data = struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body
    return m["bytes_patch"](data) if m["bytes_patch"] else data


# ---------------------------------------------------------------- fixtures


def _top(p):
    return p["pos"][p["tri"]].mean(1)[:, 2] > p["pos"][:, 2].max() - 1e-6


def f_hole(m):
    p = m["prims"][0]
    c = p["pos"][p["tri"]].mean(1)
    p["tri"] = p["tri"][~((c[:, 2] > 0.499) & (np.abs(c[:, :2]) < 0.25).all(1))]


def f_flipped(m):
    p = m["prims"][0]
    p["tri"], p["nrm"] = p["tri"][:, ::-1], -p["nrm"]


def f_mixed_winding(m):
    p = m["prims"][0]
    top = _top(p)
    p["tri"][top] = p["tri"][top][:, ::-1]


def f_overlapping_uvs(m):
    m["prims"][0]["uv"] = (m["prims"][0]["uv"] * [3, 2]) % 1.0


def f_no_uvs(m):
    m["prims"][0]["uv"] = None


def f_non_manifold(m):
    """A fin standing on an existing edge, giving that edge three faces."""
    p = m["prims"][0]
    edge = p["tri"][_top(p)][0][:2]
    tip = p["pos"][edge].mean(0) + [0, 0, 0.3]
    n = len(p["pos"])
    p["pos"] = np.vstack([p["pos"], p["pos"][edge], tip])
    p["nrm"] = np.vstack([p["nrm"], [[1, 0, 0]] * 3])
    p["uv"] = np.vstack([p["uv"], [[0.001, 0.001], [0.01, 0.001], [0.001, 0.01]]])
    p["tri"] = np.vstack([p["tri"], [n, n + 1, n + 2]])


def f_degenerate(m):
    p = m["prims"][0]
    v = p["tri"][:50, 0]
    p["tri"] = np.vstack([p["tri"], np.stack([v, v, p["tri"][:50, 1]], 1)])


def f_scale(factor):
    def apply(m):
        m["prims"][0]["pos"] = m["prims"][0]["pos"] * factor
    return apply


def f_nan(m):
    m["prims"][0]["pos"][5] = np.nan


def f_off_pivot(m):
    m["prims"][0]["pos"] = m["prims"][0]["pos"] + [50, 0, 0]


def f_self_intersecting(m):
    """A second box pushed halfway into the first, in the same mesh."""
    first, second = (shared_uv_space(m["prims"][0], 2)(k) for k in (0, 1))
    second["pos"] = second["pos"] + [0.5, 0.3, 0.2]
    m["prims"][0] = merge(first, second)


def f_duplicate_faces(m):
    """A copy of the top face with a second material, so two surfaces z-fight."""
    p = m["prims"][0]
    copy_ = dict(p, tri=p["tri"][_top(p)], material=1)
    m["prims"].append(copy_)
    m["materials"].append(dict(m["materials"][0], name="mat2"))


def f_texel_density(m):
    """One face gets a tenth of the texture resolution of the others."""
    p = m["prims"][0]
    top = np.unique(p["tri"][_top(p)])
    centre = p["uv"][top].mean(0)
    p["uv"][top] = centre + (p["uv"][top] - centre) * 0.1


def f_fragmented_uvs(m):
    """Every triangle is its own UV island."""
    p = m["prims"][0]
    cells = int(np.ceil(np.sqrt(len(p["tri"]))))
    corners = np.array([[0.1, 0.1], [0.9, 0.1], [0.1, 0.9]])
    index = np.arange(len(p["tri"]))
    cell = np.stack([index % cells, index // cells], 1)
    p["pos"], p["nrm"] = p["pos"][p["tri"]].reshape(-1, 3), p["nrm"][p["tri"]].reshape(-1, 3)
    p["uv"] = ((cell[:, None, :] + corners[None]) / cells).reshape(-1, 2)
    p["tri"] = np.arange(len(p["pos"])).reshape(-1, 3)


def f_floating_debris(m):
    """100 small boxes scattered around the main object."""
    rng = np.random.default_rng(7)
    shrink = shared_uv_space(box(1), 16)
    debris = []
    for k in range(100):
        piece = shrink(k + 1)
        piece = dict(piece, pos=piece["pos"] * 0.02 + rng.uniform(-1.2, 1.2, 3))
        debris.append(piece)
    main = shared_uv_space(m["prims"][0], 16)(0)
    m["prims"][0] = merge(main, *debris)


def f_collapsed_uvs(m):
    m["prims"][0]["uv"] = np.full_like(m["prims"][0]["uv"], 0.5)


def f_zero_normals(m):
    m["prims"][0]["nrm"] = np.zeros_like(m["prims"][0]["nrm"])


def f_pbr(slots):
    def apply(m):
        m["materials"][0], m["images"] = textured_material(slots)
    return apply


def f_no_material(m):
    m["prims"][0]["material"] = None
    m["images"] = []
    m["patch"] = lambda doc: doc.pop("materials")


def f_bad_texture_ref(m):
    m["materials"][0], m["images"] = textured_material(["baseColorTexture"])
    m["patch"] = lambda doc: doc["textures"][0].update(source=99)


def f_unsupported_extension(m):
    def patch(doc):
        doc["materials"][0]["extensions"] = {"KHR_materials_diffuse_transmission": {
            "diffuseTransmissionFactor": 0.5}}
        doc["extensionsUsed"] = ["KHR_materials_diffuse_transmission"]
    m["patch"] = patch


def f_many_materials(m):
    """48 materials, one per strip of the box, so 48 draw calls."""
    p = m["prims"][0]
    groups = np.array_split(np.arange(len(p["tri"])), 48)
    m["prims"] = [dict(p, tri=p["tri"][g], material=k) for k, g in enumerate(groups)]
    m["materials"] = [dict(m["materials"][0], name=f"mat{k}") for k in range(48)]


def f_points(m):
    m["prims"][0]["mode"] = 0


def f_truncate(m):
    m["bytes_patch"] = lambda data: data[:5000]


def f_invalid_json(m):
    def patch(data):
        size = struct.unpack_from("<I", data, 12)[0]
        return data[:20] + b"{" * size + data[20 + size:]
    m["bytes_patch"] = patch


def f_bin_too_small(m):
    m["patch"] = lambda doc: doc["buffers"][0].update(byteLength=doc["buffers"][0]["byteLength"] + 4096)


def f_no_meshes(m):
    def patch(doc):
        doc["nodes"], doc["meshes"] = [{"name": "empty"}], []
    m["patch"] = patch


# name: (category, flags it should trip, base shape, change)
FIXTURES = {
    "good_cube": ("control", [], box, None),
    "good_sphere": ("control", [], sphere, None),
    "flat_material": ("pbr_coverage", ["pbr_incomplete"], box, f_pbr([])),
    "non_manifold": ("non_manifold_edges", ["non_manifold_edges"], box, f_non_manifold),
    "hole": ("holes", ["open_boundary"], box, f_hole),
    "degenerate": ("degenerate_faces", ["degenerate_faces", "native:degenerate_triangles"], box, f_degenerate),
    "self_intersecting": ("self_intersections", ["self_intersection"], box, f_self_intersecting),
    "high_poly": ("face_count", ["triangle_budget", "gpu_time"], lambda: sphere(128), None),
    "tiny": ("scale", ["scale_out_of_range", "collision_missing"], box, f_scale(0.001)),
    "huge": ("scale", ["scale_out_of_range"], box, f_scale(10000)),
    "off_pivot": ("pivot", ["pivot_outside_bounds"], box, f_off_pivot),
    "overlapping_uvs": ("uv_material_overlap", ["uv_overlap"], box, f_overlapping_uvs),
    "duplicate_faces": ("uv_material_overlap", ["coincident_faces"], box, f_duplicate_faces),
    "texel_density": ("texel_density", ["texel_density_spread"], box, f_texel_density),
    "fragmented_uvs": ("island_count", ["uv_fragmentation"], box, f_fragmented_uvs),
    "floating_debris": ("island_count", ["floating_parts"], box, f_floating_debris),
    "base_color_only": ("pbr_coverage", ["pbr_incomplete"], sphere, f_pbr(["baseColorTexture"])),
    "no_material": ("pbr_coverage", ["pbr_incomplete", "native:no_material"], box, f_no_material),
    "bad_texture_ref": ("pbr_coverage", ["native:invalid_texture"], box, f_bad_texture_ref),
    "unsupported_extension": ("pbr_coverage", ["native:unsupported_extension"], box, f_unsupported_extension),
    "truncated": ("import_success", ["import_failed", "native:invalid_header"], box, f_truncate),
    "invalid_json": ("import_success", ["import_failed", "native:invalid_json"], box, f_invalid_json),
    "bin_too_small": ("import_success", ["native:buffer_too_small"], box, f_bin_too_small),
    "no_meshes": ("import_success", ["import_failed"], box, f_no_meshes),  # Unreal logs nothing
    "points_primitive": ("import_success", ["empty_mesh", "native:unsupported_primitive"], box, f_points),
    "nan_positions": ("import_success", ["native:nan_data"], box, f_nan),
    "no_uvs": ("lightmap_uvs", ["lightmap_unusable"], box, f_no_uvs),
    "collapsed_uvs": ("lightmap_uvs", ["lightmap_unusable"], box, f_collapsed_uvs),
    "bumpy_sphere": ("lod_error", ["lod_error"], lambda: sphere(32, bumps=0.6), None),
    "spiky": ("collision", ["collision_poor_fit"], spiky, None),
    "many_materials": ("render_cost", ["draw_calls"], box, f_many_materials),
    "flipped": ("normals", ["inside_out"], box, f_flipped),
    "mixed_winding": ("normals", ["inconsistent_winding"], box, f_mixed_winding),
    "zero_normals": ("normals", ["zero_normals"], box, f_zero_normals),
}


def build(name):
    _, _, shape, change = FIXTURES[name]
    m = model(shape())
    if change:
        change(m)
    return glb_bytes(m)


def write_all(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name in FIXTURES:
        (out / f"{name}.glb").write_bytes(build(name))
    (out / "fixtures.json").write_text(json.dumps(
        {n: {"category": c, "expected_flags": f} for n, (c, f, _, _) in FIXTURES.items()}, indent=1))
    return out


if __name__ == "__main__":
    print(write_all(sys.argv[1] if len(sys.argv) > 1 else "fixtures"))
