"""Mesh, UV and material measurements taken from the source GLB, outside the engine."""
import json
import struct

import numpy as np
from scipy.sparse import coo_matrix
from scipy.sparse.csgraph import connected_components

DTYPES = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}
PBR_SLOTS = ("baseColorTexture", "metallicRoughnessTexture", "normalTexture",
             "occlusionTexture", "emissiveTexture")


def _node_matrix(node):
    if "matrix" in node:
        return np.array(node["matrix"], float).reshape(4, 4).T
    x, y, z, w = node.get("rotation", [0, 0, 0, 1])
    out = np.eye(4)
    out[:3, :3] = np.array([
        [1 - 2 * (y * y + z * z), 2 * (x * y - z * w), 2 * (x * z + y * w)],
        [2 * (x * y + z * w), 1 - 2 * (x * x + z * z), 2 * (y * z - x * w)],
        [2 * (x * z - y * w), 2 * (y * z + x * w), 1 - 2 * (x * x + y * y)],
    ]) * node.get("scale", [1, 1, 1])
    out[:3, 3] = node.get("translation", [0, 0, 0])
    return out


def load_glb(path):
    """Return the parsed document and the scene's triangles in world space."""
    raw = open(path, "rb").read()
    magic, _, total = struct.unpack_from("<4sII", raw)
    if magic != b"glTF" or total != len(raw):
        raise ValueError("not a complete GLB file")
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20:20 + size])
    blob = raw[28 + size:]
    unsupported = {"KHR_draco_mesh_compression", "EXT_meshopt_compression"}
    if unsupported & set(doc.get("extensionsRequired", [])):
        raise ValueError("compressed GLB is not supported")

    def read(index):
        a = doc["accessors"][index]
        if "sparse" in a or "bufferView" not in a:
            raise ValueError("sparse accessors are not supported")
        view = doc["bufferViews"][a["bufferView"]]
        dtype, width = np.dtype(DTYPES[a["componentType"]]), WIDTHS[a["type"]]
        out = np.ndarray((a["count"], width), dtype, blob,
                         view.get("byteOffset", 0) + a.get("byteOffset", 0),
                         (view.get("byteStride", dtype.itemsize * width), dtype.itemsize))
        return out / np.iinfo(dtype).max if a.get("normalized") else out

    pos, uvs, tris, materials, normals, base = [], [], [], [], [], 0

    def visit(index, parent):
        nonlocal base
        node = doc["nodes"][index]
        world = parent @ _node_matrix(node)
        if "mesh" in node:
            for prim in doc["meshes"][node["mesh"]]["primitives"]:
                if prim.get("mode", 4) != 4:
                    raise ValueError("only triangle lists are supported")
                p = read(prim["attributes"]["POSITION"]).astype(float)
                t = (read(prim["indices"]).astype(np.int64) if "indices" in prim
                     else np.arange(len(p))).reshape(-1, 3)
                if np.linalg.det(world[:3, :3]) < 0:  # mirrored node
                    t = t[:, ::-1]
                uv = prim["attributes"].get("TEXCOORD_0")
                if "NORMAL" in prim["attributes"]:
                    normals.append(read(prim["attributes"]["NORMAL"]).astype(float))
                pos.append(p @ world[:3, :3].T + world[:3, 3])
                uvs.append(None if uv is None else read(uv).astype(float))
                tris.append(t + base)
                materials.append(prim.get("material"))
                base += len(p)
        for child in node.get("children", []):
            visit(child, world)

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4))
    if not pos:
        raise ValueError("no meshes in file")
    uv = None if any(u is None for u in uvs) else np.concatenate(uvs)
    normals = np.concatenate(normals) if normals else np.empty((0, 3))
    return doc, np.concatenate(pos), uv, np.concatenate(tris), materials, normals


def uv_overlap(uv, tri, resolution=512):
    """Fraction of used texels covered by more than one triangle (UVs wrap).

    A texel counts when its centre lies strictly inside a triangle, so
    triangles that only share an edge do not overlap. Returns None when UVs
    tile so widely that the test is not meaningful.
    """
    if not len(tri) or not np.isfinite(uv).all() or np.ptp(uv, axis=0).max() > 8:
        return None
    p = uv[tri] * resolution - 0.5  # texel centres now sit on integers
    lo = np.ceil(p.min(1)).astype(np.int64)
    span = np.floor(p.max(1)).astype(np.int64) - lo + 1
    area = ((p[:, 1, 0] - p[:, 0, 0]) * (p[:, 2, 1] - p[:, 0, 1])
            - (p[:, 1, 1] - p[:, 0, 1]) * (p[:, 2, 0] - p[:, 0, 0]))
    keep = (span > 0).all(1) & (np.abs(area) > 1e-12)
    p, lo, span, sign = p[keep], lo[keep], span[keep], np.sign(area[keep])
    hits = []
    # Small triangles are tested together, a block of candidate texels each.
    for size in (2, 4, 8, 16, 32, 64, None):
        group = (span.max(1) <= size) if size else np.ones(len(p), bool)
        if size is None:
            for k in np.nonzero(group)[0]:
                x, y = np.meshgrid(np.arange(span[k, 0]), np.arange(span[k, 1]))
                hits.append(_inside(p[k:k + 1], sign[k:k + 1], lo[k:k + 1],
                                    x.ravel()[None], y.ravel()[None], resolution))
        elif group.any():
            x, y = np.meshgrid(np.arange(size), np.arange(size))
            hits.append(_inside(p[group], sign[group], lo[group],
                                x.ravel()[None], y.ravel()[None], resolution))
        p, lo, span, sign = p[~group], lo[~group], span[~group], sign[~group]
        if not len(p):
            break
    texels = np.concatenate(hits) if hits else np.empty(0, np.int64)
    count = np.bincount(texels, minlength=resolution * resolution)
    used = np.count_nonzero(count)
    return float(np.count_nonzero(count > 1) / used) if used else None


def _inside(p, sign, lo, dx, dy, resolution):
    x, y = lo[:, :1] + dx, lo[:, 1:] + dy
    inside = np.ones(x.shape, bool)
    for s, e in ((0, 1), (1, 2), (2, 0)):
        a, b = p[:, s], p[:, e]
        cross = ((b[:, :1] - a[:, :1]) * (y - a[:, 1:]) - (b[:, 1:] - a[:, 1:]) * (x - a[:, :1]))
        inside &= cross * sign[:, None] > 1e-6
    return (y[inside] % resolution) * resolution + x[inside] % resolution


def _components(edges, count):
    graph = coo_matrix((np.ones(len(edges)), (edges[:, 0], edges[:, 1])), (count, count))
    return connected_components(graph, directed=False)[1]


def pbr_coverage(doc, materials):
    """Which texture slots the materials used by the mesh provide."""
    used = [doc.get("materials", [])[m] for m in set(materials) if m is not None
            and m < len(doc.get("materials", []))]
    slots = set()
    for material in used:
        slots |= {s for s in PBR_SLOTS if s in material or s in material.get("pbrMetallicRoughness", {})}
    return {"materials_missing": sum(m is None for m in materials),
            "texture_slots": sorted(slots), "coverage": len(slots) / len(PBR_SLOTS)}


def measure(path):
    doc, pos, uv, tri, materials, normals = load_glb(path)
    out = {"triangles": len(tri), "vertices": len(pos),
           "material_count": len({m for m in materials if m is not None}),
           "non_finite_vertices": int((~np.isfinite(pos).all(1)).sum()),
           "has_uvs": uv is not None, "pbr": pbr_coverage(doc, materials),
           "zero_normals": int((np.linalg.norm(normals, axis=1) < 1e-6).sum())}
    tri_ok = tri[np.isfinite(pos[tri]).all((1, 2))]
    if not len(tri_ok):
        return out
    used = pos[np.unique(tri_ok)]
    low, high = used.min(0), used.max(0)
    diagonal = float(np.linalg.norm(high - low)) or 1.0
    out["size_m"] = (high - low).tolist()
    out["origin_outside_bounds"] = bool((low > diagonal * 0.01).any() or (high < -diagonal * 0.01).any())

    # Weld by position, so UV and normal seams do not count as holes.
    key = np.round(np.nan_to_num(pos) / (diagonal * 1e-6)).astype(np.int64)
    weld = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    w = weld[tri_ok]
    corners = pos[tri_ok]
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    face_area = np.linalg.norm(cross, axis=1) / 2
    flat = face_area <= diagonal ** 2 * 1e-12
    out["degenerate_faces"] = int(flat.sum())
    w, corners, face_area, tri_good = w[~flat], corners[~flat], face_area[~flat], tri_ok[~flat]

    directed = np.concatenate([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]])
    forward = directed[:, 0] < directed[:, 1]
    _, edge, faces = np.unique(np.sort(directed, 1), axis=0,
                               return_inverse=True, return_counts=True)
    balance = np.bincount(edge.ravel(), np.where(forward, 1, -1))
    out["boundary_edges"] = int((faces == 1).sum())
    out["non_manifold_edges"] = int((faces > 2).sum())
    out["inconsistent_edges"] = int(((faces == 2) & (balance != 0)).sum())
    out["coincident_faces"] = int(len(w) - len(np.unique(np.sort(w, 1), axis=0)))
    centred = corners - used.mean(0)
    out["signed_volume_m3"] = float(
        np.einsum("ij,ij->i", centred[:, 0], np.cross(centred[:, 1], centred[:, 2])).sum() / 6)

    # Connected parts, and how many hold under 1% of the surface.
    part = _components(np.concatenate([w[:, [0, 1]], w[:, [1, 2]]]), weld.max() + 1)[w[:, 0]]
    share = np.bincount(part, face_area) / face_area.sum()
    share = share[share > 0]
    out["parts"] = len(share)
    out["small_parts"] = int((share < 0.01).sum())

    if uv is not None:
        out["uv_overlap_fraction"] = uv_overlap(uv, tri_good)
        t = uv[tri_good]
        a, b = t[:, 1] - t[:, 0], t[:, 2] - t[:, 0]
        uv_area = np.abs(a[:, 0] * b[:, 1] - a[:, 1] * b[:, 0]) / 2
        density = np.sqrt(uv_area / face_area)
        out.update(_texel_density(density, face_area))
        # UV islands: triangles joined by edges that share both corners in UV space too.
        uv_key = np.concatenate([weld[:, None], np.round(np.nan_to_num(uv) * 1e6)], 1)
        uv_vertex = np.unique(uv_key, axis=0, return_inverse=True)[1].ravel()[tri_good]
        island = _components(np.concatenate([uv_vertex[:, [0, 1]], uv_vertex[:, [1, 2]]]),
                             uv_vertex.max() + 1)[uv_vertex[:, 0]]
        out["uv_islands"] = len(np.unique(island))
    return out


def _texel_density(density, weight):
    """Spread of texels per metre across the surface, ignoring the extreme 5% each side."""
    ok = density > 0
    if ok.sum() < 2:
        return {"texel_density_ratio": None}
    order = np.argsort(density[ok])
    cumulative = np.cumsum(weight[ok][order]) / weight[ok].sum()
    p5, p95 = density[ok][order][np.searchsorted(cumulative, [0.05, 0.95])]
    return {"texel_density_ratio": float(p95 / p5)}
