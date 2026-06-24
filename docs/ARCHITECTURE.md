# Architecture / 架构

> This repository is a **showcase of the offline evaluation & tuning methodology**
> for a loudness / AGC (Automatic Gain Control) audio kernel. The kernel itself
> is not included — see the "Bring your own kernel" note in `CMakeLists.txt`.
>
> 本仓库展示的是一套**离线评测与调参方法论**，用于响度 / AGC 音频内核。
> 内核本身不包含在内（见 `CMakeLists.txt` 的 "Bring your own kernel" 说明）。

## Processing pipeline / 处理流水线

The CLI shell (`src/main.cc`) reads a PCM-16 WAV, runs the audio through the
kernel twice (a "V1" baseline path and a "V2" content-aware path), and writes
two output WAVs. A typical V2 kernel decomposes as:

CLI 壳（`src/main.cc`）读入 PCM-16 WAV，让音频分别走 V1 基线路径与 V2 内容感知路径
各跑一遍，输出两个 WAV。典型 V2 内核的分解如下：

```
┌─ main.cc ─────────────────────────────────────────────────┐
│  1. WavReader  opens the input                             │
│  2. Build kernel in V1 mode  → process → out_v1.wav        │
│  3. Build kernel in V2 mode  → process → out_v2.wav        │
│     (streamed in fixed frames, e.g. 1024 samples)          │
└────────────────────────────────────────────────────────────┘

V2 path (illustrative module decomposition):
  AudioProcessingModule::ProcessAudio
    └── TimeProcessor::ProcessAudio
          ├── MediaContentClassifier::ProcessFrame   (speech / music / mixed / …)
          └── GainController::Process (per channel)
                └── TwoLevelCompressor
                      ├── LoudnessMeter        (BS.1770 K-weighting + sliding window)
                      ├── Peak follower        (fast envelope / limiter path)
                      └── multi-band gain curve + dual time-constant smoothing
```

## Components in this repo / 本仓组件

| Layer | What it is | Included? |
|---|---|---|
| **CLI shell** (`src/main.cc`) | Streams WAV through the kernel, dumps V1/V2 + optional classifier/telemetry CSV/JSON | ✅ yes |
| **stubs/** | Minimal stand-in headers so the kernel `.cc` files can compile without dragging in a full platform base layer | ✅ yes |
| **Algorithm kernel** | Loudness meter, classifier, compressor, gain controller | ❌ no (bring your own) |
| **Python eval toolkit** (`scripts/`) | BS.1770 metrics, classifier eval, auto-tune loop, step response, subjective/THD+N/PESQ | ✅ yes |

## Why stubs? / 为什么有 stubs？

A production kernel often depends on a platform "base" layer (logging, time,
threading, utils). Pulling all of that into an offline CLI is heavy and
platform-specific. `stubs/` provides minimal replacements for the few symbols
the algorithm translation units actually need (e.g. a `LOGI` macro, a
monotonic clock, a path helper), injected **before** the real headers via
`target_include_directories(BEFORE ...)`. This keeps the binary small, free of
external dependencies, and cross-platform — and it is completely transparent to
the algorithm sources (no source edits required).

生产内核常依赖平台 base 层（日志 / 时间 / 线程 / 工具）。把这些整体拖进离线 CLI 既重又
平台相关。`stubs/` 只为算法编译单元真正用到的少数符号提供最小替身（如 `LOGI` 宏、
单调时钟、路径辅助），通过 `target_include_directories(BEFORE ...)` 抢在真实头文件之前注入。
这样二进制小、无外部依赖、跨平台，且对算法源码完全透明（无需改任何源文件）。

## The CLI contract / CLI 约定

Every Python tool that drives the binary assumes this signature:

驱动二进制的所有 Python 工具都假设以下签名：

```
audio_offline_demo <input.wav> <out_v1.wav> <out_v2.wav> [options]
```

Key options (see README): `--frame`, `--target-v1`, `--target-v2`,
`--gain-params <json>`, `--dump-classifier-csv <path>`, `--telemetry-json <path>`.
Any binary honouring this contract can be evaluated by `scripts/`.

任何遵守该约定的二进制都能被 `scripts/` 评测。
