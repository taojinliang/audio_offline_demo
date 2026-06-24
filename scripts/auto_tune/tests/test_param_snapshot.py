import os, sys, tempfile
sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import param_snapshot as ps

# 合成一个最小的 preset 配置头文件 fixture，避免依赖外部算法内核源码。
# 5 行（kUnknown..kSpeechWithBgm）× 17 字段；数值为示例占位值。
SYNTHETIC_DEFINES = """
// ... other defines ...
static const PresetParam v2_presets[5] = {
  { -16, -24, -32, -60, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -90.0f, -90.0f },  // kUnknown
  { -16, -24, -32, -56, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -90.0f, -90.0f },  // kSpeech
  { -16, -24, -32, -70, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -90.0f, -90.0f },  // kMusic
  { -16, -24, -32, -60, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -90.0f, -90.0f },  // kMixed
  { -16, -24, -32, -60, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, 0, -90.0f, -90.0f },  // kSpeechWithBgm
};
"""


def _write_fixture():
    fd, path = tempfile.mkstemp(suffix=".h")
    with os.fdopen(fd, "w") as f:
        f.write(SYNTHETIC_DEFINES)
    return path


def test_extract_presets_returns_5_rows():
    path = _write_fixture()
    try:
        presets = ps.extract_presets(path)
        assert len(presets) == 5            # kUnknown..kSpeechWithBgm
        # 每行 17 个数值字段
        assert all(len(row) == 17 for row in presets)
        # 解析出的首列应为浮点数
        assert isinstance(presets[1][0], float)
    finally:
        os.remove(path)
