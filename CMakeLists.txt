# =============================================================================
#  ⚠️  BRING YOUR OWN KERNEL  ⚠️
#
#  This is a methodology / evaluation-framework showcase. The loudness / AGC
#  algorithm KERNEL is intentionally NOT included in this repository.
#
#  The source list below references an external audio-processing kernel
#  (expected at ${AEMON_ROOT}). Without that kernel this project will NOT
#  compile — and that is by design.
#
#  To make it build, point AEMON_ROOT at a tree that provides the referenced
#  translation units & headers, e.g. your own loudness meter, content
#  classifier and two-level compressor implementing the same public API the
#  shell (src/main.cc) expects. The file paths below document the integration
#  contract; they are NOT shipped sources.
#
#  The Python tooling under scripts/ is fully self-contained and runs against
#  ANY binary that honours the `<input> <out_v1> <out_v2>` CLI contract.
# =============================================================================
cmake_minimum_required(VERSION 3.16)
project(audio_offline_demo C CXX)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

# 始终导出 compile_commands.json，供 clangd / Claude Code LSP 做符号导航
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

if(NOT CMAKE_BUILD_TYPE)
  set(CMAKE_BUILD_TYPE Release)
endif()

# 仓库根（按需调整：默认假设 demo 目录与 open-aemon3 同级）
set(AEMON_ROOT "${CMAKE_CURRENT_SOURCE_DIR}/../open-aemon3" CACHE PATH "open-aemon3 root")
if(NOT EXISTS "${AEMON_ROOT}")
  message(FATAL_ERROR "AEMON_ROOT not found: ${AEMON_ROOT}\n请用 -DAEMON_ROOT=<path> 指定")
endif()

set(AP_ROOT "${AEMON_ROOT}/kwai/core/player/operator/audio_processing")
set(STUBS_DIR "${CMAKE_CURRENT_SOURCE_DIR}/stubs")

# 注意：stubs 顺序由 target_include_directories(BEFORE) 在 add_executable 之后保证

# 全部音频处理相关源文件（避开 anole 主体，仅用 stubs）
set(AP_SOURCES
  ${AP_ROOT}/audio_processing_v2.cc
  ${AP_ROOT}/modules/time_processor_v2.cc
  ${AP_ROOT}/modules/gain_controller/gain_controller_v2.cc
  ${AP_ROOT}/modules/gain_controller/compressor/two_level_compressor.cc
  ${AP_ROOT}/modules/gain_controller/compressor/two_level_compressor_v2.cc
  ${AP_ROOT}/modules/media_classifier/media_content_classifier.cc
  ${AP_ROOT}/modules/loudness/k_weighting_filter.cc
  ${AP_ROOT}/modules/loudness/loudness_meter.cc
  ${AP_ROOT}/modules/common_audio/common/audio_util.cc
  # 复用项目内 WAV 读写实现（与播放器 audio_dump 同一套）
  ${AP_ROOT}/modules/common_audio/file/wav_file.cc
  ${AP_ROOT}/modules/common_audio/file/wav_header.cc
  ${AP_ROOT}/modules/common_audio/file/file_wrapper.cc
  ${AEMON_ROOT}/kwai/core/player/operator/audio_level/audio_level.cc
  ${AEMON_ROOT}/kwai/core/player/operator/audio_phase_detection/audio_phase_detection.cc
  # kAudioGainParams JSON 共享解析器（与生产 op_audio_process_v2 同一份逻辑）
  ${AP_ROOT}/agc_config_json_parser.cc
  # 自包含 cJSON 实现（demo 通过 stubs/libavkwai/cJSON.h shim 链到这里）
  ${AEMON_ROOT}/external/third_party/foundation/cjson/cJSON.c
)

set(DEMO_SOURCES
  src/main.cc
)

add_executable(audio_offline_demo ${DEMO_SOURCES} ${AP_SOURCES})

# stubs 必须在最前，shadow anole/black/base/base.h 与 kwai/common/common_util.h
target_include_directories(audio_offline_demo BEFORE PRIVATE
  ${STUBS_DIR}
)
target_include_directories(audio_offline_demo PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/src
  ${AEMON_ROOT}
  ${AP_ROOT}
  ${AP_ROOT}/modules/common_audio
  ${AP_ROOT}/modules/common_audio/file
  ${AP_ROOT}/modules/common_audio/common
  # foundation 父目录：供 stubs/libavkwai/cJSON.h shim 的 #include "cjson/cJSON.h" 解析
  ${AEMON_ROOT}/external/third_party/foundation
)

# CONFIG_AUDIO_DUMP 解锁 WavReader / WavWriter / WavWriterManager（项目内实现）
# 不会启用任何运行时 dump 行为（受 apm_config_.enableAudioDump 控制，默认 false）
target_compile_definitions(audio_offline_demo PRIVATE
  AUDIO_OFFLINE_DEMO=1
  CONFIG_AUDIO_DUMP=1
)

# 编译宽松：忽略库内的 unused 警告，避免 -Werror 干扰
target_compile_options(audio_offline_demo PRIVATE
  -Wno-unused-parameter
  -Wno-unused-variable
  -Wno-unused-function
  -Wno-deprecated-declarations
  -Wno-sign-compare
)

if(APPLE)
  target_link_libraries(audio_offline_demo PRIVATE pthread)
else()
  target_link_libraries(audio_offline_demo PRIVATE pthread m)
endif()

# —— 单元测试目标：LoudnessMeter 绝对 LUFS 访问器 ——
add_executable(loudness_meter_test test/loudness_meter_test.cc ${AP_SOURCES})
target_include_directories(loudness_meter_test BEFORE PRIVATE ${STUBS_DIR})
target_include_directories(loudness_meter_test PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/src
  ${AEMON_ROOT}
  ${AP_ROOT}
  ${AP_ROOT}/modules/common_audio
  ${AP_ROOT}/modules/common_audio/file
  ${AP_ROOT}/modules/common_audio/common
  ${AEMON_ROOT}/external/third_party/foundation
)
target_compile_definitions(loudness_meter_test PRIVATE
  AUDIO_OFFLINE_DEMO=1
  CONFIG_AUDIO_DUMP=1
)
target_compile_options(loudness_meter_test PRIVATE
  -Wno-unused-parameter -Wno-unused-variable -Wno-unused-function
  -Wno-deprecated-declarations -Wno-sign-compare
)
if(APPLE)
  target_link_libraries(loudness_meter_test PRIVATE pthread)
else()
  target_link_libraries(loudness_meter_test PRIVATE pthread m)
endif()

# —— 单元测试目标：TwoLevelCompressorV2 通道一致性 / preset 迁移 ——
add_executable(compressor_v2_test test/compressor_v2_test.cc ${AP_SOURCES})
target_include_directories(compressor_v2_test BEFORE PRIVATE ${STUBS_DIR})
target_include_directories(compressor_v2_test PRIVATE
  ${CMAKE_CURRENT_SOURCE_DIR}/src
  ${AEMON_ROOT}
  ${AP_ROOT}
  ${AP_ROOT}/modules/common_audio
  ${AP_ROOT}/modules/common_audio/file
  ${AP_ROOT}/modules/common_audio/common
  ${AEMON_ROOT}/external/third_party/foundation
)
target_compile_definitions(compressor_v2_test PRIVATE
  AUDIO_OFFLINE_DEMO=1
  CONFIG_AUDIO_DUMP=1
)
target_compile_options(compressor_v2_test PRIVATE
  -Wno-unused-parameter -Wno-unused-variable -Wno-unused-function
  -Wno-deprecated-declarations -Wno-sign-compare
)
if(APPLE)
  target_link_libraries(compressor_v2_test PRIVATE pthread)
else()
  target_link_libraries(compressor_v2_test PRIVATE pthread m)
endif()

message(STATUS "audio_offline_demo: AEMON_ROOT = ${AEMON_ROOT}")
message(STATUS "audio_offline_demo: STUBS_DIR  = ${STUBS_DIR}")
