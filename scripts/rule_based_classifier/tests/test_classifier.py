import os
import sys

import numpy as np
from scipy.signal import butter, sosfilt

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from classifier import ContentClassifier
import params

SR = 48000
FS = 960


def _run(classifier, signal):
    """Feed frame by frame, return the last decision. / 逐帧喂入,返回最后判决。"""
    n = len(signal) // FS
    decision = None
    for i in range(n):
        decision = classifier.process(signal[i*FS:(i+1)*FS])
    return decision


def test_pure_tone_music_like():
    # Sustained high-frequency tone -> leans MUSIC (non-speech-like).
    c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    t = np.arange(SR*2)/SR
    sig = (0.5*np.sin(2*np.pi*6000*t)).astype(np.float32)
    d = _run(c, sig)
    assert d["type"] in ("MUSIC", "MIXED")


def test_silence_keeps_previous_decision():
    c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    t = np.arange(SR)/SR
    sig = (0.5*np.sin(2*np.pi*3000*t)).astype(np.float32)
    _run(c, sig)
    before = c.current_type
    silence = np.zeros(SR, dtype=np.float32)
    _run(c, silence)
    assert c.current_type == before  # silence doesn't change the decision


def test_no_cross_skip_transition():
    # Must not jump SPEECH -> MUSIC directly (has to pass through intermediates).
    c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    c.current_type = "SPEECH"
    t = np.arange(SR*3)/SR
    sig = (0.5*np.sin(2*np.pi*6000*t)).astype(np.float32)
    types = []
    n = len(sig)//FS
    for i in range(n):
        d = c.process(sig[i*FS:(i+1)*FS])
        types.append(d["type"])
    if "MUSIC" in types:
        idx = types.index("MUSIC")
        assert any(t in ("SPEECH_BGM", "MIXED") for t in types[:idx])


def test_confidence_in_range():
    c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    t = np.arange(SR)/SR
    sig = (0.5*np.sin(2*np.pi*1000*t)).astype(np.float32)
    d = _run(c, sig)
    assert 0.0 <= d["confidence"] <= 1.0


def _speech_like(dur_s, sr=SR, level=0.3, mod_hz=4.0, seed=1):
    rng = np.random.default_rng(seed)
    n = int(dur_s*sr)
    # voice-band (300-3400Hz) noise: speech-like spectral shape (low centroid)
    noise = rng.standard_normal(n)
    sos = butter(4, [300.0, 3400.0], btype="band", fs=sr, output="sos")
    noise = sosfilt(sos, noise)
    t = np.arange(n)/sr
    # 4Hz syllabic envelope with a non-zero floor (so scaling doesn't silence it)
    env = 0.15 + 0.85*np.abs(np.sin(2*np.pi*mod_hz*t))
    sig = noise * env
    sig = sig / (np.max(np.abs(sig))+1e-9) * level
    return sig.astype(np.float32)


def _bgm(dur_s, sr=SR, level=0.06):
    t = np.arange(int(dur_s*sr))/sr
    # steady tone (continuous, no valleys) in voice band, props up the floor
    return (level*np.sin(2*np.pi*1500*t)).astype(np.float32)


def test_speech_weak_bgm_is_speech_bgm():
    c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    sig = _speech_like(4.0, level=0.3) + _bgm(4.0, level=0.015)  # weak BGM
    d = _run(c, sig)
    assert d["type"] == "SPEECH_BGM"


def test_speech_strong_music_is_mixed():
    c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    weak_bgm = _bgm(4.0, level=0.015)
    strong_bgm = weak_bgm * (10**(12/20))   # +12dB, SAME spectrum, only gain differs
    sig = _speech_like(4.0, level=0.3) + strong_bgm
    d = _run(c, sig)
    assert d["type"] in ("MIXED", "MUSIC")


def test_dominance_estimator_separates_weak_strong():
    # Assert the estimator directly, bypassing the final type label.
    cw = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    _run(cw, _speech_like(4.0, level=0.3) + _bgm(4.0, level=0.015))
    cs = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    _run(cs, _speech_like(4.0, level=0.3) + _bgm(4.0, level=0.015)*(10**(12/20)))
    assert cw._dominance_db > params.CLASSIFIER["dominance_mid_db"]
    assert cw._dominance_db > cs._dominance_db   # weaker BGM -> larger dominance


def test_gain_invariance_speech_bgm():
    base = _speech_like(4.0, level=0.3) + _bgm(4.0, level=0.015)
    for scale in (1.0, 0.3, 0.05):
        c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
        d = _run(c, (base*scale).astype(np.float32))
        assert d["type"] == "SPEECH_BGM", f"scale={scale} gave {d['type']}"


def test_scaled_frames_not_silence_gated():
    # Confirm x0.05 frames aren't silence-gated (else invariance would test the
    # gate, not the dominance estimator).
    from features import extract_features, FeatureState
    base = _speech_like(4.0, level=0.3) + _bgm(4.0, level=0.015)
    scaled = (base*0.05).astype(np.float32)
    st = FeatureState()
    fs = 960
    n_active = 0
    for i in range(len(scaled)//fs):
        f = extract_features(scaled[i*fs:(i+1)*fs], SR, st)
        if f["energy_db"] >= params.CLASSIFIER["silence_floor_db"]:
            n_active += 1
    assert n_active > 0.5*(len(scaled)//fs)


def test_pure_music_still_reaches_music():
    c = ContentClassifier(SR, params.CLASSIFIER, params.TRANSITION_ORDER)
    t = np.arange(SR*4)/SR
    sig = (0.3*np.sin(2*np.pi*6000*t)).astype(np.float32)  # high-freq tone, music-ish
    d = _run(c, sig)
    assert d["type"] in ("MUSIC", "MIXED")
