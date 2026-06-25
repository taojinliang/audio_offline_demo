# AI-Coding Workflow / AI 辅助研发工作流

> How this repository was built — a repeatable, spec-driven workflow for using an
> AI coding agent to take an audio-DSP feature from a blank page to a tested,
> reviewable deliverable. The same loop applies to any non-trivial module, not
> just loudness/AGC.
>
> 本仓库就是用这套工作流搭出来的——一套**可复用、spec 驱动**的 AI 辅助研发流程,
> 把一个音频 DSP 功能从零做到「有测试、可评审」的交付物。该闭环适用于任意复杂模块,
> 不限于响度 / AGC。

---

## Why a workflow, not just a chat / 为什么要工作流,而不是「对话式让 AI 写」

Letting an agent free-form generate a whole module produces code that looks
plausible and fails subtly — wrong rounding in a loudness gate, an off-by-one in
a ring buffer, a smoothing constant that pumps. Audio DSP has **no compiler error
for "sounds wrong"**, so correctness has to be pinned down *before* code exists.

放任 agent 一把梭生成整个模块,产出的代码「看着对、细节错」——响度门限的舍入、
环形缓冲的 off-by-one、一个会导致泵浦的平滑系数。音频 DSP **没有「听起来不对」的
编译报错**,所以正确性必须在写代码之前就用可执行的方式钉死。

This workflow front-loads three things the agent is bad at on its own:
**intent, acceptance criteria, and a test oracle.**

这套流程把 agent 自己最不擅长的三件事前置:**意图、验收标准、测试判据。**

---

## The loop / 主循环

```
  Brainstorm  →  Spec  →  Plan  →  TDD (red → green, per task)  →  Review  →  Verify
  头脑风暴       设计      计划      测试驱动(逐任务 红→绿)          评审       验证
     │            │         │              │                         │          │
  align on     freeze    slice into    write failing test        checklist   run the
  intent &     decisions  tasks with    first, then minimal       on AI       metrics,
  trade-offs   & accept.  a build order code to pass it           output      not vibes
```

Each stage hands the next a written artifact. The agent never works from memory
of the conversation alone — it works from the artifact, which survives context
resets and can be reviewed by a human.

每一阶段都给下一阶段交付一份**书面产物**。agent 从不只凭对话记忆工作——它从产物
工作,产物能跨上下文重置存活,也能被人评审。

---

### 1. Brainstorm — pin down intent / 头脑风暴 — 钉死意图

Goal: surface the *real* requirement and the constraints that decide the design,
before any solution is proposed.

目标:在提出任何方案前,挖出**真实**需求,以及决定设计走向的约束。

For this repo the constraints that shaped everything: end-to-end added latency
budget, frame size, mono+stereo, "never pump, never clip", content-adaptive but
no neural model (must port to C++). Writing these down first eliminated whole
branches of design.

本仓库里决定一切的约束:端到端附加延迟预算、帧长、单/双声道、「绝不泵浦绝不削波」、
内容自适应但不用神经网络(要移植 C++)。先把这些写下来,直接砍掉了一整片设计分支。

**Prompt template / 提示词模板:**

```
I want to build <feature> for <context>. Before proposing any solution, interview
me: ask one question at a time about the hard constraints (latency, formats,
channels, platform/port target, "must never" failure modes, how success is
judged). Stop and summarize the constraints as a table once you have enough to
choose between fundamentally different designs. Do not write code yet.
```

---

### 2. Spec — freeze the decisions / 设计文档 — 冻结决策

The spec records: background & goal, the constraint table (confirmed with the
human), the **candidate approaches considered and the one chosen with reasons**,
the data-flow diagram, and the acceptance criteria. The "approaches considered"
part matters most — it's the evidence the design was *chosen*, not stumbled into.

设计文档记录:背景与目标、约束表(与人确认过)、**候选方案与「选它的理由」**、
数据流图、验收标准。其中「候选方案对比」最关键——它是「设计是被选出来的、而非撞
上去的」的证据。

**Prompt template / 提示词模板:**

```
Write a design doc for <feature> from the constraints we agreed. Include: 1) a
constraint table, 2) 2-3 candidate architectures with a one-line trade-off each
and which you recommend + why, 3) a data-flow diagram, 4) acceptance criteria as
checkable statements. Flag anything still ambiguous instead of guessing.
```

---

### 3. Plan — slice into ordered tasks / 计划 — 切成有序任务

The plan turns the spec into a **dependency-ordered checklist** of small tasks,
each with its own acceptance test named up front. A good plan also records what
is **deliberately deferred** (YAGNI) so scope doesn't creep mid-build.

计划把设计文档变成一份**依赖驱动、可勾选**的小任务清单,每个任务的验收测试在动手
前就点名。好的计划还会写下**有意推迟的部分**(YAGNI),避免做着做着范围蔓延。

Build order used here (dependency-driven): scaffolding → params table → ring
buffer → loudness meter → features → classifier → slow gain → fast compressor →
true-peak limiter → pipeline integration → I/O & CLI tools. Each box depends only
on boxes to its left.

本仓采用的构建顺序(依赖驱动):骨架 → 参数表 → 环形缓冲 → 响度计 → 特征 → 分类器
→ 慢增益 → 快压缩 → 真峰限制 → 管线集成 → I/O 与 CLI 工具。每个模块只依赖它左边的模块。

**Prompt template / 提示词模板:**

```
Turn this spec into an implementation plan: a dependency-ordered list of tasks
using - [ ] checkboxes. For each task state the acceptance test BEFORE the code.
Put foundational/leaf modules first. Add a short "Deliberately deferred (YAGNI)"
section so we don't gold-plate. One task = one reviewable commit.
```

---

### 4. TDD — red → green, one task at a time / 测试驱动 — 逐任务 红→绿

This is the discipline that makes AI-generated DSP trustworthy. For each task:

这是让「AI 生成的 DSP」可信的纪律。对每个任务:

1. **Red** — write the failing test first, from the acceptance criterion. The
   test encodes the oracle: a quiet signal must gain *up* and stay clamped; a
   silence gap must freeze the gain, not jump; the worst-case gain stack must
   still not clip.
   **红** — 先写会失败的测试,直接来自验收标准。测试就是判据:弱信号必须被**抬高**
   且不超限;静音段必须**冻结**增益而非跳变;最坏增益叠加后仍不削波。
2. **Green** — let the agent write the *minimum* code to pass. No extra features.
   **绿** — 让 agent 写**最小**实现把测试跑绿,不夹带额外功能。
3. **Refactor** — clean up with the test as a safety net.
   **重构** — 在测试保护下清理。

Dispatch each task to a fresh sub-agent with only the test and the relevant
files, so a long conversation never pollutes a focused implementation.

把每个任务派发给一个**全新的子 agent**,只带上该任务的测试和相关文件,避免长对话
污染一次聚焦的实现。

**Prompt template / 提示词模板:**

```
Task: <one task from the plan>. Acceptance test: <paste/point to the test>.
First write the test and confirm it FAILS for the right reason. Then write the
minimum code to make exactly this test pass without breaking the others. Run the
full suite. Do not add functionality the test doesn't require.
```

The eval toolkit in this repo (`scripts/`) was built exactly this way: **48 unit
tests across 6 modules** (46 passing, 2 environment-skipped) cover the CSV
parsing, metric aggregation, guard penalties, report rendering and ledger I/O —
the parts where a silent regression would quietly corrupt a tuning decision.

本仓的评测工具链(`scripts/`)正是这样搭的:**6 个模块共 48 个单测**(46 通过、
2 个因环境跳过),覆盖 CSV 解析、指标聚合、守门扣分、报告渲染、ledger 读写——这些
地方一旦悄悄回归,就会无声地带偏一次调参决策。

---

### 5. Review — a checklist on the AI's output / 评审 — 对 AI 产出过一遍清单

AI output gets the *same or stricter* review as human code, against a domain
checklist (rounding, edge frames, state reset, fixed-point/clipping, smoothing
constants, port-ability to C++). See [`CODE-REVIEW-CHECKLIST.md`](CODE-REVIEW-CHECKLIST.md).

AI 产出要过**同样甚至更严**的评审,对照一份领域清单(舍入、边界帧、状态重置、
定点/削波、平滑系数、可移植 C++)。见 [`CODE-REVIEW-CHECKLIST.md`](CODE-REVIEW-CHECKLIST.md)。

---

### 6. Verify — evidence, not vibes / 验证 — 用证据,不靠感觉

"Done" means the metrics say so. Run the objective suite (cross-clip LUFS σ,
true-peak, pumping index, step response, THD+N/PESQ) and read the numbers before
claiming a change works. This repo *is* that verification layer.

「做完了」意味着指标这么说。在声称一个改动有效前,跑客观指标套件(跨文件 LUFS σ、
真峰值、泵浦指数、阶跃响应、THD+N/PESQ)并读数。本仓库本身**就是**这层验证。

---

## Reusing this on your own module / 在你自己的模块上复用

1. Copy the six prompt templates above into your agent session, one stage at a time.
2. Never skip the spec — a 30-minute design doc saves a day of plausible-but-wrong code.
3. Keep tasks to one reviewable commit each; dispatch them to fresh sub-agents.
4. Let the metrics, not the listening session alone, decide "done".

See [`CASE-STUDY-AGC.md`](CASE-STUDY-AGC.md) for this loop applied end-to-end to a
real AGC project, mapped stage-by-stage to git evidence.
端到端实战见 [`CASE-STUDY-AGC.md`](CASE-STUDY-AGC.md):本闭环逐阶段对照 git 证据落到真实 AGC 项目。

1. 把上面六段提示词模板逐阶段拷进你的 agent 会话。
2. 永远别跳过设计文档——30 分钟的 design doc 省下一天「看着对其实错」的代码。
3. 每个任务保持「一次可评审的提交」;派发给全新子 agent。
4. 让指标(而非单次试听)来判定「做完了」。
