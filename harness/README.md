# Engine harness

Imports a folder of `.glb` files into Unreal Engine headlessly, records what the engine did with each one, and turns the results into named readiness flags.

## Run it

You need Unreal Engine 5.8.4 and Python 3.11+ with `numpy` and `scipy` (and `pytest` for the tests). Run from the repository root.

```powershell
python -m harness.make_fixtures
```

```powershell
python -m harness.run fixtures
```

```powershell
python -m harness.report runs/<run folder>
```

The first command writes the test meshes, the second runs them through Unreal, and the third writes the flag catalog to [docs/warning-flags.md](../docs/warning-flags.md).

`harness.run` options:

- `--engine` if Unreal is not in `D:/UE5/UE_5.8`.
- `--no-profile` to skip the GPU pass, which needs a graphics card and adds about a minute for the test meshes.

Each run gets a new folder in `runs/` and never overwrites an earlier one:

| File | Contents |
|---|---|
| `results.json` | One record per asset: file hash, source and engine measurements, GPU profile, Unreal's warnings and errors, and flags |
| `config.json` | Engine version, GPU, settings and thresholds used |
| `engine_*.log`, `profile_*.log` | Full Unreal logs, one per editor launch |

## How it works

There are two passes, each in a fresh, throwaway Unreal project:

1. **Measurement** (no graphics): imports each file, then measures topology, lightmap UVs, LODs and collision, and places the mesh in a level to run Unreal's map check.
2. **Profiling** (with graphics, offscreen): draws a 5 x 5 grid of copies at 1080p and records Unreal's `ProfileGPU` table three times.

If Unreal crashes or stalls on an asset, the harness records the crash and the stage it happened in, then continues with the next asset.

## Flags

[flags.py](flags.py) defines two kinds of flag:

- **Native:** Unreal logged a warning or error matching a known message, such as `native:degenerate_triangles`. Unrecognised messages are kept as `native:other:<message>`.
- **Measured:** Unreal stayed silent, so a measurement is compared with a threshold, such as `lightmap_unusable`. All thresholds are in `THRESHOLDS` and are starting points to tune on real generator output.

## What is measured

**Source file (`source`), without the engine:** triangle, vertex and material counts, size, pivot, holes, non-manifold edges, inconsistent winding, degenerate and coincident faces, zero normals, invalid coordinates, UV overlap, UV islands, texel density spread, disconnected parts, and PBR texture slots.

**Engine behavior (`engine`):**

| Field | Meaning |
|---|---|
| `import_succeeded`, `log_issues` | Whether a static mesh was created, and what Unreal logged |
| `engine_failure`, `failed_in_stage` | Unreal crashed or stalled on this asset, and in which step |
| `imported` | Triangles, material sections, size, pivot, and volume after import |
| `topology` | Open border loops, parts, UV islands, and surface removed by a self-union (self-intersection) |
| `materials` | Shader instruction and sampler counts per material |
| `lightmap` | Generated lightmap UVs: share of UV space used, and overlap |
| `lods` | Triangles and geometric error at 50%, 25%, and 12.5% |
| `collision` | Convex hulls, their distance from the mesh, and hull volume over mesh volume |

**GPU profile (`profile`):** draw calls, primitives and milliseconds for the depth, base and shadow passes.

Errors are fractions of the bounding-box diagonal.

## Limits

- GPU times only compare across runs on the same graphics card. Unreal batches identical copies into one draw call, so draw calls are counted from material sections instead.
- Signed volume and the collision volume ratio are only meaningful for closed meshes.
- Collision distance has a noise floor of about 1%, because Unreal's convex decomposition works on voxels.
- UV overlap is tested on a 512 x 512 grid, so smaller overlaps can be missed.
- Draco- and meshopt-compressed GLBs get engine results but no source measurements.
- Only the first static mesh in a file is used for flags.
- Not measured yet: Nanite builds, UV distortion, and texture resolution.

## Tests

```powershell
python -m pytest
```

This skips the test that starts Unreal, which checks that every test mesh trips its expected flags. To include it, set the engine path first:

```powershell
$env:EVGA_ENGINE = "D:/UE5/UE_5.8"; python -m pytest
```
