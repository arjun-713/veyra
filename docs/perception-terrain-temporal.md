# Perception, terrain and temporal processing

`perception/pipeline.py` composes the `semantic/`, `ground/`, `terrain/` and
`temporal/` packages into `PipelineOutput`: an aligned `ObservationFrame`,
backend status, diagnostics and stage timings. Dataset/type conventions are
in the [dataset guide](../datasets/README.md); the mapper receives the same
contract regardless of provider.

## Configuration and semantics

Load `configs/perception.yaml` with `load_perception_pipeline(path)`. Its
checked-in defaults use dataset ground truth, enable ground/terrain, and disable
temporal processing, which keeps benchmark runs comparable. The product runtime
has its own defaults (`runtime/config.py`) and enables temporal processing. The `SemanticProvider` consumes XYZI plus optional labels
and returns mapped class IDs, confidence and source mode in `SemanticResult`.

| Mode | Backend / requirement |
| --- | --- |
| `ground_truth` | Mapped dataset labels; an oracle/evaluation source, not model inference. |
| `cenet` | PyTorch CENet, compatible SemanticPOSS checkpoint. |
| `waffleiron` | PyTorch WaffleIron (ScaLR+), PandaSet Pandar64 only. |
| `salsanext` | Compatible local SalsaNext ONNX checkpoint. |
| `onnx` | Local ONNX model plus explicit raw-ID mapping and execution providers. |

Configured neural backends must initialize; they do not download or fabricate
weights. CENet's explicit ground-truth fallback option is separate from device
fallback and must remain visible in status.

CENet accepts `device: auto | cpu | mps` (default `cpu`). `auto` uses Apple
Silicon MPS only after a fixed-seed CPU-parity probe; a failed probe or mid-run
MPS failure records `pipeline_status.semantic_device_fallback_reason` and runs
CPU inference. Explicit `mps` fails closed. Dataset compatibility and checkpoint
availability must be validated before interpreting predictions.

### PandaSet network

`waffleiron` runs the published ScaLR+ checkpoint (59.5 M parameters, Apache
2.0, [valeoai/ScaLR](https://github.com/valeoai/ScaLR/tree/scalr_plus)). Install:

```bash
python -m pip install -r requirements-model.txt
python -m scripts.fetch_semantic_model configs/waffleiron-model.json
```

`device: auto` uses an NVIDIA GPU (CUDA), then an Apple GPU (Metal), then the
processor. The CUDA path runs the same operations but has not been tested on
NVIDIA hardware yet. On Windows, plain `pip install torch` cannot use the GPU:
install the CUDA build from <https://pytorch.org/get-started/locally/>. The app
names the device under **Neural network** when a recording is opened.

Add `~/.cache/veyra/models` to the second command for the packaged app. Select
it with `configs/perception-waffleiron.yaml`, or **Object classes** in the desktop
session setup. It never falls back to dataset labels.

`scripts/measure_pandaset.py semantics --sequences 090 097` scores it on scenes
it was not trained on. Every fourth frame, 40 in total, Apple M5 GPU, half
precision, 2026-12-25; 17 network classes, mean over the 15 present:

| Distance | Points correct | Mean IoU | Road | Car | Pedestrian | Building/static |
| --- | --- | --- | --- | --- | --- | --- |
| 0–10 m | 96.0% | 0.878 | 0.967 | 0.997 | 0.961 | 0.956 |
| 10–30 m | 93.4% | 0.667 | 0.933 | 0.957 | 0.805 | 0.911 |
| 30–60 m | 91.0% | 0.546 | 0.854 | 0.881 | 0.664 | 0.936 |
| 60–100 m | 91.2% | 0.451 | 0.311 | 0.744 | 0.475 | 0.905 |
| All | 92.7% | 0.558 | 0.924 | 0.941 | 0.732 | 0.921 |

Bicycles (0.07), barriers (0.00), other vehicles (0.00), cones (0.18) and traffic
signs (0.26) are weak. The authors publish 0.507 mean IoU over all 27 validation
scenes; two scenes are not a substitute for that figure. Scenes 011, 021 and 039
were training data, so accuracy there says nothing about unseen streets.

`point_spacing_m: 0.2` (default 0.1, what the network was trained with) merges
more points first. On the same 40 frames it labels 91.1% of points correctly
instead of 92.7%, mean IoU 0.517 instead of 0.558; pedestrians 0.707, cars 0.902.
On 12 of them, both settings alternated, it took 1.47 s instead of 2.09 s (p50).
The app's Balanced and Performance profiles use it.

Without the Metal kernels, the operations an NVIDIA GPU would run gave the same
class for 99.99% of points on three frames (Apple M5, half precision). Point
coordinates enter in full precision: rounding them to half precision changed the
class of 1–2% of points.

Inference takes 2.2 s per frame (p50; p95 2.3 s), about 22 times slower than the
10 Hz sensor. On this hardware it is an offline model: the app runs it once
per frame while building the map, then plays the result. Its `truck` class includes pickups, which
Veyra's dataset mapping calls cars.

### Comparison with smaller networks

`scripts/compare_segmentation.py --sequences 090 097` runs several published
networks on the same scans, in seven classes all of them can express, without
driveways and cones. 40 scans no network was trained on, 2026-12-25:

| Network | Parameters | Trained on | Points correct | Mean IoU | Vehicle | Person | Seconds |
| --- | --- | --- | --- | --- | --- | --- | --- |
| SalsaNext | 6.7 M | SemanticKITTI | 65.0% | 0.336 | 0.66 | 0.01 | 0.63 (CPU) |
| WaffleIron-256 | 6.8 M | SemanticKITTI | 65.8% | 0.393 | 0.51 | 0.28 | 0.47 |
| WaffleIron-384 | 15.1 M | nuScenes | 64.9% | 0.352 | 0.37 | 0.13 | 0.75 |
| ScaLR+ 768, 0.2 m | 59.5 M | PandaSet | 95.2% | 0.823 | 0.98 | 0.71 | 2.46 |
| ScaLR+ 768, 0.1 m (in use) | 59.5 M | PandaSet | 95.5% | 0.834 | 0.98 | 0.73 | 3.34 |

Seconds are p50 per scan with each network running alone on an Apple M5 that was
otherwise in use, so compare them with each other, not with the figures above.
SalsaNext's network step took 525 ms on the CPU and 55 ms through CoreML with the
same classes (one scan); the app has no CoreML path.

The smaller networks never saw this LiDAR, so this compares published weights, not
sizes. It does not show how a small network trained on PandaSet would do. Input
intensity was matched on scenes 011, 021 and 039; mirroring or turning the scans
changed no score by more than 0.01. Both WaffleIrons match the authors' code on
99.9% of points (100% in full precision on the CPU).

## Ground and terrain

Patchwork++ supplies ground evidence through an installed binding exposing
`Parameters` / `patchworkpp`; it needs no model asset. The default config sets
its range explicitly to the mapper's 100 m envelope. Missing binding support is
reported as unavailable. Terrain needs enabled ground and combines semantic
and geometric evidence: slope, roughness, height spread, steps and local ground
gradients. Its output is `drivable / non_drivable / unknown`; missing ground
support leaves terrain unknown.

`TerrainAnalyzer` scores ground returns only. `mark_obstacles` then marks
non-ground returns `non_drivable` when their height above the fitted ground
exceeds `max_step` and is below the 2 m clearance envelope, or when they lie
more than `max_step` below it. It uses geometry only, so unlabelled obstacles
count too. Returns the tracker reports as `moving` are exempt: the object will
leave, but terrain evidence would stay behind on the road. Drivable means
geometrically traversable; a flat sidewalk is therefore drivable.

The mapper's layer/occupancy rules are in
[map correctness](map-correctness.md).

## Temporal evidence

The tracker uses semantic clusters, ego-motion compensation, association and
displacement over time. With `velocity_window_s: 0` velocity is the centroid's
displacement between two scans, which also reports motion when a parked object
is gradually revealed. A positive window instead requires opposite edges of the
object to move together across the window, and stays `unknown` until half of it
has been observed. The product runtime uses 1 s. `cluster_resolution_m` merges
near-duplicate points before clustering to bound its cost. `exclude_classes`
lists classes that are never tracked and stay `unknown`; the product excludes
unlabelled points, ground surfaces, structures, vegetation, poles and signs.
`semantic_class` is separate from `motion_probability`
and `motion_state` (`static / possibly_moving / moving / unknown`): a car or
person class alone does not establish motion.

`scripts/measure_pandaset.py motion` scores moving/still against PandaSet's
annotated boxes with at least 10 points, given dataset labels and the product
settings. The settings were chosen on 011, 021 and 039, not on 090 and 097:

| Scene | Moving vehicles found | Still vehicles called moving | Vehicle precision | Walking pedestrians found |
| --- | --- | --- | --- | --- |
| 011 | 70% | 8.8% | 0.89 | 90% |
| 021 | 73% | 6.4% | 0.90 | 85% |
| 039 | 78% | 5.1% | 0.68 | 93% |
| 090 | 76% | 11.6% | 0.54 | 90% |
| 097 | 80% | 7.7% | 0.77 | 48% |

Processing requires world-frame coordinates and genuine dataset pose/timestamp
provenance; unavailable metadata is reported rather than inferred. Enabled
trackers reset when dataset/sequence changes. Dynamic observations must not
permanently contaminate terrain. Ground, terrain and motion UI layers follow
the reported backend availability.

## Dependencies and packaging

Install the platform-selected `requirements.txt` dependencies into a venv.
Packaged Python is 3.13, except Windows x64 uses 3.12 for the published
Patchwork++ wheel. Intel macOS omits Patchwork++ because no upstream wheel is
available; ground/terrain remain unavailable there. ONNX still needs a supplied
compatible model. Torch (`requirements-model.txt`) is optional and only needed by
`cenet` and `waffleiron`; a venv that has it adds about 600 MB to the package.

The runtime is headless; Tauri owns the UI. macOS staging omits unused Tcl/Tk
and `tkinter`. If using `uv`, select a writable `UV_CACHE_DIR` in managed
environments. Build and release instructions live in the
[desktop guide](../apps/desktop/README.md#packaging).
