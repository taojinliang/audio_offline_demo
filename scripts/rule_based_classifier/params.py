"""Classifier configuration for the rule-based reference classifier.

All values are hand-designed (not learned) — that is the whole point of the
rule-based approach: zero model burden, trivially portable, fully debuggable.
所有数值都是人工设计(非训练得到)——这正是规则式方法的意义:零模型负担、易移植、可调试。
"""

CONTENT_TYPES = ("SPEECH", "SPEECH_BGM", "MIXED", "MUSIC")

# Ordered axis used for step-through transitions (no cross-skip between classes).
# 用于逐格过渡的有序轴(类间禁止跨档硬跳)。
TRANSITION_ORDER = ("SPEECH", "SPEECH_BGM", "MIXED", "MUSIC")

CLASSIFIER = {
    "smooth_window_ms": 700.0,       # exponential score-smoothing window / score 指数平滑窗
    "hysteresis_ms": 200.0,          # minimum hold time before a type switch / 类型切换最小保持时间
    "silence_floor_db": -60.0,       # below this energy -> silence, no vote / 低于此能量视为静音
    "dominance_high_db": 15.0,       # fg_peak - bg_floor >= this -> very weak bg -> SPEECH
    "dominance_mid_db": 6.0,         # in [mid, high) -> weak BGM -> SPEECH_BGM; < mid -> MIXED
    "music_dominant_margin_db": 4.0, # (music_score - speech_score) dB margin -> MUSIC (axis1 gate)
    "fg_peak_attack_ms": 10.0,       # foreground fast-peak envelope attack / 前景快峰 attack
    "fg_peak_release_ms": 200.0,     # foreground fast-peak envelope release / 前景快峰 release
    "bg_floor_attack_ms": 100.0,     # background slow-floor tracks down (attack) / 背景慢谷向下
    "bg_floor_release_ms": 2000.0,   # background slow-floor recovers up (release) / 背景慢谷向上
}
