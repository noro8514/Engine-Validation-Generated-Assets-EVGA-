# Readiness flags for generated 3D assets

Produced by `python -m harness.report` from run `20261210-082543`, Unreal Engine 5.8.4 (changelist 58902052), GPU timings on NVIDIA GeForce RTX 4070 SUPER. Each test mesh carries one planted defect; the tables show what actually happened when Unreal processed it.

There are two kinds of flag:

- **Native:** Unreal itself logged a warning or error. These come straight from the engine.
- **Measured:** Unreal stayed silent, so the harness measured the asset and compared the value with a threshold. The thresholds are starting points, to be tuned on real generator output.

**Result:** 32 of 32 defective test meshes tripped every flag expected of them; the clean controls (good_cube, good_sphere) tripped none.

**Unreal is mostly silent.** It imported 28 of the 32 defective meshes, and logged no warning or error at all for 23 of them: `flat_material`, `non_manifold`, `hole`, `self_intersecting`, `high_poly`, `tiny`, `huge`, `off_pivot`, `overlapping_uvs`, `duplicate_faces`, `texel_density`, `fragmented_uvs`, `floating_debris`, `base_color_only`, `no_meshes`, `no_uvs`, `collapsed_uvs`, `bumpy_sphere`, `spiky`, `many_materials`, `flipped`, `mixed_winding`, `zero_normals`. For those, only the measured flags record the defect.

## By category

| Category | Test mesh | Unreal said | Measured flags | Expected flags caught |
|---|---|---|---|---|
| Non-manifold edges | `non_manifold` | nothing | `non_manifold_edges`, `open_boundary` | yes |
| Holes | `hole` | nothing | `open_boundary` | yes |
| Degenerate faces | `degenerate` | warning: glTF Mesh Import Warning message: Mesh mesh has primitive with degenerate triangles: 0 | `degenerate_faces` | yes |
| Self-intersections | `self_intersecting` | nothing | `self_intersection` | yes |
| Face count | `high_poly` | nothing | `triangle_budget`, `gpu_time` | yes |
| Scale | `tiny` | nothing | `scale_out_of_range`, `collision_missing` | yes |
|  | `huge` | nothing | `scale_out_of_range` | yes |
| Pivot sanity | `off_pivot` | nothing | `pivot_outside_bounds` | yes |
| UV / material overlap | `overlapping_uvs` | nothing | `uv_overlap` | yes |
|  | `duplicate_faces` | nothing | `non_manifold_edges`, `open_boundary`, `self_intersection`, `uv_overlap`, `coincident_faces`, `lightmap_unusable` | yes |
| Texel density uniformity | `texel_density` | nothing | `texel_density_spread` | yes |
| Island count | `fragmented_uvs` | nothing | `uv_fragmentation`, `lightmap_unusable` | yes |
|  | `floating_debris` | nothing | `floating_parts`, `lod_error`, `collision_poor_fit` | yes |
| PBR channel coverage | `flat_material` | nothing | `pbr_incomplete` | yes |
|  | `base_color_only` | nothing | `pbr_incomplete` | yes |
|  | `no_material` | warning: glTF Mesh Import Warning message: Mesh has primitives with no materials assigned: mesh | `pbr_incomplete` | yes |
|  | `bad_texture_ref` | warning: [bad_texture_ref : '', Unknown] Invalid texture source index: 99 | `pbr_incomplete` | yes |
|  | `unsupported_extension` | warning: [unsupported_extension : '', Unknown] Extension is not supported: KHR_materials_diffuse_transmission | - | yes |
| Import success | `truncated` | error: [ : '', Unknown] Invalid GLTF header!<br>error: [truncated.glb : '', Unknown] There was nothing to import from the provided source data using the chosen pi... | `import_failed` | yes |
|  | `invalid_json` | error: [ : '', Unknown] Problem loading JSON.<br>error: [invalid_json.glb : '', Unknown] There was nothing to import from the provided source data using the chosen... | `import_failed` | yes |
|  | `bin_too_small` | error: [bin_too_small : '', Unknown] Buffer from BIN chunk is too small.<br>error: [bin_too_small.glb : '', Unknown] There was nothing to import from the provided source data using the chose... | `import_failed` | yes |
|  | `no_meshes` | nothing | `import_failed` | yes |
|  | `points_primitive` | warning: glTF Mesh Import Warning message: [mesh] Normal accessor declared but produced no data (invalid or empty); ...<br>warning: [points_primitive : '', Unknown] Primitive Mode[POINTS] in Primitive[0] (in Mesh[mesh]) is currently not su...<br>error: Component is a static type but has invalid lightmap settings!  Indirect lighting will be black.  Common cau...<br>warning: 1 element(s) with zero triangles in static mesh 'points_primitive'  | `scale_out_of_range`, `empty_mesh`, `lightmap_unusable`, `collision_missing` | yes |
|  | `nan_positions` | error: [nan_positions.glb : '', Unknown] Invalid mesh data (NAN) was found and changed to zero. This may affect th... | `open_boundary` | yes |
| Lightmap UV generation | `no_uvs` | nothing | `missing_uvs`, `lightmap_unusable` | yes |
|  | `collapsed_uvs` | nothing | `lightmap_unusable` | yes |
| Auto-LOD geometric error | `bumpy_sphere` | nothing | `lod_error`, `collision_poor_fit` | yes |
| Collision generation quality | `spiky` | nothing | `texel_density_spread`, `collision_poor_fit` | yes |
| Render cost from profiling | `many_materials` | nothing | `draw_calls` | yes |
| Normals and winding (extra) | `flipped` | nothing | `inside_out` | yes |
|  | `mixed_winding` | nothing | `open_boundary`, `inconsistent_winding` | yes |
|  | `zero_normals` | nothing | `zero_normals` | yes |

## Measured flags

| Flag | Category | Trips when | Tripped by |
|---|---|---|---|
| `non_manifold_edges` | Non-manifold edges | an edge shared by more than two faces | `duplicate_faces` (800), `non_manifold` (1) |
| `open_boundary` | Holes | an edge with one face, or an open border loop in Unreal | `duplicate_faces` (0, 3), `hole` (32, 1), `mixed_winding` (0, 2), `nan_positions` (5, 1), `non_manifold` (2, 1) |
| `degenerate_faces` | Degenerate faces | a triangle with zero area | `degenerate` (50) |
| `self_intersection` | Self-intersections | over 1% of the surface is inside the mesh | `duplicate_faces` (0.143), `self_intersecting` (0.218) |
| `triangle_budget` | Face count | over 100,000 triangles | `high_poly` (196608) |
| `scale_out_of_range` | Scale | largest side under 1 cm or over 100 m | `huge` (1e+06), `points_primitive` (0), `tiny` (0.1) |
| `pivot_outside_bounds` | Pivot sanity | the pivot lies outside the bounding box | `off_pivot` (28.6) |
| `inside_out` | Normals and winding (extra) | negative volume: faces point inwards | `flipped` (-1) |
| `inconsistent_winding` | Normals and winding (extra) | neighbouring faces wound in opposite directions | `mixed_winding` (64) |
| `zero_normals` | Normals and winding (extra) | a vertex normal of zero length (Unreal silently recomputes it) | `zero_normals` (1734) |
| `uv_overlap` | UV / material overlap | over 5% of used texels overlap | `duplicate_faces` (0.166), `overlapping_uvs` (1) |
| `coincident_faces` | UV / material overlap | two faces on the same three vertices (z-fighting) | `duplicate_faces` (512) |
| `texel_density_spread` | Texel density uniformity | texel density varies more than 4x | `spiky` (10), `texel_density` (10) |
| `uv_fragmentation` | Island count | over 0.25 UV islands per triangle | `fragmented_uvs` (1) |
| `floating_parts` | Island count | a disconnected part with under 1% of the surface | `floating_debris` (100) |
| `pbr_incomplete` | PBR channel coverage | no base colour, metallic-roughness and normal textures | `bad_texture_ref` (baseColorTexture), `base_color_only` (baseColorTexture), `flat_material` (), `no_material` () |
| `import_failed` | Import success | Unreal created no static mesh | `bin_too_small` (False), `invalid_json` (False), `no_meshes` (False), `truncated` (False) |
| `empty_mesh` | Import success | Unreal created a static mesh with no triangles | `points_primitive` (0) |
| `engine_crash` | Import success | Unreal crashed or stalled while processing the asset | no test mesh |
| `missing_uvs` | Lightmap UV generation | no UV channel in the file | `no_uvs` (False) |
| `lightmap_unusable` | Lightmap UV generation | generated lightmap UVs cover under 10% or overlap | `collapsed_uvs` (0, None), `duplicate_faces` (0.76, 0.163), `fragmented_uvs` (0.00027, None), `no_uvs` (0, None), `points_primitive` (0, None) |
| `lod_error` | Auto-LOD geometric error | lowest LOD deviates over 0.5% on average or 5% at most | `bumpy_sphere` (0.00469, 0.0676), `floating_debris` (0.0124, 0.227) |
| `collision_missing` | Collision generation quality | convex decomposition produced no hulls | `points_primitive` (0), `tiny` (0) |
| `collision_poor_fit` | Collision generation quality | convex hulls hold over 1.5x the mesh's volume | `bumpy_sphere` (2.78), `floating_debris` (3.95), `spiky` (7.6) |
| `draw_calls` | Render cost from profiling | over 8 draw calls | `many_materials` (48) |
| `gpu_time` | Render cost from profiling | over 1.0 ms of GPU time to draw 25 copies | `high_poly` (1.75) |

## Native Unreal messages seen

| Flag | Level | Log category | Example message | Test meshes |
|---|---|---|---|---|
| `native:buffer_too_small` | error | LogInterchangeEngine | [bin_too_small : '', Unknown] Buffer from BIN chunk is too small. | bin_too_small |
| `native:degenerate_triangles` | warning | LogInterchangeImport | glTF Mesh Import Warning message: Mesh mesh has primitive with degenerate triangles: 0 | degenerate |
| `native:empty_sections` | warning | MapCheck | 1 element(s) with zero triangles in static mesh 'points_primitive'  | points_primitive |
| `native:invalid_header` | error | LogInterchangeEngine | [ : '', Unknown] Invalid GLTF header! | truncated |
| `native:invalid_json` | error | LogInterchangeEngine | [ : '', Unknown] Problem loading JSON. | invalid_json |
| `native:invalid_lightmap` | error | MapCheck | Component is a static type but has invalid lightmap settings!  Indirect lighting will be black.  Common causes are lightmap resolution of 0, LightmapCoordina... | points_primitive |
| `native:invalid_texture` | warning | LogInterchangeEngine | [bad_texture_ref : '', Unknown] Invalid texture source index: 99 | bad_texture_ref |
| `native:nan_data` | error | LogInterchangeEngine | [nan_positions.glb : '', Unknown] Invalid mesh data (NAN) was found and changed to zero. This may affect the mesh rendering. | nan_positions |
| `native:no_material` | warning | LogInterchangeImport | glTF Mesh Import Warning message: Mesh has primitives with no materials assigned: mesh | no_material |
| `native:normals_fallback` | warning | LogInterchangeImport | glTF Mesh Import Warning message: [mesh] Normal accessor declared but produced no data (invalid or empty); falling back to flat normals. Tangents discarded. | points_primitive |
| `native:nothing_imported` | error | LogInterchangeEngine | [bin_too_small.glb : '', Unknown] There was nothing to import from the provided source data using the chosen pipeline options. | bin_too_small, invalid_json, truncated |
| `native:unsupported_extension` | warning | LogInterchangeEngine | [unsupported_extension : '', Unknown] Extension is not supported: KHR_materials_diffuse_transmission | unsupported_extension |
| `native:unsupported_primitive` | warning | LogInterchangeEngine | [points_primitive : '', Unknown] Primitive Mode[POINTS] in Primitive[0] (in Mesh[mesh]) is currently not supported. Geometry won't be imported. | points_primitive |

## Thresholds

| Setting | Value |
|---|---|
| `triangle_budget` | 100000 |
| `scale_min_cm` | 1 |
| `scale_max_cm` | 10000 |
| `pivot_outside` | 0.05 |
| `uv_overlap` | 0.05 |
| `texel_density_ratio` | 4 |
| `uv_islands_per_triangle` | 0.25 |
| `self_union_area_loss` | 0.01 |
| `lightmap_min_area` | 0.1 |
| `lightmap_overlap` | 0.05 |
| `lod_mean_error` | 0.005 |
| `lod_max_error` | 0.05 |
| `collision_volume_ratio` | 1.5 |
| `draw_calls` | 8 |
| `gpu_ms` | 1 |
