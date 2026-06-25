# Code-Review Checklist for AI-Generated Audio DSP / AI 生成音频 DSP 代码评审清单

> A domain checklist for reviewing audio-DSP code — written for the case where
> the first draft came from an AI agent. AI output compiles and reads cleanly,
> so generic "does it lint" review misses the failure modes that actually bite in
> DSP. Review against *these* instead. Part of the
> [AI-coding workflow](AI-CODING-WORKFLOW.md).
>
> 一份**音频 DSP 领域**的评审清单——专为「初稿出自 AI agent」的场景。AI 产出能编译、
> 读着顺,所以泛泛的「过不过 lint」会漏掉 DSP 真正会踩的坑。请对照**这份**评审。
> 属于 [AI 辅助工作流](AI-CODING-WORKFLOW.md) 的一环。

---

## How to use / 怎么用

For each changed module, walk the relevant sections and mark `[x] / [!] / [n/a]`.
A single `[!]` blocks merge until it has a test pinning the behavior. Don't take
the AI's explanation as proof — **a passing test is proof**.

对每个改动模块,走一遍相关小节,标 `[x] / [!] / [n/a]`。任何一个 `[!]` 都阻塞合并,
直到有测试把该行为钉住。别把 AI 的解释当证据——**跑绿的测试才是证据**。

---

## 1. Correctness & numerics / 正确性与数值

- [ ] **Rounding & units** — dB↔linear, LUFS offsets, and any `round/floor/cast`
      match the reference (e.g. BS.1770), not the agent's guess.
      舍入与单位 — dB↔线性、LUFS 偏移、所有 `round/floor/cast` 与参考标准一致,而非 agent 臆测。
- [ ] **Off-by-one in buffers/windows** — ring-buffer delay, sliding-window length,
      look-ahead alignment are exactly N samples, verified by a test.
      缓冲/窗口的 off-by-one — 环形缓冲延迟、滑窗长度、look-ahead 对齐恰好 N 个样本,有测试验证。
- [ ] **Frame-boundary behavior** — partial last frame, frame size not dividing the
      stream length, single-sample frames don't crash or drop tail samples.
      帧边界行为 — 末尾不满帧、帧长不整除流长、单样本帧不崩溃也不丢尾。
- [ ] **No NaN/Inf paths** — log of zero/negative, divide by RMS=0 (silence) are guarded.
      无 NaN/Inf 路径 — log(0/负)、除以 RMS=0(静音)都有防护。

## 2. Dynamics & artifacts / 动态与瑕疵

- [ ] **Smoothing constants** — attack/release time-constants are in the intended
      range; gain moves in the dB domain; no step that would pump audibly.
      平滑系数 — attack/release 时间常数在预期范围;增益在 dB 域移动;没有会引起可闻泵浦的跳变。
- [ ] **Gating** — gain freezes (not jumps) on silence/noise floor; quiet noise
      isn't over-boosted into a hiss pump.
      门控 — 静音/噪声底时增益冻结(而非跳变);弱噪声不被过度抬升成「嘶嘶泵浦」。
- [ ] **Worst-case gain stack** — slow gain × fast comp × make-up, at the loudest
      input, still respects the true-peak ceiling (test it).
      最坏增益叠加 — 慢增益 × 快压缩 × 补偿增益,在最响输入下仍守住真峰值上限(要有测试)。
- [ ] **No clipping / true-peak overshoot** — inter-sample peaks checked, not just
      sample peaks.
      不削波 / 真峰过冲 — 检查 inter-sample 峰值,不只是样本峰值。

## 3. State & streaming / 状态与流式

- [ ] **`reset()` clears all state** — filters, envelopes, hysteresis, ring buffers;
      a reset stream equals a fresh-object stream (test for determinism).
      `reset()` 清空全部状态 — 滤波器、包络、迟滞、环形缓冲;reset 后的流 == 新建对象的流(有确定性测试)。
- [ ] **Streaming == batch** — frame-by-frame output matches processing the whole
      buffer at once (bit-exact or within a stated epsilon).
      流式 == 批处理 — 逐帧输出与整段一次处理结果一致(逐 bit 或在声明的 epsilon 内)。
- [ ] **No startup transient** — no spurious gain ramp on the first frames.
      无启动瞬态 — 起始帧没有伪增益爬升。
- [ ] **Stereo handled** — channel layout preserved; per-channel vs. linked gain is
      intentional, not accidental.
      立体声正确 — 声道布局保持;逐声道 vs. 联动增益是有意为之,而非碰巧。

## 4. Content adaptation / 内容自适应

- [ ] **No hard switching** — content-type changes interpolate/hysteresis, they
      don't hard-jump parameters mid-stream.
      无硬切换 — 内容类型切换走插值/迟滞,不在流中途硬跳参数。
- [ ] **Classifier debounce** — score smoothing + dwell time prevent rapid flapping.
      分类器防抖 — score 平滑 + 驻留时间防止来回抖动。

## 5. Port-ability & hygiene / 可移植性与卫生

- [ ] **C/C++-portable constructs** — no Python/numpy-only idiom in code meant to
      port; fixed-point implications considered.
      可移植 C/C++ — 待移植代码里没有只有 Python/numpy 才有的写法;考虑了定点影响。
- [ ] **No hidden allocations on the hot path** — per-frame processing doesn't
      allocate.
      热路径无隐藏分配 — 逐帧处理不做内存分配。
- [ ] **Magic numbers named** — thresholds/constants are named and traceable to the
      spec, not bare literals the agent invented.
      魔数具名 — 阈值/常数具名且可追溯到 spec,而非 agent 编的裸字面量。
- [ ] **Tests pin the behavior, not the implementation** — they'd survive a rewrite.
      测试钉的是行为而非实现 — 重写实现后测试仍成立。

---

## Red flags specific to AI output / AI 产出特有的危险信号

- A constant that looks authoritative but traces to nothing — ask "where is this
  from?" If the answer isn't the spec or a standard, it's a guess.
  一个看着很权威、却追溯不到任何来源的常数——问「这哪来的?」若答案不是 spec 或标准,那就是臆测。
- A test that asserts what the code *does* rather than what it *should* do
  (written after the code, mirroring it). Rewrite from the acceptance criterion.
  一个断言「代码做了什么」而非「代码应该做什么」的测试(写在代码之后、照着代码镜像)。从验收标准重写。
- Plausible-looking smoothing/gating math with no test exercising the silence,
  step, and worst-case-stack edges. Those three are where DSP breaks.
  看着合理却没有测试覆盖「静音 / 阶跃 / 最坏叠加」三条边界的平滑/门控数学。DSP 就坏在这三处。
