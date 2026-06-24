//
// demo 专用 shim：把 agc_config_json_parser.cc 里的
//   #include "libavkwai/cJSON.h"
// 重定向到自包含的 foundation cJSON 实现（external/third_party/foundation/cjson）。
//
// 生产端不走 stubs，仍使用 ffmpeg 自带的 libavkwai/cJSON.h，本文件不影响生产。
// 通过 CMake target_include_directories(BEFORE STUBS_DIR) 保证本 shim 优先命中。
//
#ifndef AUDIO_OFFLINE_DEMO_STUB_LIBAVKWAI_CJSON_H_
#define AUDIO_OFFLINE_DEMO_STUB_LIBAVKWAI_CJSON_H_

// 用带子目录的路径，避免 quote-include 先命中本 stub 自身（同名 cJSON.h）造成递归。
// foundation 父目录由 CMakeLists 的 include 目录提供。
#include "cjson/cJSON.h"

#endif  // AUDIO_OFFLINE_DEMO_STUB_LIBAVKWAI_CJSON_H_
