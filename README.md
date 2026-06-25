# audio_offline_demo

**An offline evaluation & tuning framework for loudness / AGC audio algorithms.**

[中文文档 → README.zh-CN.md](README.zh-CN.md)

Run any loudness-normalization / Automatic Gain Control (AGC) kernel over a folder
of audio files, then measure the result with industry-standard objective metrics
(ITU-R BS.1770 loudness, true-peak, loudness range, "pumping" index, THD+N, PESQ)
and a content classifier — all from the command line, ~600× faster than real time.

> ### ⚠️ This is a methodology showcase — bring your own kernel
> The audio **algorithm kernel is intentionally not included** in this repository.
> What you get here is the *evaluation harness, the tuning workflow, the metrics
> toolkit, and the integration scaffolding* — the parts that are reusable across
> any loudness/AGC implementation. The C++ CLI references an external kernel and
> **will not compile as-is**; see [Building](#building). The **Python evaluation
> tools under `scripts/` are fully self-contained** and work against *any* binary
> that honours the simple CLI contract below.

---

## What it is

When you ship audio loudness normalization (think: short-video feeds, live
streams, music apps), two questions dominate:

1. **Consistency** — do clips from different sources land at the same perceived
   loudness, so users don't keep reaching for the volume slider?
2. **Quality** — does the gain control introduce audible artifacts (pumping,
   distortion, over-compression)?

`audio_offline_demo` answers both *objectively and repeatably*. It feeds WAV
files through your kernel in two configurations ("V1" baseline vs. "V2"
content-aware), then computes a battery of metrics so you can compare algorithms
or tune parameters with hard numbers instead of guesswork.

## How this was built (AI-coding workflow)

This repo is also a **showcase of an AI-coding methodology**, not just an audio
tool. Every module here was produced by a repeatable, spec-driven loop —
**Brainstorm → Spec → Plan → test-first (red→green) sub-agent implementation →
domain code review → metric verification** — rather than free-form "ask the AI to
write it". The eval toolkit under `scripts/` was built test-first: **48 unit tests
across 6 modules** (46 passing, 2 environment-skipped) over 25 command-line tools.

- The workflow, with reusable prompt templates for each stage:
  [`docs/AI-CODING-WORKFLOW.md`](docs/AI-CODING-WORKFLOW.md)
- The domain checklist used to review AI-generated DSP code:
  [`docs/CODE-REVIEW-CHECKLIST.md`](docs/CODE-REVIEW-CHECKLIST.md)
- A worked case study — the workflow applied end-to-end to the AGC project,
  mapped to git evidence: [`docs/CASE-STUDY-AGC.md`](docs/CASE-STUDY-AGC.md)

## Features

- **Batch A/B evaluation** — run a whole corpus through V1 vs. V2, get per-clip
  and cross-clip statistics in one command.
- **BS.1770 loudness suite** — Integrated/Short-term/Momentary LUFS, cross-clip
  loudness σ (the headline consistency metric), LRA, true-peak (dBTP), PLR.
- **Pumping index** — FFT of the loudness envelope in the 2–8 Hz band, where the
  ear is most sensitive to AGC "breathing".
- **Step response** — attack/release convergence time (T63/T95/T99, overshoot).
- **THD+N & PESQ** — distortion and perceptual-quality regression checks.
- **Content classifier evaluation** — confusion matrix / precision-recall-F1 for
  a 4-class media classifier (speech / speech-with-bgm / music / mixed), plus a
  logistic-regression trainer and threshold sweeps.
- **Automated tuning loop** — `compile → classify → AGC eval → append ledger`,
  with reproducible parameter snapshots.
- **Subjective listening sheets** — generate an xlsx with original/V1/V2 links
  and objective references for blind A/B scoring.

## Repository layout

```
audio_offline_demo/
├── CMakeLists.txt          # C++ CLI build (requires an external kernel)
├── src/main.cc             # CLI shell: stream WAV → kernel → V1/V2 outputs
├── stubs/                  # minimal stand-in headers (see docs/ARCHITECTURE.md)
├── test/                   # unit tests (illustrative; need the kernel to run)
├── presets/example.json    # example --gain-params override (placeholder values)
├── requirements.txt        # Python deps for the eval toolkit
├── docs/ARCHITECTURE.md    # pipeline, stubs rationale, CLI contract
└── scripts/
    ├── agc_eval/           # loudness/dynamics/true-peak/pumping/THD+N/PESQ + reports
    │   └── README.md       # ← detailed metric glossary (read this)
    ├── classifier_eval/    # 4-class classifier eval, LR training, threshold sweeps
    ├── rule_based_classifier/  # rule-based content classifier (no model) + 15 tests
    ├── auto_tune/          # iteration driver, metrics ledger, param snapshots
    ├── build_testset/      # prepare PCM-16 WAV test sets from raw media
    └── utils/              # true-peak FIR, mixing, normalization, dataset helpers
```

## Getting started

### The Python toolkit (works standalone)

The evaluation scripts only need a binary that follows the CLI contract — they
do not depend on the kernel source.

```bash
pip3 install -r requirements.txt

# Batch evaluate a folder against your binary (original / V1 / V2 tables)
scripts/agc_eval/run_eval.sh /path/to/wavs ./eval_out --full

# Step response of your binary
python3 scripts/agc_eval/algo_characteristics.py --demo /path/to/your_binary
```

**CLI contract** every tool assumes:

```
your_binary <input.wav> <out_v1.wav> <out_v2.wav> [--gain-params preset.json] [--dump-classifier-csv f.csv] [--telemetry-json t.json]
```

### Building the C++ CLI

The CLI links an external loudness/AGC kernel that is **not part of this repo**.
To build, point `AEMON_ROOT` at a tree providing the referenced translation
units & headers (the integration contract is documented inline in
`CMakeLists.txt`):

```bash
mkdir -p build && cd build
cmake .. -DAEMON_ROOT=/path/to/your/kernel
make -j4
```

Without a kernel, `cmake` stops with a clear error — this is expected.

## Metrics

Each metric ships with a "what / why / how to read it" explanation. See the full
glossary in [`scripts/agc_eval/README.md`](scripts/agc_eval/README.md). Highlights:

| Metric | Reads | Good when |
|---|---|---|
| **Cross-clip LUFS-I σ** | loudness consistency across a corpus | small (≈1–2 LU) |
| **LUFS-S σ / LUFS-M Δ** | within-clip loudness stability | small |
| **LRA / PLR** | dynamic-range preservation | not crushed vs. original |
| **True Peak (dBTP)** | inter-sample overshoot / clipping risk | ≤ −1 dBTP |
| **Pump%** | 2–8 Hz "breathing" from the gain loop | compare pre/post AGC |
| **Step response** | attack/release convergence | fast, low overshoot |
| **THD+N / PESQ** | distortion / perceptual quality | regression guard |

## Design decisions

- **`stubs/` instead of a full platform base layer** — keeps the offline binary
  small, dependency-free and cross-platform, transparently to the kernel
  sources. See `docs/ARCHITECTURE.md`.
- **Reuse the kernel's own WAV I/O** — the demo reads/writes WAV through the same
  code path the kernel uses for its audio dumps, so I/O behavior matches exactly.
- **`--gain-params <json>` overrides** — tune any preset field without
  recompiling, enabling fast offline parameter A/B (`presets/example.json` shows
  the schema).

## Limitations

- **PCM-16 WAV only** — convert other formats with ffmpeg first
  (`ffmpeg -i in.mp4 -ac 2 -ar 48000 -f wav -acodec pcm_s16le out.wav`).
- **Single-threaded per file** — the kernel is already ~600× real time.
- The shipped preset values are **illustrative placeholders**, not production
  tuning. Plug in your own.

## License

[Apache License 2.0](LICENSE). See [`NOTICE`](NOTICE) for attribution and the
list of third-party Python dependencies.
