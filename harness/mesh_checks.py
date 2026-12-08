"""Mesh and UV measurements taken from the source GLB, outside the engine."""
import json
import struct

import numpy as np

DTYPES = {5120: "i1", 5121: "u1", 5122: "<i2", 5123: "<u2", 5125: "<u4", 5126: "<f4"}
WIDTHS = {"SCALAR": 1, "VEC2": 2, "VEC3": 3, "VEC4": 4}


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
    """Return (positions, uvs or None, triangles, material count), in world space."""
    raw = open(path, "rb").read()
    magic, _, total = struct.unpack_from("<4sII", raw)
    if magic != b"glTF" or total != len(raw):
        raise ValueError("not a complete GLB file")
    size = struct.unpack_from("<I", raw, 12)[0]
    doc = json.loads(raw[20:20 + size])
    blob = raw[28 + size:]
    if doc.get("extensionsRequired"):
        unsupported = {"KHR_draco_mesh_compression", "EXT_meshopt_compression"}
        if unsupported & set(doc["extensionsRequired"]):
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

    pos, uvs, tris, materials, base = [], [], [], set(), 0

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
                pos.append(p @ world[:3, :3].T + world[:3, 3])
                uvs.append(None if uv is None else read(uv).astype(float))
                tris.append(t + base)
                materials.add(prim.get("material"))
                base += len(p)
        for child in node.get("children", []):
            visit(child, world)

    for root in doc["scenes"][doc.get("scene", 0)]["nodes"]:
        visit(root, np.eye(4))
    if not pos:
        raise ValueError("no meshes in file")
    uv = None if any(u is None for u in uvs) else np.concatenate(uvs)
    return np.concatenate(pos), uv, np.concatenate(tris), len(materials)


def uv_overlap(uv, tri, resolution=512):
    """Fraction of used texels covered by more than one triangle (UVs wrap).

    Returns None when UVs tile so widely that the test is not meaningful.
    """
    if not np.isfinite(uv).all() or np.ptp(uv, axis=0).max() > 8:
        return None
    p = uv[tri] * resolution - 0.5  # texel centres now sit on integers
    lo = np.ceil(p.min(1)).astype(int)
    hi = np.floor(p.max(1)).astype(int)
    count = np.zeros((resolution, resolution), np.int32)
    for k in np.nonzero((hi >= lo).all(1))[0]:
        a, b, c = p[k]
        area = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
        if abs(area) < 1e-12:
            continue
        x, y = np.meshgrid(np.arange(lo[k, 0], hi[k, 0] + 1), np.arange(lo[k, 1], hi[k, 1] + 1))
        inside = np.ones(x.shape, bool)
        for s, e in ((a, b), (b, c), (c, a)):
            cross = (e[0] - s[0]) * (y - s[1]) - (e[1] - s[1]) * (x - s[0])
            inside &= cross * np.sign(area) > 1e-6  # shared edges belong to neither side
        np.add.at(count, (y[inside] % resolution, x[inside] % resolution), 1)
    used = np.count_nonzero(count)
    return float(np.count_nonzero(count > 1) / used) if used else None


def measure(path):
    pos, uv, tri, materials = load_glb(path)
    out = {"triangles": len(tri), "vertices": len(pos), "material_count": materials,
           "non_finite_vertices": int((~np.isfinite(pos).all(1)).sum()),
           "has_uvs": uv is not None}
    tri_ok = tri[np.isfinite(pos[tri]).all((1, 2))]
    if not len(tri_ok):
        return out
    used = pos[np.unique(tri_ok)]
    size = np.ptp(used, axis=0)
    diagonal = float(np.linalg.norm(size)) or 1.0
    out["size_m"] = size.tolist()

    # Weld by position, so UV and normal seams do not count as holes.
    key = np.round(np.nan_to_num(pos) / (diagonal * 1e-6)).astype(np.int64)
    weld = np.unique(key, axis=0, return_inverse=True)[1].ravel()
    w = weld[tri_ok]
    corners = pos[tri_ok]
    cross = np.cross(corners[:, 1] - corners[:, 0], corners[:, 2] - corners[:, 0])
    flat = np.linalg.norm(cross, axis=1) / 2 <= diagonal ** 2 * 1e-12
    out["degenerate_faces"] = int(flat.sum())
    w, corners = w[~flat], corners[~flat]

    directed = np.concatenate([w[:, [0, 1]], w[:, [1, 2]], w[:, [2, 0]]])
    forward = directed[:, 0] < directed[:, 1]
    _, edge, faces = np.unique(np.sort(directed, 1), axis=0,
                               return_inverse=True, return_counts=True)
    balance = np.bincount(edge.ravel(), np.where(forward, 1, -1))
    out["boundary_edges"] = int((faces == 1).sum())
    out["non_manifold_edges"] = int((faces > 2).sum())
    out["inconsistent_edges"] = int(((faces == 2) & (balance != 0)).sum())
    centred = corners - used.mean(0)
    out["signed_volume_m3"] = float(
        np.einsum("ij,ij->i", centred[:, 0], np.cross(centred[:, 1], centred[:, 2])).sum() / 6)
    out["uv_overlap_fraction"] = None if uv is None else uv_overlap(uv, tri_ok)
    return out
