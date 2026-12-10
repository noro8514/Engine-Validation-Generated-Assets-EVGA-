# Engine Validation for Generated Assets (EVGA)

EVGA is a benchmark and learned validator for AI-generated 3D game assets. It measures what happens when a generated asset is put into a real game engine, then trains a model to predict those results without running the full engine pipeline.

> **Status: early development.** The [engine harness](harness/README.md) works on test meshes, and the [readiness flag catalog](docs/warning-flags.md) lists the Unreal warnings and measured flags it can record. Everything else here describes the intended end-to-end system for a Master's thesis project.

## Why

Text- and image-to-3D models can produce convincing single shapes, but looking right is not the same as working in an engine. An asset can render well and still fail to import, have overlapping UVs, or break when LODs or collision are generated.

**Working thesis:** Engine-measured readiness of AI-generated 3D assets differs from visual-quality scores, and a learned model can predict engine-measured failures from cheap inputs faster and more accurately than rule-based or VLM-judge baselines.

All new labels come from programmatic measurement. The project uses no new human annotation, playtesting, or user studies.

## End-to-end pipeline

```mermaid
flowchart TD
    A[Input images] --> B[Open-weight 3D generators]
    B --> C[Asset corpus<br/>raw + post-processed]
    H[Human-made reference assets] --> C
    C --> D[Engine harness<br/>scripted import and logging]
    C --> E[Mesh and UV/material analysis]
    D --> F[Readiness vector and defect labels]
    E --> F
    F --> G[Benchmark]
    F -->|training targets| V[Learned validator]
    C -->|cheap inputs| V
    V -.->|stretch goal| R[Best-of-N filtering and auto-repair]
```

### 1. Asset corpus

- Run 2-3 open-weight generators on a shared input set covering props, architecture, vegetation, and hard-surface objects. Most open models are image-to-3D, so the inputs will mainly be images.
- Include human-made assets as a reference baseline.
- Keep both the raw output and any variant post-processed by the generator's own tools, so the two can be compared.
- Grow to a few thousand assets.

### 2. Engine harness

A scripted, headless import into a pinned engine version that logs every warning and error. It uses Unreal Engine 5.8.4 with editor Python. See [harness/README.md](harness/README.md) for what works today.

### 3. Readiness vector

Each asset gets one set of measurements:

| Group | Measurements |
|---|---|
| Mesh | Non-manifold edges, holes, degenerate faces, self-intersections, face count, normals, scale/pivot/orientation |
| UV and material | Overlap, distortion, texel density uniformity, island count, PBR channel coverage, material slot count |
| Engine behavior | Import success and warnings, lightmap UV generation, auto-LOD error, collision quality, render cost, Nanite eligibility where relevant |

Thresholds turn these measurements into per-defect labels tied to a downstream cost, such as a failed import versus a minor warning. Because thresholds are judgment calls, results will be reported across several of them.

### 4. Benchmark

- Metric distributions for each generator, compared with the human-made baseline.
- A taxonomy of failures.
- A test of whether existing quality scores, such as CLIP-style scores, correlate with engine failures. Either answer is a useful finding.

### 5. Learned validator

The validator predicts the engine's verdict, meaning which defects occur and what the asset costs, before the full engine run.

- **Candidate inputs:** mesh-native features, multi-view diagnostic renders (wireframe and UV seams), or both.
- **Baselines:** rule-based checks and a gradient-boosted model on handcrafted features, a VLM judge, and a render-based classifier.
- **Evaluation:** per-defect precision and recall, calibration, latency versus a full engine run, unseen generators, held-out categories, and ablations.

### 6. Stretch goals

- **Closed loop:** use the validator to choose the best of N generated assets, and measure how many more pass without manual repair.
- **Auto-repair:** hole filling, retopology to a polygon budget, and UV repair.

## How it will be used

| User | Use |
|---|---|
| Game developers and technical artists | Screen generated assets before import and see which defects need fixing |
| Asset pipeline maintainers | Run the validator as a fast first check, and send passing or uncertain assets to the full harness |
| Generator researchers | Compare models on engine readiness alongside visual quality |

For a single asset, the intended workflow is:

1. Provide a generated mesh with its textures.
2. Get predicted defects, confidence, and estimated cost from the validator.
3. Accept, repair, or regenerate the asset.
4. Confirm the result with the engine harness, which remains the source of truth.

## How the results can support future work

- **Training signal for generators:** use readiness scores as a reward, a preference signal, or a data filter.
- **Targeted repair:** use per-defect predictions to choose a repair, and the harness to check that it worked.
- **Better evaluation:** report engine readiness next to visual-quality metrics, and re-run the benchmark as new generators appear.
- **Reusable data:** study failures using the paired assets, engine logs, and measurements, where licenses allow release.
- **Broader scope:** extend the method to rigged and animated assets, full scenes, and other engines. These are outside the initial scope.

## Related work

These references come from preliminary searches and **have not yet been verified against the primary papers**.

| Work | Reported approach | How EVGA differs |
|---|---|---|
| "Is This 3D Asset Usable?" (Adobe, arXiv 2611.04102) | Classifies diagnostic renders using human usability labels | Labels come from engine behavior |
| 3D-DefectBench (2026) | Evaluates VLM judges on nine defect categories | Defects are measured, with a VLM judge as a baseline |
| SceneCode (arXiv 2605.19587) | Computes mesh and material metrics | Reuses such metrics and adds engine behavior |
| Survey on production-ready 3D generation (arXiv 2604.23629) | Argues that benchmarks omit topology, UV, rigging, and engine import metrics | Addresses the gap, except rigging |

Public human-rated datasets, such as DB-3DME and Hi3DEval (also unverified), may serve as an external cross-check, not as training labels.

## Candidate generators

The leading candidates for the first test are **TRELLIS.2** and **Hunyuan3D-2.1**. Pixal3D, Step1X-3D, Stable Fast 3D, and TripoSR are also under consideration.

The final choice depends on architectural diversity, license, VRAM, and output format. Licenses and hardware needs must be checked against the official repositories. In particular, Hunyuan3D-2.1's license reportedly excludes the EU, UK, and South Korea.

## Roadmap

Timings are estimates.

- [ ] **Month 1:** literature check, harness prototype, and a trial with about 20 input images across two generators
- [ ] **Months 2-3:** asset corpus, full measurement suite, and benchmark results
- [ ] **Months 3-5:** validator training and baselines
- [ ] **Months 5-6:** generalization tests, ablations, optional closed loop, and writing

## Reproducibility

- Pin engine, generator, and dependency versions.
- Seed generation and log the configuration of every run.
- Store raw generator outputs and engine logs, and never overwrite originals.

## Open decisions

- Access to a GPU with 24 GB or more, since the local RTX 4070 SUPER (12 GB) cannot run every candidate generator
- Final generator set, including any license restrictions
- Defect thresholds and their downstream costs

## License

See [LICENSE](LICENSE) for this repository. Generators, model weights, and third-party assets have their own licenses.
