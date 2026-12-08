# Engine harness

Imports a folder of `.glb` files into Unreal Engine headlessly and records what the engine did with each one.

## Run it

You need Unreal Engine 5.8.4 and Python 3.11+ with `numpy` (and `pytest` for the tests). Run from the repository root.

```powershell
python -m harness.make_fixtures
```

```powershell
python -m harness.run fixtures
```

Use `--engine` if Unreal is not in `D:/UE5/UE_5.8`. Each run gets a new folder in `runs/` and never overwrites an earlier one:

| File | Contents |
|---|---|
| `results.json` | One record per asset: file hash, source measurements, engine measurements, warnings and errors |
| `config.json` | Engine version and settings used |
| `unreal_*.log` | Full Unreal logs, one per editor launch |

## What is measured

**Source file (`source`), without the engine:** triangle, vertex and material counts, size, boundary edges (holes), non-manifold edges, inconsistent winding, degenerate faces, invalid coordinates, and UV presence and overlap.

**Engine behavior (`engine`):**

| Field | Meaning |
|---|---|
| `import_succeeded`, `log_issues` | Whether a static mesh was created, and what Unreal logged |
| `engine_failure` | Unreal crashed or stalled on this asset; the run continues with the next one |
| `imported` | Triangles, size, material slots, and volume after import |
| `lightmap` | Generated lightmap UVs; a `uv_area` of 0 means they are unusable |
| `lods` | Triangles and geometric error at 50%, 25%, and 12.5% |
| `collision` | Number of convex hulls and how closely they fit |

Errors are fractions of the bounding-box diagonal.

## Limits

- Signed volume is only meaningful for closed meshes. A negative value means the mesh is inside out.
- Collision error has a noise floor of about 1%, because Unreal's convex decomposition works on voxels.
- UV overlap is tested on a 512 x 512 grid, so smaller overlaps can be missed.
- Draco- and meshopt-compressed GLBs get engine results but no source measurements.
- Not measured yet: render cost (needs a GPU run), Nanite builds, self-intersections, UV distortion, texel density, and PBR texture coverage.

## Tests

```powershell
python -m pytest
```

This skips the test that starts Unreal. To include it, set the engine path first:

```powershell
$env:EVGA_ENGINE = "D:/UE5/UE_5.8"; python -m pytest
```
