# Veyra desktop

One interface, two ways to run it: a page served on localhost, or a Tauri 2
desktop app. It is Svelte 5 + TypeScript + Vite with Three.js. Mapping and
perception run in separate backend processes (`../../runtime/`).

## Run on localhost

Build `veyra_runtime` with the root CMake project and install the root Python
requirements into a virtual environment. Then, from the repository root:

```sh
(cd apps/desktop && npm ci && npm run build)
python -m runtime.web
```

It opens <http://localhost:8760>. On Windows use the environment's
`Scripts\python.exe`; `build\apps\runtime\Release\veyra_runtime.exe` is found
automatically. `--port`, `--no-browser` and `--page` are the useful options.

The server drives one session, like the desktop app. It listens on this
computer only, refuses requests from other sites, and never takes the mapper's
path from the page.

## Run the desktop app from source

With the same build and virtual environment:

```sh
cd apps/desktop
npm ci
VEYRA_PYTHON=/absolute/path/to/venv/bin/python npm run tauri:dev
```

On Windows, set `VEYRA_PYTHON` to the environment's `python.exe` (PowerShell:
`$env:VEYRA_PYTHON = 'C:\path\to\venv\Scripts\python.exe'`). Without an override,
the supervisor prefers bundled Python, then the repository virtual environment,
then the platform's Python executable on PATH.
The dataset root is chosen through the native directory picker. Imported
configuration cannot replace the trusted C++ executable. Generic datasets use
the existing manifest adapter; real external poses remain required by mapping.

## The flow

1. **Open a recording.** Choose its folder. Veyra recognises the dataset, or
   asks when two layouts look alike.
2. **Choose** a scene, who recognises objects (the neural network, or the labels
   supplied with the recording) and how detail is spent. When the network cannot
   run, the form says why.
3. **Build the map.** Frames appear as they are mapped, with the time left. The
   finished map is cached, so opening the same scene again takes seconds.
4. **Look around.** Play, seek, orbit, or click a spot to inspect it.
5. **Results** measures memory, speed and accuracy on the open scene.

| View | Shows |
| --- | --- |
| Objects | Semantic class of each cell |
| Drivable | Drivable, blocked or unknown |
| Moving | Vehicles and people, by motion state |
| Detail | Cell size, 5 to 40 cm |
| Height | Height relative to the road |
| Raw scan | The newest scan, before mapping |

What the interface claims, and what it does not:

- A cell with anything standing more than 0.12 m above its ground is shown as
  blocked, whatever its averaged drivable evidence says. The limit is the
  mapper's own `step_limit_m`. Unknown is never shown as drivable.
- The map on screen gathers cells from recent scans for display. This never
  feeds the mapper.
- After a seek, the preceding 24 scans are replayed first, so the map is not
  empty around the vehicle.
- The dense 3D grid in Results is labelled as calculated. Labels supplied with a
  recording are never scored as recognition.

## Checks

```sh
npm test
npm run check
npm run build
```

`npm run build` compiles the page used by both the localhost server and the Tauri shell
(`npm run tauri:build:frontend` is the same build under its Tauri alias).
End-to-end desktop coverage is the Rust packaged suite in `src-tauri/`
(real-data flow on the staged bundle; see `reports/closure/tauri/RESULT.md`).
Data/engine acceptance remains in the root runtime test suite.

## Packaging

Tauri builds the Linux deb/rpm/AppImage, Windows NSIS, and macOS DMG bundles
(see `src-tauri/tauri.conf.json` and `.github/workflows/builds.yml`).
Run `npm run tauri:build` on the target OS. A release package must stage a
backend directory with `scripts/stage_tauri_backend.py` (built on
`scripts/package_backend.py`).
For a standalone executable without installer bundles, run
`npm run tauri:build -- --no-bundle` from `apps/desktop`. Use the Tauri production
build, not plain `cargo build --release`: the production build enables Tauri's
custom protocol and embeds the frontend instead of loading the development URL
at `127.0.0.1:1420`. No Vite server is needed to launch the installed app.
On Linux, a per-user standalone installation can place `resources/backend/`
beside the executable; the app resolves that bundle when system resources are
not installed.

The staging command copies only the allowlisted application packages, configs,
native mapper and supplied Python runtime. It rejects mapper paths outside the
checkout and writes a size/SHA-256 manifest. `verify_backend` validates that
manifest; the desktop's runtime discovery checks for its presence and runtime
entrypoint, not every file hash on each launch.

```text
backend/
  runtime/ viewer/ datasets/ perception/ benchmarks/ configs/
  bin/veyra_runtime[.exe]
  python/bin/python3          # Linux/macOS; relocatable distribution
  python/python.exe          # Windows
  manifest.json
```

The Python distribution must include its required dependencies, the native
backend must have its shared libraries, and paths must remain valid after
installation. Models/datasets remain explicit external assets. A missing staged
bundle cannot count as runnable. Process errors preserve bounded stderr context;
restart is explicit rather than an automatic three-attempt retry policy.
Normal shutdown asks the runtime to close its mapper and then closes stdin.
The supervisor escalates to killing/reaping the Python child after a bounded
wait. Forced whole-process-tree cleanup on every OS is not claimed verified.

`.github/workflows/builds.yml` makes the installers for Windows, macOS (Apple
silicon and Intel) and Linux on their own systems, starts the built app, and maps
a small recording with it. Pull requests keep the installers for 14 days on the
run page. Signing/notarization is separate from a successful build or publish;
do not describe a bundle as signed unless release provenance verifies it.

### Automatic releases

A push to `main` that changes more than documentation also publishes a GitHub
Release, once all four builds succeed. The number of the Builds run is the patch
version: with a checked-in version of `0.2.0`, run 12 publishes `v0.2.12`. Runs
that publish nothing leave gaps. Keep the checked-in version as the start of the
series rather than stamping it back into Git. A pushed `v*` tag publishes that
exact version, and so does starting Builds by hand with a version; starting it
without one only builds. Semantic prerelease versions do not become the stable
download.

The version is stamped before staging so the backend manifest and installer
agree. Each native job verifies a relocated bundled Python runtime, its
dependencies and mapper before the production Tauri build. Only after all four
platform jobs succeed are the Linux `.deb`/`.rpm`/`.AppImage`, Windows NSIS
installer and both macOS DMGs assembled with checksums. Uploads go into a draft
pinned to the built commit; publication exposes the complete release. Published
assets are not overwritten on retries. A failed build leaves the previous
stable release available.

Running releases are not cancelled by new pushes. GitHub concurrency retains
one pending run per ref, so rapid pushes can supersede a pending build; the
latest queued main state is built after the active run finishes. This does not
automatically update apps already installed on user machines.

No Python installation or development server is required by the packaged app.
Datasets/model weights remain user-provided; Intel macOS currently lacks the
Patchwork++ backend. Native install/launch testing and OS signing/notarization
are distinct from these packaging checks. Windows/macOS security warnings can
remain until signing credentials are configured.

### macOS specifics

- **Framework Python is made self-contained.** Python.org and Homebrew
  interpreters are framework builds. Staging finds their real prefix through
  the `executable` key in `pyvenv.cfg` and skips the base interpreter's
  site-packages. `relocate_darwin_python` then points the interpreter at the
  bundled `Python` dylib through `@loader_path`, copies every non-system dylib
  into `python/lib/vendored` (OpenSSL, xz, sqlite and mpdecimal from
  Homebrew), and ad-hoc re-signs each rewritten binary. Staging fails if any
  absolute non-system link remains. Without this step, a staged Homebrew
  interpreter still ran with `sys.prefix` pointing into `/opt/homebrew`.
- **The app bundle is ad-hoc signed and sealed**
  (`bundle.macOS.signingIdentity: "-"`), so `codesign --verify --deep --strict`
  passes. It is not notarized. A downloaded copy triggers Gatekeeper's
  unidentified-developer prompt: open it with Control-click → Open, or
  `xattr -dr com.apple.quarantine Veyra.app`. Set `APPLE_SIGNING_IDENTITY`
  and notarization credentials for real distribution.
- **The frontend build step has a pinned directory.** `beforeBuildCommand` and
  `beforeDevCommand` run in `apps/desktop` explicitly. Otherwise the Tauri CLI
  picks `landing-page/` as the frontend and the build fails.
- **CI creates an unstyled DMG from the signed app.** Tauri builds the `.app`;
  `scripts/package_macos_dmg.py` verifies its signature, copies it with `ditto`,
  adds the Applications shortcut, and creates/verifies a compressed image with
  `hdiutil`. It avoids Finder automation and Tauri's editable-image detach step,
  which timed out on Intel hosted runners. Both macOS architectures use this path.

The configured native runners do not prove latest macOS, Windows 11 or Ubuntu
install-and-launch compatibility. The [recorded Linux packaged-runtime checks](../../reports/closure/tauri/RESULT.md#phase-b-packaged-runtime)
describe their own build and verification scope; repeat installation and launch
checks for the release and platform being distributed.

## Runtime boundaries

In the desktop app, Rust owns native pickers, export paths, process launch and named commands
(`open_dataset`, `command`, `veyra://event`). The renderer has no shell/process
API. Bounded diagnostics, telemetry windows, GPU/display budgets and coalescing
are documented in the [product runtime](../../docs/product-runtime.md).

## Visual conventions

The map is the interface: it fills the window and controls float over it. Copy
is kept to labels and one short line where a choice needs it.

- Tokens live in `src/renderer/style.css`; map colours and legends in
  `src/renderer/views.ts`. Every legend entry is a class or range the map draws.
- System fonts; numbers use tabular figures.
- `src/assets/map.webp` is a 3840 × 2160 render of the app's own map of PandaSet
  scene 097.
- Motion respects `prefers-reduced-motion`.
