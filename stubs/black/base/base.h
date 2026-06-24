// Stub for offline demo —— 用最小实现替换 anole base.h，避开 anole/log/cthread 等重依赖。
// 只提供 audio_processing_v2.cc / two_level_compressor_v2.cc / time_processor_v2.cc 用到的几个符号。
#ifndef AUDIO_OFFLINE_DEMO_STUB_BLACK_BASE_BASE_H
#define AUDIO_OFFLINE_DEMO_STUB_BLACK_BASE_BASE_H

#include <chrono>
#include <cstdint>
#include <cstdio>

using TTime = int64_t;

inline TTime DemoNowMs() {
  return std::chrono::duration_cast<std::chrono::milliseconds>(
             std::chrono::steady_clock::now().time_since_epoch()).count();
}

#define DNOW (DemoNowMs())

// LOGI(returnType, fmt, ...) —— anole 风格的可变参 log 宏，第一个参数是函数返回类型（unused）。
// demo 里映射成 stderr printf；通过环境变量 AUDIO_DEMO_QUIET=1 可以静音。
#define LOGI(retType, fmt, ...) \
  do { \
    static const char* _quiet = std::getenv("AUDIO_DEMO_QUIET"); \
    if (!_quiet || _quiet[0] != '1') { \
      std::fprintf(stderr, "[demo] " fmt "\n", ##__VA_ARGS__); \
    } \
  } while (0)

#define LOGE(retType, fmt, ...) \
  do { std::fprintf(stderr, "[demo:E] " fmt "\n", ##__VA_ARGS__); } while (0)

#define LOGD(retType, fmt, ...) ((void)0)
#define LOGW(retType, fmt, ...) \
  do { std::fprintf(stderr, "[demo:W] " fmt "\n", ##__VA_ARGS__); } while (0)

#endif  // AUDIO_OFFLINE_DEMO_STUB_BLACK_BASE_BASE_H
