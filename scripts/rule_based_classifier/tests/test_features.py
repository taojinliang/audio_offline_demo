import os
import sys

import numpy as np

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
from features import extract_features, FeatureState

SR = 48000
FS = 960


def test_low_centroid_for_low_tone():
    st = FeatureState()
    t = np.arange(FS) / SR
    low = (0.5 * np.sin(2 * np.pi * 200 * t)).astype(np.float32)
    high = (0.5 * np.sin(2 * np.pi * 9000 * t)).astype(np.float32)
    f_low = extract_features(low, SR, FeatureState())
    f_high = extract_features(high, SR, st)
    assert f_low["centroid_hz"] < f_high["centroid_hz"]


def test_low_ratio_higher_for_low_tone():
    f_low = extract_features(
        (0.5 * np.sin(2 * np.pi * 300 * (np.arange(FS) / SR))).astype(np.float32),
        SR, FeatureState())
    f_high = extract_features(
        (0.5 * np.sin(2 * np.pi * 9000 * (np.arange(FS) / SR))).astype(np.float32),
        SR, FeatureState())
    assert f_low["low_ratio"] > f_high["low_ratio"]


def test_silence_is_low_energy():
    f = extract_features(np.zeros(FS, dtype=np.float32), SR, FeatureState())
    assert f["energy_db"] < -90.0


def test_flux_zero_on_first_frame():
    f = extract_features(
        (0.5 * np.sin(2 * np.pi * 1000 * (np.arange(FS) / SR))).astype(np.float32),
        SR, FeatureState())
    assert f["flux"] == 0.0


def test_steady_tone_low_voice_mod():
    # A steady tone has little syllabic modulation. / 稳态音调起伏代理接近 0。
    f = extract_features(
        (0.5 * np.sin(2 * np.pi * 1000 * (np.arange(FS) / SR))).astype(np.float32),
        SR, FeatureState())
    assert f["voice_mod"] < 0.2
