# Case Study: Superpowers Applied to a Real-Time Loudness/AGC Project
# 实战案例:用 Superpowers 工作流做实时音量均衡(AGC)项目

> A worked example of the [AI-coding workflow](AI-CODING-WORKFLOW.md) applied
> end-to-end to a real audio-DSP project: a **streaming real-time loudness /
> Automatic Gain Control (AGC) algorithm** and the **offline evaluation framework**
> in this repo. Each of the seven workflow stages is mapped to what was actually
> produced, with the concrete artifact that proves it. Stages that did *not* apply
> to a single-developer linear build are marked honestly.
>
> 一个把 [AI 辅助工作流](AI-CODING-WORKFLOW.md) 端到端落到真实音频 DSP 项目上的完整
> 示例:一套**流式实时音量均衡 / 自动增益控制(AGC)算法**,以及本仓库这套**离线评测
> 框架**。七个阶段逐一映射到「实际产出 + 可验证证据」。对单人线性开发不适用的阶段,
> 如实标注。

---

## The project in one paragraph / 一段话讲清项目

Different audio sources (speech, speech-with-background-music, music, mixed) land
at wildly different perceived loudness. The goal: a **frame-by-frame streaming**
algorithm that equalizes perceived loudness **content-adaptively** — natural for
speech, dynamics-preserving for music — while **never pumping and never clipping**,
within a tight latency budget and **portable to C++** (no neural model). Two
deliverables came out of it:

不同来源音频(语音、语音+背景音乐、音乐、混合)的主观响度差异巨大。目标:一套
**逐帧流式**算法,**内容自适应**地拉平主观响度——语音保自然、音乐保动态——且
**绝不泵浦、绝不削波**,在严格延迟预算内,并**可移植到 C++**(不用神经网络)。
最终产出两个交付物:

| Deliverable / 交付物 | What / 是什么 | Scale / 规模 |
|---|---|---|
| **Streaming AGC prototype** / 流式 AGC 原型 | 8 DSP modules + analysis tool / 8 个 DSP 模块 + 分析工具 | **65 unit tests, all green** / **65 单测全绿** |
| **Offline eval framework** (this repo) / 离线评测框架(本仓) | 25 command-line tools across 4 families / 4 族共 25 个命令行工具 | **48 unit tests** (46 pass / 2 env-skip) |

Both were built with the same Superpowers loop.
两者都用同一套 Superpowers 闭环搭出。

---

## The seven stages, mapped to reality / 七步流程,逐一对照实践

### 1. Brainstorming → a design spec / 头脑风暴 → 设计文档

**What the stage demands:** no code until intent and constraints are pinned in a
design doc. **What was done:** an interview-style pass nailed the hard constraints
*first* — end-to-end added-latency budget, frame size, mono+stereo, the "must
never pump / never clip" failure modes, content-adaptive **without** a neural
model (C++ port requirement). These were frozen into a constraint table, then
2–3 candidate architectures were weighed (single-layer vs. dual-layer gain;
rule-based vs. learned classifier) and the chosen one justified.

**该阶段要求:**意图与约束写进设计文档前不写代码。**实际做法:**先用访谈式提问钉死
硬约束——端到端附加延迟预算、帧长、单/双声道、「绝不泵浦绝不削波」的失效模式、
内容自适应但**不用**神经网络(C++ 移植要求)。这些冻结成一张约束表,再权衡 2–3 个候选
架构(单层 vs 双层增益;规则 vs 学习型分类器),并论证所选方案。

**Artifact / 产物:** a ~320-line design spec (`specs/…-agc-design.md`) with a
constraint table, candidate-architecture trade-offs, a data-flow diagram, and 11
checkable acceptance criteria. **The design existed before any module did.**
一份 ~320 行设计文档,含约束表、候选架构权衡、数据流图、11 条可检验验收标准。
**设计先于任何模块存在。**

### 2. Writing Plans → a dependency-ordered task list / 写计划 → 依赖驱动任务清单

**What was done:** the spec was sliced into a **~1900-line plan with 70 checkbox
tasks** (Task 0 scaffolding → Task 13 end-to-end acceptance), each task stating
its acceptance test *before* its code, in dependency order so every module only
depends on earlier ones. A short **"deliberately deferred (YAGNI)"** note kept
scope from creeping (e.g. confidence-interpolation on type switches was explicitly
postponed to a later real-material calibration phase).

**实际做法:**把设计文档切成一份 **~1900 行、70 个勾选任务**的计划(Task 0 骨架 →
Task 13 端到端验收),每个任务在代码前先写验收测试,按依赖排序——每个模块只依赖更早
的模块。一段 **「有意推迟(YAGNI)」** 说明防止范围蔓延(例如类型切换的置信度插值被
明确推迟到后续真实素材标定阶段)。

**Build order / 构建顺序:** scaffolding → params table → ring buffer → loudness
meter (BS.1770) → features → classifier → slow AGC → fast compressor → true-peak
limiter → pipeline integration → WAV I/O → CLI tools → acceptance.

### 3. Using Git Worktrees → (not exercised) / 工作区隔离 →(未启用,如实标注)

**Honest note:** this skill isolates *parallel* tasks in separate working
directories. This build was **single-developer and linear** — one ordered branch,
no concurrent agents touching the same files — so worktree isolation wasn't
needed and wasn't used. It applies when multiple tasks run in parallel; it's
listed here for completeness, not claimed as exercised.

**如实说明:**该技能用于把**并行**任务隔离到独立工作目录。本次是**单人线性**开发——
一条有序分支,没有多个 agent 并发改同一文件——所以无需也未使用 worktree 隔离。它适用于
多任务并行场景,此处仅为完整性列出,不谎称用过。

### 4. Subagent-Driven Development → fresh agent per task / 子代理驱动 → 每任务全新代理

**What was done:** the plan's header explicitly dispatches implementation to
`superpowers:subagent-driven-development` — each task handed to a **fresh
sub-agent** that sees only that task's description and test, with no memory of the
long design conversation, so a focused implementation isn't polluted by earlier
context. Output then passes a two-phase check: (1) does it meet the spec, (2) is
the code clean.

**实际做法:**计划文件头显式把实现派发给 `superpowers:subagent-driven-development`——
每个任务交给一个**全新子代理**,只看到该任务的描述与测试,不带长设计对话的记忆,
避免一次聚焦实现被先前上下文污染。产出再过两阶段检查:(1) 是否符合设计规格,
(2) 代码是否整洁。

### 5. Test-Driven Development → red → green, every task / 测试驱动 → 每任务 红→绿

**This is the load-bearing discipline.** Audio DSP has no compiler error for
"sounds wrong", so each module's correctness was pinned by a failing test *first*:
a quiet signal must gain **up** and stay clamped; a silence gap must **freeze** the
gain (not jump); the worst-case gain stack (slow × fast × make-up) at the loudest
input must **still not clip**. The git history shows the discipline directly —
**every `feat:` commit ships its `test_*.py` in the same commit.** TDD even caught
a real bug: a classifier defect (scale-invariance flaw distinguishing
speech-with-BGM) surfaced as a failing test and was fixed under red→green, not by
eyeballing.

**这是承重纪律。**音频 DSP 没有「听起来不对」的编译报错,所以每个模块的正确性先用一个
失败测试钉住:弱信号必须被**抬高**且不超限;静音段必须**冻结**增益(而非跳变);
最响输入下最坏增益叠加(慢 × 快 × 补偿)仍**不削波**。git 历史直接体现这条纪律——
**每个 `feat:` 提交都在同一提交里带上它的 `test_*.py`。** TDD 还真抓到一个 bug:
分类器区分「语音+BGM」的尺度不变缺陷以失败测试暴露,在红→绿循环下修复,而非肉眼瞎调。

**Artifact / 产物:** **65 unit tests, all green** on the prototype; **48** on this
eval framework. **原型 65 单测全绿;本评测框架 48 个。**

### 6. Requesting Code Review → a domain checklist / 请求评审 → 领域清单

**What was done:** AI-generated DSP got the *same or stricter* review as human
code, against an audio-specific checklist (rounding & units, buffer off-by-one,
frame-boundary behavior, smoothing constants, gating, worst-case gain stack,
state-reset determinism, C++ port-ability). That checklist is itself a reusable
sediment of this project — see
[`CODE-REVIEW-CHECKLIST.md`](CODE-REVIEW-CHECKLIST.md).

**实际做法:**AI 生成的 DSP 过**同样甚至更严**的评审,对照一份音频专用清单(舍入与单位、
缓冲 off-by-one、帧边界行为、平滑系数、门控、最坏增益叠加、状态重置确定性、C++ 可移植)。
这份清单本身就是本项目沉淀下来的可复用资产,见
[`CODE-REVIEW-CHECKLIST.md`](CODE-REVIEW-CHECKLIST.md)。

**Systematic debugging, not guess-and-check.** When a fix was needed it was
root-caused first, then pinned. A few representative ones from the tuning phase
(symptom → root cause → fix):

**系统化调试,而非碰运气试错。**每次修复都先定位根因再钉住。调参阶段几个代表性例子
(现象 → 根因 → 修复):

| Symptom / 现象 | Root cause / 根因 | Fix / 修复 |
|---|---|---|
| Pumping ("breathing") on rapidly switching material / 密集切换素材「扑哧」泵浦 | preset switch resized the look-ahead buffer, clearing in-flight delay samples / 切 preset 时按 attack resize look-ahead,清零在途延迟样本 | fix look-ahead at a constant size; don't resize on preset switch / look-ahead 固定,切 preset 不再 resize |
| Long-term gain converges to half the target / 长期增益收敛到目标一半 | the short-term loudness reading fed back its own gain contribution (positive feedback) / short-term 读数含自身增益贡献的反馈偏置 | de-embed current gain from the gap formula; split into two meters (raw→ST, output→LT) / gap 公式去嵌当前增益;拆成双计量器 |
| Quiet files never reach target / 安静文件永远到不了目标 | a hard `max_gain` ceiling forbade boosting / `max_gain` 上限禁止抬升 | per-content-preset max-gain so quiet content can be raised / 按内容档位设最大增益 |
| Music gets crushed (dynamics lost) / 音乐被压扁(动态丢失) | speech-style soft compression applied to music / 语音式软压用到了音乐上 | route music/mixed through a gentler soft-clip, not the speech path / 音乐走更温和的软限幅而非语音路径 |

This is the [systematic-debugging](AI-CODING-WORKFLOW.md) discipline: no fix
without a root cause.
这正是 [systematic-debugging](AI-CODING-WORKFLOW.md) 纪律:没有根因就不修。

### 7. Finishing → integration & verification / 收尾 → 集成与验证

**What was done:** the final commit integrates all six runtime modules into a
streaming pipeline; "done" was decided by the objective metric suite (cross-clip
LUFS σ, true-peak, pumping index, step response, THD+N/PESQ) — **this eval
framework is that verification layer** — not by a single listening session.

**实际做法:**最后一个提交把六个运行时模块集成为流式管线;「做完了」由客观指标套件判定
(跨文件 LUFS σ、真峰值、泵浦指数、阶跃响应、THD+N/PESQ)——**本评测框架就是这层验证**——
而非靠单次试听。

---

## The metric-driven tuning loop / 指标驱动的调参闭环

Once the algorithm worked, *tuning* it became its own tight automated loop — and
the tools that drive it are exactly the ones in this repo (`scripts/agc_eval/`,
`scripts/classifier_eval/`, `scripts/auto_tune/`). Each iteration is **fully
automated and runs in seconds**, so a parameter change is judged by numbers
within one breath, not by a manual listening session:

算法跑通后,**调参**本身变成一个紧凑的自动闭环——而驱动它的工具,正是本仓里的那些
(`scripts/agc_eval/`、`scripts/classifier_eval/`、`scripts/auto_tune/`)。每一轮
**全自动、秒级完成**,所以一次参数改动在一口气之内就由数字判定,而非靠手动试听:

```
   change algorithm / tweak a preset  改算法 / 调一个 preset
                 │
                 ▼  incremental build (seconds)  增量编译(秒级)
   run_eval.sh        → steady-state metrics: cross-clip σ↓, Pump↓, PLR kept, dBTP ≤ −1
   step_response.py   → convergence: T63/T95 ↓, overshoot = 0
   classify_eval.py   → classifier: macro-F1
                 │
                 ▼  metrics_ledger appends a row to ledger.md, diffed vs. the previous round
   metrics_ledger     → 追加一行到 ledger.md,与上一轮对比
                 │
        not good enough ──► back to "change algorithm"   不满意 → 回到改算法
                 │
            good enough ──► subjective blind A/B listen ──► open a PR
                            满意 → 主观盲听 → 提 PR
```

`run_iteration.sh` chains many rounds unattended; one round is ~10 seconds
(incremental build + evaluate a handful of files + step response). The
**`metrics_ledger`** turns tuning into an append-only, diff-against-last-round
record — so "did this change actually help?" is always answered by the ledger,
never by memory.

`run_iteration.sh` 把多轮无人值守串起来;单轮约 10 秒(增量编译 + 评测若干文件 +
阶跃响应)。**`metrics_ledger`** 把调参变成「只追加、与上一轮做 diff」的台账——
所以「这次改动到底有没有用?」永远由台账回答,而不是凭记忆。

This is the **"evidence, not vibes"** verification stage made into a turn-key
automation — the part of an AI-coding workflow that lets an agent iterate for
hours without a human in the loop, while every step stays measurable.

这就是把**「用证据不靠感觉」**的验证阶段做成了一键自动化——AI-coding 工作流里让 agent
能连续迭代数小时、无需人盯,同时每一步都可度量的那一环。

---

## How parameters were derived: trained, tuned, or ruled / 参数从哪来:训练、调参、还是规则

A guiding rule of this project: **no magic numbers.** Every parameter traces to
one of three derivation methods — and *choosing the right method per sub-problem*
is itself the engineering judgment. The same system uses all three, deliberately.

本项目的一条铁律:**不要魔数。**每个参数都可追溯到三种来源方法之一——而**针对每个
子问题选对方法**本身就是工程判断。同一套系统刻意地三种都用上了。

### ① Classifier boundary → learned from data (real ML) / 分类边界 → 从数据学(真 ML)

The content classifier used where accuracy matters is a **trained logistic
regression**, not hand-set thresholds:

在重精度场景使用的内容分类器,是一个**训练出来的逻辑回归**,而非手设阈值:

- **24-dim features** (per-frame signal features → mean+std over a 600 ms sliding
  window), reconstructed to **match the C++ deployment exactly**.
  **24 维特征**(逐帧信号特征 → 600ms 滑窗 mean+std),重建方式**与 C++ 部署完全对齐**。
- **`StandardScaler` + `LogisticRegression`** in an sklearn `Pipeline`,
  `class_weight="balanced"`, fixed seed for reproducibility.
  sklearn `Pipeline` 里 **`StandardScaler` + `LogisticRegression`**,类别平衡,固定随机种子可复现。
- **`GroupKFold` cross-validation grouped by source file** — so windows from the
  same clip never straddle the train/validation split. This is the ML-hygiene
  detail that separates a real evaluation from a leaky one.
  **按源文件分组的 `GroupKFold` 交叉验证**——同一段素材的窗口绝不跨 train/val 划分。
  这正是「真评测」与「数据泄露的假高分」的分水岭。
- The trained **`coef_` + `intercept_` are exported to JSON** for the deployed
  linear classifier — small, fast, portable, no neural runtime.
  训练得到的 **`coef_` + `intercept_` 导出为 JSON** 供部署用线性分类器——小、快、可移植、无神经网络运行时。

Tools in this repo: `scripts/classifier_eval/train_lr.py` (training),
`classify_eval.py` (confusion matrix / F1), `diff_lr_versions.py` (compare model
versions), threshold sweeps. **Data decides the boundary, not a guess.**
本仓工具:`train_lr.py`(训练)、`classify_eval.py`(混淆矩阵/F1)、
`diff_lr_versions.py`(版本对比)、阈值扫描。**让数据决定边界,而非拍脑袋。**

### ② Compressor presets → searched against metrics / 压缩器 preset → 对指标搜索

The compressor's per-content presets have **no labels to learn from** — "good"
is a perceptual target, not a class. So they're **iterated against objective
metrics** through the [tuning loop](#the-metric-driven-tuning-loop--指标驱动的调参闭环)
above: change a preset → re-measure cross-clip LUFS σ / pump / PLR / dBTP →
compare to the previous round in the ledger → keep or revert. Parameters are
**searched**, every step recorded.

压缩器的分内容 preset **没有标签可学**——「好」是一个感知目标,不是一个类别。所以它们
通过上面的[调参闭环](#the-metric-driven-tuning-loop--指标驱动的调参闭环)**对客观指标
迭代**:改 preset → 重测跨文件 LUFS σ / pump / PLR / dBTP → 在台账里与上一轮对比 →
保留或回退。参数是**搜索**出来的,每一步留痕。

### ③ Streaming-prototype classifier → rules + hysteresis (honest contrast) / 流式原型分类器 → 规则+迟滞(诚实对照)

By contrast, the streaming prototype deliberately uses a **rule-based classifier**
(score smoothing + hysteresis + dB margins, *no model*) — a design *choice*: zero
model burden, trivially portable, fully debuggable, appropriate when a learned
model isn't justified. A self-contained, tested reference of it lives in this repo
at [`scripts/rule_based_classifier/`](../scripts/rule_based_classifier/)
(15 unit tests, runs without the kernel). Don't conflate it with ①: the two
coexist on purpose, for different constraints.

作为对照,流式原型刻意采用**规则式分类器**(score 平滑 + 迟滞 + dB margin,*无模型*)——
这是个设计*选择*:零模型负担、极易移植、可调试,在不值得上学习模型时是恰当解。它的一个
自包含、带测试的参考实现就在本仓
[`scripts/rule_based_classifier/`](../scripts/rule_based_classifier/)
(15 单测,不依赖内核即可运行)。别把它和 ① 混为一谈:两者为不同约束**有意并存**。

> **Why this matters for AI-coding:** picking ML vs. metric-search vs. rules per
> sub-problem — instead of forcing one hammer everywhere — is exactly the
> "complex solution exploration" an AI coding agent should be *driven* to do, not
> left to default. The agent proposes; the method is chosen on evidence.
>
> **这对 AI-coding 的意义:**针对每个子问题在 ML / 指标搜索 / 规则之间选型——而不是一把
> 锤子敲所有钉子——正是 AI coding agent 应当被**引导**去做的「复杂方案探索」,而非放任默认。
> agent 提方案,方法靠证据来定。

---

## What the git history proves / git 历史能证明什么

A linear, single-track history that reads as the workflow itself:

一条线性单轨历史,读起来就是工作流本身:

```
docs: design spec  ──►  docs: implementation plan  ──►  chore: scaffolding
   →  feat+test: params      →  test: shared fixtures
   →  feat+test: ring buffer →  feat+test: loudness (BS.1770)
   →  feat+test: features    →  feat+test: 4-class classifier
   →  fix: classifier scale-invariance defect  (caught by a test)
   →  feat+test: fast compressor  →  feat+test: true-peak limiter
   →  feat+test: slow AGC     →  feat+test: loudness-range (LRA)
   →  feat: full pipeline integration
```

| Evidence / 证据 | Value / 数值 |
|---|---|
| Design-doc → integrated pipeline / 设计文档 → 集成管线 | **a single working day** / **单个工作日** |
| Workflow stages exercised / 实际走过的阶段 | **6 of 7** (worktree N/A) / 7 步走了 6 步(worktree 不适用) |
| Plan task granularity / 计划任务粒度 | **70 checkbox tasks** / 70 个勾选任务 |
| Runtime modules delivered / 交付运行时模块 | **8** + analysis tool / 8 个 + 分析工具 |
| Tests (prototype / eval framework) / 测试 | **65 / 48**, green / 全绿 |
| `feat` commits pairing impl + test / 实现与测试成对的提交 | **every one** / 每一个 |
| Bug caught by TDD, fixed red→green / TDD 抓到并红→绿修复的缺陷 | **1** (classifier) / 1 个(分类器) |

---

## Takeaways / 可复用的结论

1. **The spec is the cheapest insurance.** ~320 lines of design up front removed
   whole branches of plausible-but-wrong DSP before any code existed.
   **设计文档是最便宜的保险。**前置 ~320 行设计,在写任何代码前就砍掉了一整片
   「看着对其实错」的 DSP 分支。
2. **Pair every feature commit with its test.** It turns "trust the AI" into
   "verify the AI" and is visible forever in the history.
   **每个功能提交都配上它的测试。**把「信任 AI」变成「验证 AI」,且永久留在历史里。
3. **Let metrics, not vibes, declare done.** The eval framework exists precisely so
   "it sounds fine" can't be the final word.
   **让指标而非感觉宣布完成。**评测框架的存在,正是为了不让「听着还行」成为定论。
4. **Be honest about what you didn't do.** Worktree wasn't needed here; saying so
   is more credible than padding the story.
   **没做的就说没做。**这里用不上 worktree;如实说,比注水更可信。
