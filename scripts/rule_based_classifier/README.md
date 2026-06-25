# Rule-Based Streaming Content Classifier (reference) / 规则式流式内容分类器(参考实现)

> The **rule-based** counterpart to the **trained** logistic-regression classifier
> under [`scripts/classifier_eval/`](../../scripts/classifier_eval/). This is
> method ③ in [`docs/CASE-STUDY-AGC.md`](../../docs/CASE-STUDY-AGC.md): the same
> 4-class problem (SPEECH / SPEECH_BGM / MIXED / MUSIC) solved with **no model and
> no training** — hand-designed signal features, dual envelopes, and hysteresis.
> Self-contained and tested; runs without the audio kernel.
>
> 这是 [`scripts/classifier_eval/`](../../scripts/classifier_eval/) 那个**训练出来的**
> 逻辑回归分类器的**规则式**对照版,即 [`docs/CASE-STUDY-AGC.md`](../../docs/CASE-STUDY-AGC.md)
> 里的方法 ③:同一个 4 分类问题,用**无模型、无训练**的方式解——手设信号特征、双包络、迟滞。
> 自包含、带测试,不依赖音频内核即可运行。

---

## Why keep both? / 为什么两个都留?

Same problem, two derivation methods — and choosing per constraint *is* the
engineering judgment:

同一个问题,两种参数来源方法——按约束选型本身就是工程判断:

| | Rule-based (this dir) / 规则式(本目录) | Trained LR (`scripts/classifier_eval/`) / 训练 LR |
|---|---|---|
| Parameters from / 参数来源 | hand-designed thresholds & weights / 手设阈值与权重 | learned from labeled data / 从标注数据训练 |
| Model burden / 模型负担 | none / 无 | a small linear model (coef+intercept) / 小线性模型 |
| When it fits / 适用 | tight port budget, zero model ops, full debuggability / 移植预算紧、零模型运维、要可调试 | accuracy matters and labeled data exists / 重精度且有标注数据 |
| Ports to C++ as / 移植为 | a few `if` thresholds + envelopes / 几个 if 阈值 + 包络 | a dot-product with exported weights / 导出权重做点积 |

Neither is "better" — they answer different constraints. The streaming prototype
chose rules (zero model burden, trivially portable); the production/eval path
uses a trained LR where data justifies it.

没有谁「更好」——它们回答不同约束。流式原型选规则(零模型负担、极易移植);
生产/评测链路在数据值得时用训练 LR。

## How the rule-based decision works / 规则式判决怎么做

Two axes, then three debounce mechanisms. / 两轴判决 + 三道防抖。

- **axis1 — spectral shape (scale-invariant):** `speech_score` / `music_score`
  weighted from low-frequency ratio and spectral centroid. A clear music margin
  (in dB) gates **MUSIC**.
  **轴1 — 谱形(尺度不变):**由低频占比与谱质心加权出语音/音乐分,音乐显著占优(dB 余量)门控 **MUSIC**。
- **axis2 — energy dominance:** on the voice-band absolute level, a fast
  foreground-peak envelope and a slow background-floor envelope; their gap
  `dominance_db` separates **SPEECH** (very weak background) / **SPEECH_BGM**
  (weak BGM) / **MIXED** (comparable) — even when the spectrum is identical and
  only the background level differs.
  **轴2 — 能量主导:**在语音带绝对电平上跑「前景快峰 / 背景慢谷」双包络,差值 `dominance_db`
  区分 **SPEECH / SPEECH_BGM / MIXED**——即便谱形相同、仅背景强弱不同也能分。
- **Three debounce mechanisms:** exponential score smoothing → minimum hold time
  (hysteresis) → step-through intermediate classes (no cross-skip). Silent frames
  don't vote; the last stable decision is kept.
  **三道防抖:**指数平滑 → 最小保持时间(迟滞) → 逐格过渡(禁止跨档硬跳)。静音帧不参与。

## Layout / 结构

```
rule_based_classifier/
├── features.py     # per-frame signal features (one FFT) / 逐帧信号特征
├── classifier.py   # ContentClassifier: 2-axis decision + 3-way debounce
├── params.py       # hand-designed config (all values, not learned) / 全为手设参数
└── tests/          # 15 unit tests, self-contained synthetic signals / 15 单测,自造合成信号
```

## Run the tests / 跑测试

```bash
pip3 install numpy scipy
python3 -m pytest scripts/rule_based_classifier -q     # from the repo root / 在仓库根目录
```

The tests synthesize their own signals (tones, voice-band noise with a syllabic
envelope, steady BGM), so they need **no audio kernel and no data** — including a
gain-invariance test proving SPEECH_BGM holds across a 26 dB level range.

测试自己合成信号(音调、带音节包络的语音带噪声、稳态 BGM),**不需要音频内核也不需要数据**
——其中一条增益不变性测试证明 SPEECH_BGM 判决在 26dB 电平范围内保持稳定。
