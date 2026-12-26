# Memory comparison

## Question

Does a dedicated WebKitGTK window use less memory than opening the same DSH UI
in Firefox, and by how much?

## Method

- Measured on 23 December 2026.
- One DSH `0.3.0-rc.4` Host (`dsh --profile web --no-open --port 0`) served
  both frontends. The Host's own memory was **not** double-counted.
  (The benchmark deliberately uses an ephemeral port; the port does not affect
  the memory comparison.)
- The desktop app ran with `--url` (attach mode), so its process tree contained
  only the Python/GTK shell, WebKitGTK processes and the page renderer.
- Firefox 162 ran with `--new-instance --no-remote` and a throwaway profile,
  opened to the same URL, with one tab.
- Measurement is the sum of **PSS** (proportional set size from
  `/proc/<pid>/smaps_rollup`, exposed by `psutil.Process.memory_full_info()`)
  over each frontend's process tree. PSS divides shared pages among the
  processes using them, unlike summing RSS.
- Both runs used X11 (`GDK_BACKEND=x11`, `MOZ_ENABLE_WAYLAND=0`), the same
  desktop session, and the same 14 GiB machine.
- Warm-up: 18 s for the app, 22 s for Firefox. Two paired runs; the median is
  reported.
- Environment: Fedora 45 (KDE Plasma), Python 3.15, Node 24.24, GTK 3.24,
  WebKitGTK 2.54.5, Firefox 162.0, DSH 0.3.0-rc.4.

## Results

| Component | Desktop app | Firefox (1 tab) |
|---|---:|---:|
| UI frontend PSS | **451.1 MB** | **969.5 MB** |
| Shared DSH Host PSS | 201.7 MB | 201.7 MB |
| Total | 652.9 MB | 1171.2 MB |

- Frontend saving: **518.4 MB (53.5%)**.
- Full-stack saving with the one shared Host: **518.4 MB (44.3%)**.
- Individual runs:
  - App frontend: 446.4 / 455.8 MB
  - Firefox frontend: 944.4 / 994.7 MB
  - Host: 201.8 / 201.6 MB

The app's frontend breaks down roughly as:

| Process | PSS |
|---|---:|
| WebKitWebProcess (DSH page) | ~320 MB |
| Python/GTK shell | ~95 MB |
| WebKitNetworkProcess | ~27 MB |
| Image decoding helpers | ~8 MB |

The DSH Host is required in both setups; the point of the app is to avoid
paying for a second full browser stack on top of it. Firefox with additional
tabs — the case named in the original request — can only use more memory than
the one-tab baseline above.

Raw results, including the per-process breakdowns:
[memory-results.json](memory-results.json).

## Reproduce

```bash
python3 tools/measure_memory.py --runs 2 --json docs/memory-results.json
```

Requirements: Linux, `psutil`, Firefox, a graphical session, and no already
running DeepSeek Harness Desktop window (it is a single-instance app; the tool
refuses to measure an unrelated existing instance). The Firefox profile is
temporary; your normal browser profile is not touched.

The exact numbers will vary with DSH version, profile data, number of sessions,
page open, GPU/driver, theme and distribution. The comparison is most useful
for the relative size of the frontend overhead.
