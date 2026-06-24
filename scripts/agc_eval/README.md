# Audio Eval —— 音量均衡算法离线客观评测

对一组 WAV 文件计算 BS.1770 响度、动态、真峰值、泵浦指数等客观指标，以及独立的 **Step Response** 收敛性测量，用于 V1/V2 算法或不同参数 preset 的对比。

## 安装

```bash
pip3 install -r requirements.txt
```

依赖：`numpy`、`scipy`、`soundfile`、`pyloudnorm`。

## 包含工具

| 文件 | 用途 | 类型 |
|---|---|---|
| `evaluate.py` | 一组 WAV 的批量响度/动态/泵浦指标 | 客观 |
| `step_response.py` | 阶跃响应：测 attack/release 收敛时间 | 客观 |
| `pesq_score.py` | **主观感知质量**评分（ITU-T P.862，与 MOS 对齐） | 主观 |
| `thd_n.py` | THD+N：纯音失真测量（检测软压缩引入的谐波） | 客观 |
| `gain_histogram.py` | 从输入/输出包络反推 gain 时序，输出分布 | 诊断 |
| `subjective_eval.py` | 批量跑 V1/V2 并生成主观试听清单 xlsx（含客观指标参考） | 主观 |

### 工具选型表

| 想知道什么 | 用哪个工具 |
|---|---|
| V1/V2 整体响度对齐能力 | `evaluate.py` 看 LUFS-I σ |
| 单素材内是否有"泵浦/呼吸"感 | `evaluate.py` 看 Pump% |
| AGC 收敛多快 | `step_response.py` 看 T63%/T95% |
| **听起来 V2 比 V1 更舒服还是更不自然** | `pesq_score.py` |
| 软压缩有没有把音轨搞失真 | `thd_n.py` |
| AGC 在素材上"具体动了多少 dB" | `gain_histogram.py` |

---

## 一条命令出完整报告：run_eval.sh --full

```bash
scripts/agc_eval/run_eval.sh <input_dir> [output_dir] --full
```

`--full` 自动启用 `--by-v2-class` + `--csv`，并在运行期保留 v1/v2 中间 wav 以计算 gain，
跑完生成 `<output_dir>/FULL_REPORT.md`，整合语料级三部分：

- **§1 语料稳态指标**（evaluate.py 的 9 指标，按 V2 分类）
- **§2 Gain 分布**（gain_histogram，按 V2 分类）
- **§3 汇总总览表**（每类核心指标一览）

注：
- **算法固有特性（阶跃响应 / THD+N）不在 `--full` 内**——它们只取决于算法参数、与评测语料无关，改用下面的 `algo_characteristics.py` 按需单独跑。
- **pesq 也不在 `--full` 内**（仅适用真实语音、需参考、V2<V1 为设计预期，易误读），仍用 `pesq_score.py` 手动跑。

### 算法固有特性：algo_characteristics.py

```bash
scripts/agc_eval/algo_characteristics.py --demo build/audio_offline_demo
```

合成信号跑一次，测 V1/V2 的阶跃响应（attack/release 的 T63/T95/T99/overshoot/steady）+ 1kHz 纯音 THD+N。
结果只随算法参数（attack/release/limiter/compressor）变化，**改了这些参数才需要重跑**，与语料无关。

---

## evaluate.py：批量指标

```bash
# 单组
python3 evaluate.py file1.wav file2.wav

# 多组对比（V1 vs V2）
python3 evaluate.py \
    --label V1 v1/*.wav \
    --label V2 v2/*.wav

# 同时写 CSV
python3 evaluate.py --csv result.csv file1.wav file2.wav
```

### 指标详解

每个指标后面都标注 **"看什么"**、**"为什么重要"**、**"怎么读"**。

#### 1. LUFS-I（Integrated Loudness）

- **看什么**：整段音频的"平均响度"（按 ITU-R BS.1770-4 K 加权 + 两级 gating 的标准计算）
- **为什么重要**：是音乐流媒体平台（Spotify/Apple Music/YouTube）做响度归一化的基准；广电规范（EBU R128/-23 LUFS、ATSC A/85/-24 LKFS）的核心指标
- **怎么读**：单位 LUFS（≈ dB），值越大越响。短视频常用 -16 LUFS，音乐 -14 LUFS，广电 -23 LUFS
- **AGC 评估角度**：经过音量均衡后所有素材的 LUFS-I 应接近目标值

#### 2. LUFS-I σ（跨样本 Integrated Loudness 标准差）★

> **核心指标**：V1 设计文档"方差从 155→14"就是这个。

- **看什么**：≥2 个样本时自动输出；多个素材的 LUFS-I 的标准差
- **为什么重要**：直接反映"音量均衡器把不同源拉到一致响度的能力"
- **怎么读**：σ 越小越好。原始素材 σ 通常 5–15 LU；好的 AGC 应能降到 1–2 LU
- **典型场景**：用户在直播间/短视频之间切换时是否需要频繁调音量

#### 3. LUFS-S σ（单素材内 short-term 标准差）

- **看什么**：单个素材内部，每 100ms 滑窗一次的 3s short-term LUFS 序列的标准差
- **为什么重要**：捕捉"忽大忽小"的不舒适感（用户在同一个素材内的体验）
- **怎么读**：单位 LU。完全稳定 = 0；剧烈起伏 ≥ 5
- **AGC 评估角度**：好的 AGC 应在 ≤ 1 LU；过度抑制（pumping）会让这个值上升

#### 4. LUFS-M Δ（单素材内 momentary max−min）

- **看什么**：同一素材内 400ms momentary LUFS 序列的最大-最小差
- **为什么重要**：捕捉**最严重的瞬时跳变**（比 σ 更极端）
- **怎么读**：单位 LU。原始爆破音/突兀场景切换可能 ≥ 15；好的 AGC 应控制在 ≤ 3
- **AGC 评估角度**：检测启动瞬变、阶跃响应、内容切换抖动

#### 5. LRA（Loudness Range）

- **看什么**：BS.1770-3 双门限（-70 LUFS 绝对 + mean-20 LU 相对）后的 P10-P95 分位差
- **为什么重要**："动态范围"的客观度量。压缩器把动态压扁会降低 LRA
- **怎么读**：单位 LU。古典乐 LRA ~20，流行乐 ~10，新闻播音 ~5
- **AGC 评估角度**：
  - 音乐内容：处理后 LRA 不应明显小于原始（不能压扁）
  - 语音内容：可以适度降低 LRA（强抬升小声段）

#### 6. True Peak（dBTP）

- **看什么**：4× 过采样后取绝对值最大值，对齐 ITU-R BS.1770 真峰值算法
- **为什么重要**：普通 sample peak 会漏掉 inter-sample peak（重采样/编码后才出现的过冲），引发数字过载
- **怎么读**：单位 dBTP。**必须 ≤ -1 dBTP**（业界惯例，留 1dB 余量给后续编码）
- **AGC 评估角度**：限幅器是否兜底；处理后峰值是否过线

#### 7. PLR（Peak-to-Loudness Ratio）

- **看什么**：`PLR = dBTP - LUFS-I`，单个素材的"峰值与平均响度的距离"
- **为什么重要**：反映动态保留度。**PLR 越小说明信号被压扁越严重**
- **怎么读**：
  - 音乐：PLR ≥ 10（古典 ≥ 15）
  - 语音：PLR 7-10
  - 广播限幅器输出：PLR ≈ 6-8
  - 严重 brickwall 限幅：PLR ≤ 5
- **AGC 评估角度**：处理后 PLR 不应明显小于原始（V2 不应比 V1 把音乐压得更扁）

#### 8. Pump%（泵浦指数）

- **看什么**：包络（50ms RMS 平滑）的 FFT，2-8Hz 频段能量占 0.5-30Hz 总能量的比
- **为什么重要**：人耳对 2-8Hz 的响度调制最敏感，AGC 引起的"呼吸感"集中在这个频段
- **怎么读**：百分比。
  - 0–10%：正常（音频自带的低频节奏 / 无 AGC 振荡）
  - 10–30%：有轻微泵浦（可能可闻）
  - ≥ 30%：明显呼吸感
- **守门**：稳态信号（包络变化 < 1%）直接返 0，避免 FFT 噪声放大假阳性
- **AGC 评估角度**：**正确用法是对比同一素材 pre/post AGC 的 pump 差值**，不要单看绝对值

#### 9. Pump% avg（跨样本平均泵浦）

- 多个素材的 Pump% 平均，更稳的整体评估

---

### 准入门槛建议（V2 必须满足）

| 指标 | V2 阈值 |
|---|---|
| 跨样本 LUFS-I σ | ≤ V1 的 80% |
| 单样本 LUFS-S σ | 平均 ≤ V1，且单样本 ≤ 3 LU |
| 单样本 LUFS-M Δ | ≤ 5 LU |
| 音乐素材 PLR | ≥ V1（不能更扁） |
| 单样本 dBTP | ≤ -1 dBTP |
| Pump% 平均 | ≤ V1 |

---

## step_response.py：阶跃响应测量

测量 AGC 算法的**收敛速度**（attack / release 时间常数的实际表现），是稳态指标（evaluate.py）的关键补充。

### 用法

```bash
python3 step_response.py \
    --demo /path/to/audio_offline_demo \
    --output /tmp/step_eval

# 自定义阶跃幅度（默认 -30 → -10 dBFS，模拟"小→大"突变）
python3 step_response.py --demo ... --from-db -30 --to-db -10
# release 测量：大→小
python3 step_response.py --demo ... --from-db -10 --to-db -30 --tag release
```

### 输出

```
[step] Generated step input: /tmp/step_eval/step_input.wav
       前 3.0s = -30 dBFS, 后 3.0s = -10 dBFS

[step] V1 attack response:
  T63% (1τ)  = 142 ms    ← gain 达到目标 63% 的时间
  T95% (3τ)  = 612 ms    ← 实际可闻"对齐"时间
  T99%       = 1240 ms
  overshoot  = 0.3 dB    ← 收敛过冲（>0 表示有振铃）
  steady_db  = -13.7     ← 收敛后稳态值

[step] V2 attack response:
  T63%       = 78 ms     ← V2 收敛比 V1 快 1.8 倍
  T95%       = 305 ms
  T99%       = 685 ms
  overshoot  = 0.0 dB    ← 无过冲
  steady_db  = -12.4
```

同时输出 `step_v1.wav` / `step_v2.wav`（处理后音频）和 `gain_trace.csv`（增益时序曲线，可以画图）。

### 阶跃响应的解读

| 指标 | 含义 | V1 vs V2 期望 |
|---|---|---|
| T63% | 一阶系统时间常数 τ，gain 到达目标 63% | V2 应 ≤ V1（更快收敛） |
| T95% | 3τ，常被认为"听起来已经稳定"的点 | V2 应 ≤ V1 |
| T99% | 完全收敛 | 差距应不大 |
| overshoot | 过冲量（dB） | V2 应 ≤ V1，最好 0（无振铃） |
| steady_db | 收敛后稳态输出 | 应接近 target_dbfs |

---

---

## pesq_score.py：感知质量评分（主观对齐）★

测量 V1/V2 输出与"理想线性归一参考"之间的感知差异，用 ITU-T P.862 PESQ。

### 用法

```bash
# 注意：参考必须是真实语音录音（PESQ 内置 VAD，合成正弦/噪声会被拒）
python3 pesq_score.py --reference real_speech.wav \
    --processed v1.wav --label V1 \
    --processed v2.wav --label V2 \
    --target-lufs -16
```

### 输出示例

```
参考: real_speech.wav
  原始 LUFS-I → 归一到 -16.0 LUFS
  PESQ 模式: WB (16000 Hz, mono)

V1        PESQ-WB = 4.642    [极好（接近原始）]
V2        PESQ-WB = 2.026    [差（明显失真/音质损伤）]

对比小结：
  最佳: V1 (4.642)
  V2: 2.026  (比 V1 低 2.617)

  PESQ 解读：
    差距 < 0.05 → 听感无显著差异
    差距 0.05~0.20 → 轻微感知差异
    差距 > 0.20 → 主观可分辨（A/B 盲听能区分）
```

### 参考信号怎么定？

AGC 改变了响度——这是它的"功能"，不是失真，所以**不能直接拿原始音频做参考**（会被 PESQ 当成"音量不一致"扣分）。

本工具的做法：

1. 把原始音频用**纯线性增益**归一化到 `target-lufs`（无失真，理想 AGC 的等效行为）
2. 用归一化后的音频作为参考
3. PESQ(reference, V1_output) 与 PESQ(reference, V2_output) 对比

### 分数解读（WB 模式 1.04 ~ 4.64）

| 分数 | 含义 | 主观体验 |
|---|---|---|
| ≥ 4.0 | 极好 | 接近原始，无可闻差异 |
| 3.5–4.0 | 好 | 轻微可闻劣化，不影响理解 |
| 3.0–3.5 | 可接受 | 明显劣化但不烦人 |
| 2.5–3.0 | 一般 | 劣化烦人 |
| < 2.5 | 差 | 明显失真 / 音质损伤 |

### 重要坑（必读）

| 坑 | 表现 | 解决 |
|---|---|---|
| **必须真实语音** | NoUtterancesError | 用 macOS `say`、TTS、Common Voice 等真录音；合成正弦/噪声不行 |
| **最少 ~3s** | BufferTooShortError | 准备 5s+ 的样本（必要时 `ffmpeg -stream_loop` 拼接） |
| **AGC ≠ 透明** | V2 比 V1 PESQ 低很多 | 这正常！PESQ 偏好"接近线性增益参考"，动态压缩天然偏离参考 |
| **没法跨内容比绝对值** | 不同样本 PESQ 不可加 | 只在同一参考下比较 V1/V2 的相对差距 |

### 为什么 V2 PESQ 通常比 V1 低？

V1 几乎是纯线性放大（gain 几乎不变）→ 输出与"线性归一参考"几乎相同 → 高 PESQ。

V2 引入：
- 内容感知 preset 切换（kSpeech/kMusic/kMixed 不同参数）
- 双路径 limiter（peak path 在瞬态时压制）
- LUFS 追踪（gain 随 momentary 响度动态变化）

这些是 V2 的**设计目标**（更舒适听感、更稳跨样本一致性），但 PESQ 视角下都被记为"偏离参考"。

**正确解读**：

- PESQ 用于**回归测试**——确认 V2 没有引入意外的失真（比如重大软压缩 bug）
- PESQ 不是"听感打分"——主观偏好需要 A/B 盲听 + 业务指标（用户音量调节频次、留存率）
- V2 PESQ 比 V1 低 **0.5~1.5** 分是预期范围；超过 **2.0** 需要查是不是有过度处理

---

## thd_n.py：纯音失真测量

```bash
# 一条龙：合成 1kHz 纯音 → 跑 demo → 测 V1/V2 失真
python3 thd_n.py --auto-pipeline --demo /path/to/audio_offline_demo --output /tmp/thd

# 或分步
python3 thd_n.py --gen-tone /tmp/tone.wav --freq 1000 --level-db -12 --dur 3
./build/audio_offline_demo /tmp/tone.wav /tmp/v1.wav /tmp/v2.wav
python3 thd_n.py --input /tmp/tone.wav --processed /tmp/v1.wav --label V1 \
                                       --processed /tmp/v2.wav --label V2 --freq 1000
```

### 输出示例

```
  original    THD+N =  0.0055%   ( -85.2 dB)
  V1          THD+N =  0.0107%   ( -79.4 dB)
  V2          THD+N =  0.1642%   ( -55.7 dB)
```

### 解读

| THD+N% | dB | 含义 |
|---|---|---|
| < 0.001 | < -100 | 高端 DAC / 测试仪器级别 |
| < 0.1 | < -60 | 普通消费品（不可闻） |
| 0.1–1 | -60 ~ -40 | 轻度软压缩/平滑增益（一般不可闻） |
| 1–5 | -40 ~ -26 | 明显软压缩（仔细听可闻） |
| > 5 | > -26 | 硬限幅 / 过载（明显失真） |

### V2 比 V1 失真高的原因（实测）

V1 的 IIR 增益平滑 + 静态 attack/release 系数 → gain 接近常数 → 线性放大 → 失真极低。

V2 的双路径 + 内容感知 + LUFS 追踪 → gain 随 momentary 在 ±1 dB 范围抖动 → 时变增益本质上是 AM 调制 → 在主频两侧产生 sideband → THD+N 上升。

V2 的 0.16% 仍远低于可闻阈值（-55dB SNR），完全可接受。但如果调参后看到 ≥ 5% 就要警觉。

---

## gain_histogram.py：增益时序分布

```bash
python3 gain_histogram.py --input original.wav \
    --processed v1.wav --label V1 \
    --processed v2.wav --label V2

# 同时输出 CSV（每 10ms 一行，便于绘图）
python3 gain_histogram.py --input ... --processed ... --csv trace.csv
```

### 输出示例

```
=== V2 ===
  mean=+13.88 dB   median=+14.20 dB   std=1.21
  range: [+8.10, +16.29] dB    p10/p90: [+12.10, +15.42]
  时间占比: 抬升 (>+1dB) 100.0%   下压 (<-1dB)   0.0%   中性   0.0%

  gain 直方图：
   +11.0 dB     ██████████████                                3496  ( 9.73%)
   +12.0 dB     ████████████████████████████████              8105  (22.56%)
   +13.0 dB     ███████████████                               3839  (10.69%)
   +14.0 dB     ██████████████████████████████████            8641  (24.05%)
   +15.0 dB     ████████████████████████████████████████     10048  (27.97%)
```

### 解读

| 看什么 | 怎么用 |
|---|---|
| `mean` | AGC 平均拉升/压制了多少 dB（正=抬升，负=下压） |
| `std` | gain 是否抖动。**std 大 → AGC 频繁调整 → 可能引入泵浦** |
| `range` | 极值。max − min > 10 dB 说明 AGC 在素材内有大幅动态调整 |
| `pct_boost / pct_cut / pct_neutral` | 时间占比，反映 AGC 用了多少"压" vs "扬" |

### 应用场景

- **调参 A/B**：改完 V2 参数跑一遍，对比 mean 是否更接近期望、std 是否更小
- **诊断"听起来怪"**：std > 2 dB 通常意味着 gain 抖动大，可能感知到泵浦
- **Validate preset**：kSpeech preset 的 mean 应明显大于 kMusic（语音抬升更激进）

### 注意

- 用包络反推 gain，**有 ~30ms 滑窗误差**，看不到 sample 级精确 gain
- 输入 < silence_floor (-60dB) 的帧标 NaN 不参与统计
- 跨平台一致（不依赖算法 dump 接口）

---

## 已知局限与后续

### 整体局限

- 多声道按等权重折叠，常见立体声场景无影响
- Pump Index 不能区分音频自带低频节奏 vs AGC 振荡 → 必须看 pre/post 差值
- 短于 3s 素材 LUFS-S σ / LRA 不可计算
- step_response / thd_n / pesq_score / gain_histogram 都假设 demo 二进制接受 `<input> <out_v1> <out_v2>` 三参签名

### 还可以加的指标

| 指标 | 收益 | 实现成本 |
|---|---|---|
| **DNSMOS** (微软非侵入式 MOS) | 不需要 reference，对真实音频打分 | 中（需 onnxruntime + 预训练模型） |
| **POLQA** (P.863) | PESQ 升级版，对现代编码更准 | 高（商业 license） |
| **ViSQOL** (Google 开源) | 处理音乐 + 语音 | 中-高（需 Bazel 构建） |
| **多声道相位一致性** | 检测 V2 是否破坏立体声相位 | 低（互相关分析） |
| **per-sample gain dump** | 真正精确的 gain（不是包络反推） | 需在 V2 加 dump 接口 |

如有需要可以追加。
