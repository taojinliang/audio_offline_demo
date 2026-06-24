// TwoLevelCompressorV2 单元测试（无 gtest 依赖）。
// CHECK 失败累加 g_failures，main 返回非零。合成信号 + public stats() 断言。
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <vector>

#include "kwai/core/player/operator/audio_processing/audio_processing_defines.h"
#include "kwai/core/player/operator/audio_processing/modules/gain_controller/compressor/two_level_compressor_v2.h"

static int g_failures = 0;
#define CHECK(cond, msg)                                                       \
  do {                                                                         \
    if (!(cond)) {                                                             \
      std::fprintf(stderr, "FAIL: %s (%s:%d)\n", msg, __FILE__, __LINE__);     \
      ++g_failures;                                                            \
    }                                                                          \
  } while (0)

namespace {
constexpr int kFs = 48000;
constexpr size_t kFrame = 1024;

// 追加一段恒定 dBFS 的 1kHz 正弦（1kHz K 加权≈0dB，dBFS≈LKFS，便于推断）。
void AppendTone(std::vector<int16_t>& buf, float dbfs, float seconds) {
  static double phase = 0.0;
  const float amp = std::pow(10.0f, dbfs / 20.0f) * 32767.0f;
  const size_t n = static_cast<size_t>(seconds * kFs);
  const double dp = 2.0 * M_PI * 1000.0 / kFs;
  for (size_t i = 0; i < n; ++i) {
    buf.push_back(static_cast<int16_t>(amp * std::sin(phase)));
    phase += dp;
  }
}

// 用 kUnknown preset 跑指定通道数，返回稳态尾部 2s 的【每声道】输出 RMS（dBFS）。
// 压缩器把绝对 LUFS 驱向 target；mono 与 stereo 的目标 LUFS 相同，
// 但 stereo 每声道相对电平须低 10log10(2)+0.691−0.691 = 3.01dB 才能让两声道求和命中同一绝对目标。
// 故测「每声道输出 RMS」之差即可证明通道感知生效（与 LT/ST 增益如何分摊无关）。
float RunOutputRmsDb(float dbfs, int num_channels) {
  std::vector<int16_t> buf;
  AppendTone(buf, dbfs, 12.0f);  // 12s 足够收敛
  apm::StreamConfig sc(kFs, num_channels);
  AGC_CONFIG cfg;
  cfg.version = AGC_VERSION_2;
  cfg.EnableCompressor = true;
  cfg.v2_presets[kUnknown].LongTermMaxGainDb = 12.0f;  // 放开 LT 抬升以便观察
  agc::TwoLevelCompressorV2 comp(sc, cfg);
  for (size_t off = 0; off + kFrame <= buf.size(); off += kFrame) {
    comp.ProcessCompressorAudio(buf.data() + off, kFrame, kUnknown);
  }
  // 尾部 2s 求 RMS（已处理的 buf，单声道路径）
  const size_t tail = static_cast<size_t>(2.0f * kFs);
  const size_t start = buf.size() > tail ? buf.size() - tail : 0;
  double sum_sq = 0.0;
  size_t n = 0;
  for (size_t i = start; i < buf.size(); ++i) {
    const double x = static_cast<double>(buf[i]) / 32767.0;
    sum_sq += x * x;
    ++n;
  }
  const double rms = n > 0 ? std::sqrt(sum_sq / static_cast<double>(n)) : 1e-9;
  return static_cast<float>(20.0 * std::log10(rms + 1e-12));
}
// 埋点 out_loudness_mean 在指定 TPL 阈值下的值（kUnknown，安静输入抬到目标后开 TPL 强压）。
// 测量统一后：stats meter 测 post-TPL 成品，故 TPL 强压时上报响度应明显下降。
float StatsLoudnessWithTpl(float in_dbfs, float tpl_db) {
  std::vector<int16_t> buf;
  AppendTone(buf, in_dbfs, 8.0f);
  apm::StreamConfig sc(kFs, 1);
  AGC_CONFIG cfg;
  cfg.version = AGC_VERSION_2;
  cfg.EnableCompressor = true;
  cfg.v2_presets[kUnknown].LongTermMaxGainDb = 12.0f;   // 放开抬升，使输出到目标电平
  cfg.v2_presets[kUnknown].TruePeakThresholdDb = tpl_db; // <0 启用 TPL；0 禁用
  agc::TwoLevelCompressorV2 comp(sc, cfg);
  for (size_t off = 0; off + kFrame <= buf.size(); off += kFrame) {
    comp.ProcessCompressorAudio(buf.data() + off, kFrame, kUnknown);
  }
  return comp.stats().out_loudness_mean();
}
}  // namespace

int main() {
  // 冒烟：构造 + 处理一段 -20dBFS 信号，确认确实处理了块。
  {
    std::vector<int16_t> buf;
    AppendTone(buf, -20.0f, 2.0f);
    apm::StreamConfig sc(kFs, 1);
    AGC_CONFIG cfg;
    cfg.version = AGC_VERSION_2;
    cfg.EnableCompressor = true;
    agc::TwoLevelCompressorV2 comp(sc, cfg);
    for (size_t off = 0; off + kFrame <= buf.size(); off += kFrame) {
      comp.ProcessCompressorAudio(buf.data() + off, kFrame, kUnknown);
    }
    CHECK(comp.stats().blocks_total > 0, "smoke: should process at least one block");
  }

  // Test C（声道感知）：同一安静输入，stereo 每声道输出 RMS 应比 mono 低 ~3dB（10log10(2)）。
  {
    const float r_mono   = RunOutputRmsDb(-30.0f, 1);
    const float r_stereo = RunOutputRmsDb(-30.0f, 2);
    const float d_db = r_mono - r_stereo;  // mono 比 stereo 高 ~3dB
    std::printf("[Test C] outRMS mono=%.2fdBFS stereo=%.2fdBFS delta=%.2fdB\n",
                r_mono, r_stereo, d_db);
    CHECK(d_db > 2.0f && d_db < 4.0f,
          "C: stereo per-channel output ~3dB lower than mono (channel-aware LUFS)");
  }

  // Test D（preset 结构不变量）：每类 preset 的响度阈值应满足 Target > Middle > Small
  // 的单调阶梯关系（具体数值由各自算法 preset 决定，这里只校验结构合法性）。
  {
    AGC_CONFIG cfg;
    for (int i = 0; i < 5; ++i) {  // v2_presets[5]：kUnknown..kSpeechWithBgm
      const auto& p = cfg.v2_presets[i];
      CHECK(p.TargetLevelDbfs > p.TargetMiddleLevelDbfs &&
                p.TargetMiddleLevelDbfs > p.TargetSmallLevelDbfs,
            "D: preset loudness thresholds are monotonic (Target>Middle>Small)");
    }
  }

  // Test E（测量统一）：埋点 out_loudness_mean 反映 post-TPL 成品。
  // 同一输入，TPL 禁用 vs 强压(-12dBFS)：强压时上报响度应明显更低（限幅压低了真实输出）。
  {
    const float l_off = StatsLoudnessWithTpl(-6.0f, 0.0f);    // TPL 禁用（响输入，输出近目标，峰值 ~-6dBFS）
    const float l_on  = StatsLoudnessWithTpl(-6.0f, -15.0f);  // TPL 强压（-15dBFS 夹住 -6dBFS 峰值）
    std::printf("[Test E] out_loudness_mean TPLoff=%.2f TPLon=%.2f drop=%.2fdB\n",
                l_off, l_on, l_off - l_on);
    CHECK(l_off - l_on > 1.0f,
          "E: stats loudness drops with TPL active (埋点 measures post-TPL output)");
  }

  if (g_failures == 0) {
    std::printf("ALL TESTS PASSED\n");
    return 0;
  }
  std::fprintf(stderr, "%d CHECK(s) FAILED\n", g_failures);
  return 1;
}
