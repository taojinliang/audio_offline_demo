// LoudnessMeter 绝对 LUFS 访问器单元测试（无 gtest 依赖）。
#include <cmath>
#include <cstdio>
#include <vector>

#include "kwai/core/player/operator/audio_processing/modules/loudness/loudness_meter.h"

static int g_failures = 0;
#define CHECK_NEAR(a, b, tol, msg)                                              \
  do {                                                                          \
    const double da = (a), db = (b);                                            \
    if (std::fabs(da - db) > (tol)) {                                           \
      std::fprintf(stderr, "FAIL: %s (%.4f vs %.4f, tol %.4f) (%s:%d)\n", msg,  \
                   da, db, (double)(tol), __FILE__, __LINE__);                  \
      ++g_failures;                                                             \
    }                                                                           \
  } while (0)

int main() {
  constexpr int kFs = 48000;
  apm::LoudnessMeter m;
  m.Configure(kFs);

  // 喂 0.4s 的 -20 dBFS(peak) 1kHz 正弦，填满 momentary 窗。
  const float amp = std::pow(10.0f, -20.0f / 20.0f);  // 0.1 归一化幅度
  const double dp = 2.0 * M_PI * 1000.0 / kFs;
  double phase = 0.0;
  for (int i = 0; i < kFs / 2; ++i) {
    m.ProcessSample(static_cast<float>(amp * std::sin(phase)));
    phase += dp;
  }

  const float rel = m.MomentaryDb();
  // 不变量 A：MomentaryLufs(1) == 相对 dB − 0.691
  CHECK_NEAR(m.MomentaryLufs(1), rel - 0.691f, 1e-3, "A: mono LUFS = rel - 0.691");
  // 不变量 B：双声道比单声道恰好高 10log10(2)（与信号无关）
  CHECK_NEAR(m.MomentaryLufs(2) - m.MomentaryLufs(1),
             10.0f * std::log10(2.0f), 1e-3, "B: stereo - mono = 10log10(2)");
  // 绝对量级：-20dBFS 峰值正弦 → 相对 ≈ -23.0(±0.7)，故 mono LUFS ≈ -23.7
  CHECK_NEAR(m.MomentaryLufs(1), -23.7f, 0.7f, "abs: mono ~ -23.7 LUFS");
  // num_channels<1 兜底取 1
  CHECK_NEAR(m.MomentaryLufs(0), m.MomentaryLufs(1), 1e-6, "guard: C<1 -> 1");

  if (g_failures == 0) { std::printf("ALL TESTS PASSED\n"); return 0; }
  std::fprintf(stderr, "%d CHECK(s) FAILED\n", g_failures);
  return 1;
}
