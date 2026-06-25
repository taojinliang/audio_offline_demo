# audio_offline_demo

**一套面向响度 / AGC 音频算法的离线评测与调参框架。**

[English → README.md](README.md)

对一整个目录的音频，用任意响度归一化 / 自动增益控制（AGC）内核各跑一遍，再用业界
标准客观指标（ITU-R BS.1770 响度、真峰值、响度范围、"泵浦"指数、THD+N、PESQ）和一个
内容分类器来衡量结果——全部命令行完成，速度约为实时的 600 倍。

> ### ⚠️ 这是方法论展示仓库——算法内核需自备
> 本仓库**有意不包含音频算法内核**。这里提供的是*评测框架、调参工作流、指标工具链
> 以及集成脚手架*——这些是可跨任意响度/AGC 实现复用的部分。C++ CLI 引用了一个外部
> 内核，**原样无法编译**，见[编译](#编译-c-cli)。而 **`scripts/` 下的 Python 评测工具完全
> 自包含**，对任何遵守下文简单 CLI 约定的二进制都能工作。

---

## 这是什么

当你做音频响度归一化（短视频信息流、直播、音乐 App 等）时，两个问题最关键：

1. **一致性**——不同来源的素材是否落到相同的主观响度，让用户不必反复去调音量条？
2. **质量**——增益控制是否引入可闻瑕疵（泵浦、失真、过度压缩）？

`audio_offline_demo` 用*客观且可复现*的方式回答这两点。它把 WAV 文件以两套配置
（"V1" 基线 vs "V2" 内容感知）喂给你的内核，再计算一整套指标，让你用硬数据而非拍脑袋
去对比算法或调参。

## 它是怎么建出来的（AI 辅助研发工作流）

本仓库同时是一份 **AI-coding 方法论展示**，而不只是一个音频工具。这里每个模块都由一套
**可复用、spec 驱动**的闭环产出——**头脑风暴 → 设计文档 → 计划 → 测试先行(红→绿)的
子 agent 实现 → 领域代码评审 → 指标验证**——而非「让 AI 一把梭写」。`scripts/` 下的评测
工具链是测试先行搭起来的:**6 个模块共 48 个单测**(46 通过、2 个因环境跳过),覆盖 25 个
命令行工具。

- 工作流本体，含每个阶段的可复用提示词模板:
  [`docs/AI-CODING-WORKFLOW.md`](docs/AI-CODING-WORKFLOW.md)
- 评审 AI 生成 DSP 代码所用的领域清单:
  [`docs/CODE-REVIEW-CHECKLIST.md`](docs/CODE-REVIEW-CHECKLIST.md)
- 一份实战案例——把工作流端到端用到 AGC 项目上、逐步对照 git 证据:
  [`docs/CASE-STUDY-AGC.md`](docs/CASE-STUDY-AGC.md)

## 能力

- **批量 A/B 评测**——一条命令把整个语料过一遍 V1 vs V2，得到逐文件与跨文件统计。
- **BS.1770 响度套件**——Integrated/Short-term/Momentary LUFS、跨文件响度 σ（核心一致性
  指标）、LRA、真峰值（dBTP）、PLR。
- **泵浦指数**——对响度包络在 2–8 Hz 频段做 FFT，这是人耳对 AGC "呼吸感" 最敏感的频段。
- **阶跃响应**——attack/release 收敛时间（T63/T95/T99、过冲）。
- **THD+N 与 PESQ**——失真与感知质量回归检查。
- **内容分类器评测**——4 类媒体分类器（speech / speech_with_bgm / music / mixed）的混淆
  矩阵 / P-R-F1，外加逻辑回归训练器与阈值扫描。
- **自动调参闭环**——`编译 → 分类 → AGC 评测 → 追加 ledger`，含可复现参数快照。
- **主观试听清单**——生成含 原始/V1/V2 链接 + 客观指标参考的 xlsx，供盲听 A/B 打分。

## 目录结构

```
audio_offline_demo/
├── CMakeLists.txt          # C++ CLI 构建（需外部内核）
├── src/main.cc             # CLI 壳：流式把 WAV → 内核 → V1/V2 输出
├── stubs/                  # 最小替身头文件（见 docs/ARCHITECTURE.md）
├── test/                   # 单元测试（示例性质，需内核才能跑）
├── presets/example.json    # --gain-params 覆盖示例（占位值）
├── requirements.txt        # 评测工具链的 Python 依赖
├── docs/ARCHITECTURE.md    # 流水线、stubs 由来、CLI 约定
└── scripts/
    ├── agc_eval/           # 响度/动态/真峰/泵浦/THD+N/PESQ + 报告
    │   └── README.md       # ← 指标详解词表（建议先读）
    ├── classifier_eval/    # 4 类分类器评测、LR 训练、阈值扫描
    ├── rule_based_classifier/  # 规则式内容分类器(无模型) + 15 个测试
    ├── auto_tune/          # 迭代驱动、指标 ledger、参数快照
    ├── build_testset/      # 把原始素材转成 PCM-16 WAV 测试集
    └── utils/              # 真峰 FIR、混音、归一化、数据集辅助
```

## 快速开始

### Python 工具链（可独立使用）

评测脚本只需要一个遵守 CLI 约定的二进制，不依赖内核源码。

```bash
pip3 install -r requirements.txt

# 对一个目录批量评测（输出 原始 / V1 / V2 三组表）
scripts/agc_eval/run_eval.sh /path/to/wavs ./eval_out --full

# 测你二进制的阶跃响应
python3 scripts/agc_eval/algo_characteristics.py --demo /path/to/your_binary
```

所有工具假设的 **CLI 约定**：

```
your_binary <input.wav> <out_v1.wav> <out_v2.wav> [--gain-params preset.json] [--dump-classifier-csv f.csv] [--telemetry-json t.json]
```

### 编译 C++ CLI

CLI 链接一个**不在本仓内**的外部响度/AGC 内核。要编译，请把 `AEMON_ROOT` 指向一个
提供了所引用编译单元与头文件的目录树（集成约定在 `CMakeLists.txt` 内注释说明）：

```bash
mkdir -p build && cd build
cmake .. -DAEMON_ROOT=/path/to/your/kernel
make -j4
```

没有内核时 `cmake` 会以明确错误停下——这是预期行为。

## 指标

每个指标都配有"看什么 / 为什么重要 / 怎么读"的说明，完整词表见
[`scripts/agc_eval/README.md`](scripts/agc_eval/README.md)。摘要：

| 指标 | 反映 | 好的表现 |
|---|---|---|
| **跨文件 LUFS-I σ** | 语料级响度一致性 | 越小越好（≈1–2 LU） |
| **LUFS-S σ / LUFS-M Δ** | 单文件内响度稳定性 | 越小越好 |
| **LRA / PLR** | 动态范围保留度 | 不被压扁（不劣于原始） |
| **真峰值 (dBTP)** | inter-sample 过冲 / 削波风险 | ≤ −1 dBTP |
| **Pump%** | 增益环路 2–8 Hz "呼吸感" | 对比 pre/post AGC |
| **阶跃响应** | attack/release 收敛 | 快、低过冲 |
| **THD+N / PESQ** | 失真 / 感知质量 | 回归守门 |

## 设计决策

- **用 `stubs/` 而非整套平台 base 层**——让离线二进制小巧、无依赖、跨平台，且对内核
  源码透明。详见 `docs/ARCHITECTURE.md`。
- **复用内核自身的 WAV I/O**——demo 读写 WAV 走的是内核做 audio dump 的同一套代码，
  I/O 行为完全一致。
- **`--gain-params <json>` 覆盖**——免 rebuild 即可覆盖任意 preset 字段，支持快速离线
  参数 A/B（`presets/example.json` 演示了字段结构）。

## 已知限制

- **仅支持 PCM-16 WAV**——其它格式请先用 ffmpeg 转换
  （`ffmpeg -i in.mp4 -ac 2 -ar 48000 -f wav -acodec pcm_s16le out.wav`）。
- **单文件单线程**——内核本身已约 600 倍实时。
- 随仓提供的 preset 数值均为**示例占位值**，非生产调参，请替换为你自己的参数。

## 许可

[Apache License 2.0](LICENSE)。署名与第三方 Python 依赖清单见 [`NOTICE`](NOTICE)。
```
