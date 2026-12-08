"""Write small GLB files with one known defect each, to check the harness.

Usage: python -m harness.make_fixtures [output_dir]
"""
import json
import struct
import sys
from pathlib import Path

import numpy as np

GRID = 16  # quads per cube side


def cube():
    """Closed 1 m cube with outward winding and non-overlapping UVs.

    Vertices are split at cube edges, as any UV-unwrapped GLB requires.
    """
    pos, nrm, uv, tri = [], [], [], []
    t = np.linspace(0, 1, GRID + 1)
    a, b = (g.ravel() for g in np.meshgrid(t, t, indexing="ij"))
    for side in range(6):
        axis, sign = side // 2, 1 if side % 2 else -1
        p = np.zeros((len(a), 3))
        p[:, axis] = sign * 0.5
        p[:, (axis + 1) % 3] = a - 0.5
        p[:, (axis + 2) % 3] = b - 0.5
        n = np.zeros_like(p)
        n[:, axis] = sign
        i, j = (g.ravel() for g in np.meshgrid(range(GRID), range(GRID), indexing="ij"))
        v0 = i * (GRID + 1) + j
        v1, v2, v3 = v0 + GRID + 1, v0 + GRID + 2, v0 + 1
        f = np.stack([v0, v1, v2, v0, v2, v3], 1).reshape(-1, 3)
        if sign < 0:
            f = f[:, ::-1]
        cell = np.array([side % 3, side // 3])
        pos.append(p)
        nrm.append(n)
        uv.append((cell + 0.05 + 0.9 * np.stack([a, b], 1)) / [3, 2])
        tri.append(f + side * len(a))
    return {"pos": np.concatenate(pos), "nrm": np.concatenate(nrm),
            "uv": np.concatenate(uv), "tri": np.concatenate(tri)}


def sphere(m):
    """Not a defect: a curved shape, so simplification has a measurable error."""
    m["nrm"] = m["pos"] / np.linalg.norm(m["pos"], axis=1, keepdims=True)
    m["pos"] = m["nrm"] * 0.5


def hole(m):
    c = m["pos"][m["tri"]].mean(1)
    m["tri"] = m["tri"][~((c[:, 2] > 0.499) & (np.abs(c[:, :2]) < 0.25).all(1))]


def flipped(m):
    m["tri"] = m["tri"][:, ::-1]
    m["nrm"] = -m["nrm"]


def mixed_winding(m):
    top = m["pos"][m["tri"]].mean(1)[:, 2] > 0.499
    m["tri"][top] = m["tri"][top][:, ::-1]


def overlapping_uvs(m):
    m["uv"] = (m["uv"] * [3, 2]) % 1.0


def no_uvs(m):
    m["uv"] = None


def non_manifold(m):
    """Add a fin standing on an existing edge, giving that edge three faces."""
    edge = m["tri"][(m["pos"][m["tri"]][:, :, 2] > 0.499).all(1)][0][:2]
    tip = m["pos"][edge].mean(0) + [0, 0, 0.3]
    n = len(m["pos"])
    m["pos"] = np.vstack([m["pos"], m["pos"][edge], tip])
    m["nrm"] = np.vstack([m["nrm"], [[1, 0, 0]] * 3])
    m["uv"] = np.vstack([m["uv"], [[0.001, 0.001], [0.01, 0.001], [0.001, 0.01]]])
    m["tri"] = np.vstack([m["tri"], [n, n + 1, n + 2]])


def degenerate(m):
    v = m["tri"][:50, 0]
    m["tri"] = np.vstack([m["tri"], np.stack([v, v, m["tri"][:50, 1]], 1)])


def tiny(m):
    m["pos"] = m["pos"] * 0.001


def nan_positions(m):
    m["pos"][5] = np.nan


DEFECTS = {"good_cube": lambda m: None, "good_sphere": sphere, "hole": hole, "flipped": flipped,
           "mixed_winding": mixed_winding, "overlapping_uvs": overlapping_uvs,
           "no_uvs": no_uvs, "non_manifold": non_manifold, "degenerate": degenerate,
           "tiny": tiny, "nan_positions": nan_positions}


def glb_bytes(m):
    blob, views, accessors, attributes = b"", [], [], {}

    def add(array, dtype, component, kind, target):
        nonlocal blob
        data = np.ascontiguousarray(array, dtype)
        views.append({"buffer": 0, "byteOffset": len(blob),
                      "byteLength": data.nbytes, "target": target})
        accessors.append({"bufferView": len(views) - 1, "componentType": component,
                          "count": data.size if kind == "SCALAR" else len(data), "type": kind})
        blob += data.tobytes()
        return len(accessors) - 1

    for name, key, kind in (("POSITION", "pos", "VEC3"), ("NORMAL", "nrm", "VEC3"),
                            ("TEXCOORD_0", "uv", "VEC2")):
        if m[key] is not None:
            attributes[name] = add(m[key], "<f4", 5126, kind, 34962)
    accessors[0]["min"] = np.nanmin(m["pos"], 0).tolist()
    accessors[0]["max"] = np.nanmax(m["pos"], 0).tolist()
    indices = add(m["tri"].ravel(), "<u4", 5125, "SCALAR", 34963)
    doc = {"asset": {"version": "2.0"}, "scene": 0, "scenes": [{"nodes": [0]}],
           "nodes": [{"mesh": 0, "name": "mesh"}],
           "materials": [{"name": "mat", "pbrMetallicRoughness": {"metallicFactor": 0}}],
           "meshes": [{"name": "mesh", "primitives": [
               {"attributes": attributes, "indices": indices, "material": 0}]}],
           "buffers": [{"byteLength": len(blob)}], "bufferViews": views, "accessors": accessors}
    text = json.dumps(doc).encode()
    text += b" " * (-len(text) % 4)
    body = struct.pack("<II", len(text), 0x4E4F534A) + text
    body += struct.pack("<II", len(blob), 0x004E4942) + blob
    return struct.pack("<4sII", b"glTF", 2, 12 + len(body)) + body


def write_all(out):
    out = Path(out)
    out.mkdir(parents=True, exist_ok=True)
    for name, damage in DEFECTS.items():
        m = cube()
        damage(m)
        (out / f"{name}.glb").write_bytes(glb_bytes(m))
    (out / "truncated.glb").write_bytes(glb_bytes(cube())[:5000])
    return out


if __name__ == "__main__":
    print(write_all(sys.argv[1] if len(sys.argv) > 1 else "fixtures"))
