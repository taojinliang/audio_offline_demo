"""Rule-based content classifier: features -> SPEECH / SPEECH_BGM / MIXED / MUSIC.
Three debounce mechanisms: exponential score smoothing + minimum hold time
(hysteresis) + step-through intermediate classes. Silent frames don't vote;
the last stable decision is kept.

内容分类器:特征 → SPEECH/SPEECH_BGM/MIXED/MUSIC。
三道防抖:score 指数平滑 + 最小保持时间(迟滞) + 经中间档过渡。静音帧不参与。

Two-axis decision / 两轴判决:
- axis1 (spectral shape): score_speech / score_music weighted by spectral-shape
  features (low-frequency ratio, centroid). Scale-invariant; decides whether the
  content leans speech-like or music-like. A clear music margin (in dB) gates MUSIC.
- axis2 (energy dominance): on voice_band_db (absolute level of the voice core
  band), run dual envelopes — a fast foreground peak (fg_peak) and a slow
  background floor (bg_floor). Their gap, dominance_db, measures how much the
  foreground dominates the background. Very weak background -> SPEECH, weak BGM
  -> SPEECH_BGM, comparable -> MIXED. Because this is an absolute dominance ratio,
  it separates SPEECH_BGM vs. MIXED even when the spectral shape is identical and
  only the background level differs.
"""
import numpy as np

from features import extract_features, FeatureState

_FRAME_MS = 20.0


def _score(feat):
    """Return (speech_score, music_score), both ~0..1 (unnormalized, for comparison)."""
    # Speech-likeness: high low-freq ratio + low centroid / 语音性
    centroid_norm = min(feat["centroid_hz"] / 8000.0, 1.0)
    speech = 0.6 * feat["low_ratio"] + 0.4 * (1.0 - centroid_norm)
    # Music-likeness: high centroid + low low-freq ratio / 音乐性
    music = 0.6 * centroid_norm + 0.4 * (1.0 - feat["low_ratio"])
    return float(speech), float(music)


class ContentClassifier:
    def __init__(self, sample_rate, cfg, transition_order):
        self.sr = sample_rate
        self.cfg = cfg
        self.order = list(transition_order)
        self._fs = FeatureState()
        # Exponential smoothing coefficient / 指数平滑系数
        self._alpha = _FRAME_MS / max(cfg["smooth_window_ms"], _FRAME_MS)
        self._sp = 0.0
        self._mu = 0.0
        self._init = False
        # Hysteresis: frames a candidate type must persist / 迟滞
        self._hold_frames = int(round(cfg["hysteresis_ms"] / _FRAME_MS))
        self._candidate = None
        self._candidate_count = 0
        self.current_type = "MIXED"
        # Foreground/background energy-dominance (axis2) envelope state & coeffs
        self._fg_peak_db = -120.0   # fast foreground peak (on voice_band_db)
        self._bg_floor_db = -120.0  # slow background floor
        self._init_env = False
        self._dominance_db = 0.0
        coeff = lambda t_ms: 1.0 - np.exp(-_FRAME_MS / t_ms)
        self._a_fg_atk = coeff(cfg["fg_peak_attack_ms"])
        self._a_fg_rel = coeff(cfg["fg_peak_release_ms"])
        self._a_bg_atk = coeff(cfg["bg_floor_attack_ms"])
        self._a_bg_rel = coeff(cfg["bg_floor_release_ms"])
        self._dom_high_db = cfg["dominance_high_db"]
        self._dom_mid_db = cfg["dominance_mid_db"]
        self._music_margin_db = cfg["music_dominant_margin_db"]

    def _update_dominance(self, v):
        if not self._init_env:
            self._fg_peak_db = v
            self._bg_floor_db = v
            self._init_env = True
            return 0.0
        # Fast peak: rises fast (attack), falls slow (release) / 快峰
        if v > self._fg_peak_db:
            a = self._a_fg_atk
        else:
            a = self._a_fg_rel
        self._fg_peak_db += a * (v - self._fg_peak_db)
        # Slow floor: tracks down fast (attack), recovers up slow (release) / 慢谷
        if v < self._bg_floor_db:
            a = self._a_bg_atk
        else:
            a = self._a_bg_rel
        self._bg_floor_db += a * (v - self._bg_floor_db)
        return self._fg_peak_db - self._bg_floor_db   # dominance_db

    def _raw_type(self):
        """Two-axis target type (before hysteresis/transition). / 两轴判决目标类型。"""
        sp, mu = self._sp, self._mu
        # axis1: clear music margin -> gate MUSIC (dB margin on scores)
        margin_db = 10.0 * np.log10((mu + 1e-6) / (sp + 1e-6))
        if margin_db >= self._music_margin_db:
            return "MUSIC"
        # axis2: foreground/background energy dominance
        dom = self._dominance_db
        if dom >= self._dom_high_db:
            return "SPEECH"
        elif dom >= self._dom_mid_db:
            return "SPEECH_BGM"
        else:
            return "MIXED"

    def _step_toward(self, target):
        """Step one slot toward target along transition_order (no cross-skip). / 逐格过渡。"""
        if target == self.current_type:
            return self.current_type
        ci = self.order.index(self.current_type)
        ti = self.order.index(target)
        step = 1 if ti > ci else -1
        return self.order[ci + step]

    def process(self, frame):
        feat = extract_features(frame, self.sr, self._fs)
        # Silence: don't update, keep the decision / 静音:不更新,沿用判决
        if feat["energy_db"] < self.cfg["silence_floor_db"]:
            return {"type": self.current_type, "confidence": self._confidence()}

        sp, mu = _score(feat)
        if not self._init:
            self._sp, self._mu = sp, mu
            self._init = True
        else:
            a = self._alpha
            self._sp += a * (sp - self._sp)
            self._mu += a * (mu - self._mu)

        # axis2: update fg/bg envelopes on active frames (frozen on silence above)
        self._dominance_db = self._update_dominance(feat["voice_band_db"])

        target = self._raw_type()
        # Hysteresis: candidate must persist hold_frames before advancing one slot
        if target == self._candidate:
            self._candidate_count += 1
        else:
            self._candidate = target
            self._candidate_count = 1

        if self._candidate_count >= self._hold_frames and target != self.current_type:
            self.current_type = self._step_toward(target)
            self._candidate_count = 0  # re-count after advancing one slot

        return {"type": self.current_type, "confidence": self._confidence()}

    def _confidence(self):
        tot = self._sp + self._mu + 1e-6
        return float(abs(self._sp - self._mu) / tot)

    def reset(self):
        self._fs = FeatureState()
        self._sp = self._mu = 0.0
        self._init = False
        self._candidate = None
        self._candidate_count = 0
        self.current_type = "MIXED"
        self._fg_peak_db = -120.0
        self._bg_floor_db = -120.0
        self._init_env = False
        self._dominance_db = 0.0
