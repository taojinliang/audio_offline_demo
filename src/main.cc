// 音量均衡离线 demo：直接调用 apm::AudioProcessingModuleV2，分别用 V1/V2 处理同一份音频，输出 WAV。
//
// 用法：
//   audio_offline_demo <input.wav> <out_v1.wav> <out_v2.wav> [options]
//
// V1：AGC_VERSION_1（既有压缩器路径）
// V2：AGC_VERSION_2（双路径 + LUFS + 内容感知）
//
// WAV I/O 直接复用项目内 common::WavReader / common::WavWriter（与播放器 audio_dump 同一份实现）。

#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <fstream>
#include <string>
#include <vector>

#include "kwai/core/player/operator/audio_processing/agc_config_json_parser.h"
#include "kwai/core/player/operator/audio_processing/audio_processing_defines.h"
#include "kwai/core/player/operator/audio_processing/audio_processing_v2.h"
#include "kwai/core/player/operator/audio_processing/modules/common_audio/file/wav_file.h"
#include "kwai/core/player/operator/audio_processing/modules/media_classifier/media_content_classifier.h"

namespace {

void PrintUsage(const char* exe) {
  std::fprintf(stderr,
      "Usage: %s <input.wav> <out_v1.wav> <out_v2.wav> [options]\n"
      "  --gain-params S               kAudioGainParams JSON：文件路径或内联 JSON 串（以 '{' 开头视为内联）。\n"
      "                                同一份 JSON 的 v1 块喂 V1 run、v2 块喂 V2 run，分别设置；\n"
      "                                缺省的场景/字段保留 AGC_CONFIG 调优默认值。不传则全用默认值。\n"
      "  --frame N                     每次处理的帧数（默认 1024，按单声道 sample 数）\n"
      "  --target-v1 dBFS              覆盖 V1 的 TargetLevelDbfs（在 JSON 之后生效；默认 -12=不覆盖）\n"
      "  --target-v2 dBFS              覆盖 V2 前 4 个 preset 的 TargetLevelDbfs 偏移（默认 -12=不覆盖）\n"
      "  --dump-classifier-csv P       V2 运行中把每帧分类器输出写入 CSV 文件 P\n"
      "  --second-level-window-ms N    V2 分类器聚合窗口（ms），默认 200\n",
      exe);
}

// 加载 --gain-params：以 '{' 开头视为内联 JSON，否则当文件路径读取其内容。
std::string LoadGainParams(const std::string& arg) {
  std::string s = arg;
  // 去掉首部空白后判断是否内联 JSON
  size_t p = s.find_first_not_of(" \t\r\n");
  if (p != std::string::npos && s[p] == '{') {
    return s;
  }
  std::ifstream f(arg, std::ios::binary);
  if (!f.is_open()) {
    std::fprintf(stderr, "[demo] --gain-params: cannot open file, treat as inline JSON: %s\n",
                 arg.c_str());
    return s;
  }
  std::string content((std::istreambuf_iterator<char>(f)),
                       std::istreambuf_iterator<char>());
  return content;
}

const char* MediaContentTypeName(MediaContentType t) {
  switch (t) {
    case MediaContentType::kSpeech:        return "Speech";
    case MediaContentType::kMusic:         return "Music";
    case MediaContentType::kMixed:         return "Mixed";
    case MediaContentType::kSpeechWithBgm: return "SpeechWithBgm";
    case MediaContentType::kUnknown: // fallthrough
    default:                               return "Unknown";
  }
}

// base：从 --gain-params 解析出的 AGC_CONFIG（同时含 V1 字段 + V2 presets）；
//       未传 --gain-params 时为结构体默认值（= 生产默认 / 调优 v2_presets）。
// 本函数在 base 之上按 run 强制版本，并应用命令行覆盖（在 JSON 之后生效）。
apm::AudioProcessingModuleV2 BuildAPM(int sample_rate, int num_channels,
                                       AGC_VERSION version,
                                       const AGC_CONFIG& base,
                                       int target_dbfs_override,
                                       int second_level_window_ms = 200) {
  APM_CONFIG apm_config;
  apm_config.enableAPM = true;
  apm_config.enableAudioVolume = false;
  apm_config.enableAudioPhaseDetection = false;
  apm_config.enableAudioDump = false;  // 我们自己用 WavWriter 写最终 V1/V2 输出
  apm_config.agc_config = base;
  apm_config.agc_config.version = version;  // 每次 run 强制版本（V1 用 v1 字段，V2 用 v2_presets）
  apm_config.agc_config.EnableCompressor = true;

  if (version == AGC_VERSION_1) {
    // 命令行覆盖：仅在显式给出（!= -12 哨兵）时生效，避免覆盖 JSON 里的 v1.targetLevelDbfs
    if (target_dbfs_override != -12) {
      apm_config.agc_config.TargetLevelDbfs = static_cast<int16_t>(target_dbfs_override);
    }
  } else {
    if (target_dbfs_override != -12) {
      const int delta = target_dbfs_override - apm_config.agc_config.v2_presets[0].TargetLevelDbfs;
      for (int i = 0; i < 4; ++i) {
        apm_config.agc_config.v2_presets[i].TargetLevelDbfs += delta;
      }
    }
    apm_config.agc_config.second_level_window_ms = second_level_window_ms;
  }

  apm::StreamConfig stream_config(sample_rate, static_cast<size_t>(num_channels));
  return apm::AudioProcessingModuleV2(apm_config, stream_config);
}

bool RunOne(const std::string& input_path, const std::string& output_path,
            AGC_VERSION ver, const std::string& tag,
            int frame_per_channel, int target_dbfs,
            const AGC_CONFIG& base,
            const std::string& classifier_csv_path,
            const std::string& telemetry_json_path = "",
            int second_level_window_ms = 200) {
  // 每个版本独立一个 reader/writer，保证状态隔离
  common::WavReader reader(input_path);
  if (reader.num_samples() == 0) {
    std::fprintf(stderr, "[demo] %s: cannot open or empty input: %s\n",
                 tag.c_str(), input_path.c_str());
    return false;
  }
  const int sample_rate = reader.sample_rate();
  const int num_channels = static_cast<int>(reader.num_channels());

  auto apm = BuildAPM(sample_rate, num_channels, ver, base, target_dbfs, second_level_window_ms);
  apm.EnableAudioProcessingModule(true);

  common::WavWriter writer(output_path, sample_rate,
                           static_cast<size_t>(num_channels),
                           common::WavFile::SampleFormat::kInt16);

  // V2 + 内容检测开启 + 指定了路径时，打开 CSV 准备每帧 dump
  std::ofstream csv;
  const bool dump_csv = (ver == AGC_VERSION_2) && !classifier_csv_path.empty();
  if (dump_csv) {
    csv.open(classifier_csv_path);
    if (!csv.is_open()) {
      std::fprintf(stderr, "[demo] %s: cannot open csv for write: %s\n",
                   tag.c_str(), classifier_csv_path.c_str());
      return false;
    }
    csv << "frame_index,time_ms,decision,decision_name,"
           "second_decision,second_decision_name,second_confidence,"
           "speech_prob,music_prob,mixed_prob,speech_with_bgm_prob,"
           "energy,energy_variation,zero_crossing_rate,spectral_centroid,"
           "spectral_flatness,spectral_flux,low_band_ratio,harmonic_strength,"
           "bgm_energy_db,bgm_presence,"
           "mfcc1,mfcc2,mfcc3,mfcc4\n";
  }

  // 按 frame_per_channel × num_channels 块流式处理，模拟真实播放
  std::vector<int16_t> chunk(static_cast<size_t>(frame_per_channel) * num_channels);
  size_t total_processed = 0;       // 累计 sample 数（含所有声道）
  size_t frame_index = 0;           // 喂入 ProcessAudio 的次数
  auto t0 = std::chrono::steady_clock::now();
  while (true) {
    const size_t got = reader.ReadSamples(chunk.size(), chunk.data());
    if (got == 0) break;
    // 本块起始时间（基于 ProcessAudio 之前已处理的样本数）
    const double chunk_start_ms = 1000.0 * total_processed / (sample_rate * num_channels);
    apm.ProcessAudio(chunk.data(), got);
    writer.WriteSamples(chunk.data(), got);

    if (dump_csv) {
      const apm::TimeProcessorV2* tp = apm.time_processor_v2();
      const apm::MediaContentClassifier* mcc = tp ? tp->media_content_classifier() : nullptr;
      if (mcc != nullptr) {
        const auto& f = mcc->last_features();
        const MediaContentType d = mcc->last_decision();
        csv << frame_index << ','
            << chunk_start_ms << ','
            << static_cast<int>(d) << ','
            << MediaContentTypeName(d) << ','
            << static_cast<int>(mcc->GetSecondLevelDecision()) << ','
            << MediaContentTypeName(mcc->GetSecondLevelDecision()) << ','
            << mcc->GetSecondLevelConfidence() << ','
            << mcc->speech_probability() << ','
            << mcc->music_probability() << ','
            << mcc->mixed_probability() << ','
            << mcc->speech_with_bgm_probability() << ','
            << f.energy << ','
            << f.energy_variation << ','
            << f.zero_crossing_rate << ','
            << f.spectral_centroid << ','
            << f.spectral_flatness << ','
            << f.spectral_flux << ','
            << f.low_band_ratio << ','
            << f.harmonic_strength << ','
            << f.bgm_energy_db << ','
            << f.bgm_presence << ','
            << f.mfcc[0] << ',' << f.mfcc[1] << ',' << f.mfcc[2] << ',' << f.mfcc[3] << '\n';
      }
    }

    total_processed += got;
    ++frame_index;
    if (got < chunk.size()) break;
  }
  auto t1 = std::chrono::steady_clock::now();
  const double cost_ms = std::chrono::duration<double, std::milli>(t1 - t0).count();
  const double duration_ms = 1000.0 * total_processed / (sample_rate * num_channels);
  std::fprintf(stderr, "[demo] %s done: cost=%.1f ms, duration=%.1f ms, RT=%.2fx → %s\n",
               tag.c_str(), cost_ms, duration_ms,
               duration_ms / std::max(1.0, cost_ms), output_path.c_str());
  if (dump_csv) {
    std::fprintf(stderr, "[demo] %s classifier csv: %zu rows → %s\n",
                 tag.c_str(), frame_index, classifier_csv_path.c_str());
  }

  // 监控埋点：流结束时把 ClassifierStats 写一份 JSON
  if (ver == AGC_VERSION_2  && !telemetry_json_path.empty()) {
    const apm::TimeProcessorV2* tp = apm.time_processor_v2();
    const apm::MediaContentClassifier* mcc = tp ? tp->media_content_classifier() : nullptr;
    if (mcc != nullptr) {
      const auto& s = mcc->stats();
      std::ofstream tj(telemetry_json_path);
      if (tj.is_open()) {
        tj << "{\n";
        tj << "  \"input\": \"" << input_path << "\",\n";
        tj << "  \"total_frames\": " << s.total_frames << ",\n";
        tj << "  \"total_duration_ms\": " << s.total_duration_ms << ",\n";
        tj << "  \"decision_counts\": {\n"
           << "    \"Unknown\": " << s.decision_counts[0] << ",\n"
           << "    \"Speech\": "  << s.decision_counts[1] << ",\n"
           << "    \"Music\": "   << s.decision_counts[2] << ",\n"
           << "    \"Mixed\": "   << s.decision_counts[3] << ",\n"
           << "    \"SpeechWithBgm\": " << s.decision_counts[4] << "\n"
           << "  },\n";
        tj << "  \"decision_pct\": {\n"
           << "    \"Unknown\": " << s.pct(0) << ",\n"
           << "    \"Speech\": "  << s.pct(1) << ",\n"
           << "    \"Music\": "   << s.pct(2) << ",\n"
           << "    \"Mixed\": "   << s.pct(3) << ",\n"
           << "    \"SpeechWithBgm\": " << s.pct(4) << "\n"
           << "  },\n";
        tj << "  \"flip_count\": " << s.flip_count << ",\n";
        tj << "  \"flips_per_sec\": " << s.flips_per_sec() << ",\n";
        tj << "  \"max_unknown_streak\": " << s.max_unknown_streak << ",\n";
        tj << "  \"mean_probs\": {\n"
           << "    \"speech\": " << s.mean_prob(0) << ",\n"
           << "    \"music\": "  << s.mean_prob(1) << ",\n"
           << "    \"mixed\": "  << s.mean_prob(2) << ",\n"
           << "    \"swb\": "    << s.mean_prob(3) << "\n"
           << "  },\n";
        tj << "  \"bgm_energy_db\": {\n"
           << "    \"mean\": " << s.mean_bgm_energy_db() << ",\n"
           << "    \"max\": "  << s.bgm_energy_db_max << ",\n"
           << "    \"min\": "  << s.bgm_energy_db_min << "\n"
           << "  },\n";
        // 线上上报镜像：7 个核心指标（分类器 3 + AGC 4）。
        // 走完整生产路径读取——从模块 APM_Status 取 online_report（验证嵌入 + 透传端到端通）。
        const AgcOnlineReport rep = apm.GetAPMStatus().online_report;
        tj << "  \"online_report\": {\n"
           << "    \"valid\": " << (rep.valid ? "true" : "false") << ",\n"
           << "    \"decision_pct\": {\n"
           << "      \"Unknown\": "       << rep.decision_pct[0] << ",\n"
           << "      \"Speech\": "        << rep.decision_pct[1] << ",\n"
           << "      \"Music\": "         << rep.decision_pct[2] << ",\n"
           << "      \"Mixed\": "         << rep.decision_pct[3] << ",\n"
           << "      \"SpeechWithBgm\": " << rep.decision_pct[4] << "\n"
           << "    },\n"
           << "    \"dominant_content_type\": " << rep.dominant_content_type << ",\n"
           << "    \"flips_per_sec\": "      << rep.flips_per_sec << ",\n"
           << "    \"max_unknown_streak\": " << rep.max_unknown_streak << ",\n"
           << "    \"out_loudness_mean\": "  << rep.out_loudness_mean << ",\n"
           << "    \"out_loudness_sigma\": " << rep.out_loudness_sigma << ",\n"
           << "    \"tpl_active_pct\": "     << rep.tpl_active_pct << ",\n"
           << "    \"tpl_active_pct_db\": [" << rep.tpl_active_pct_db[0] << ", " << rep.tpl_active_pct_db[1] << "],\n"
           << "    \"gain_db_mean\": "       << rep.gain_db_mean << "\n"
           << "  }\n";
        tj << "}\n";
        std::fprintf(stderr, "[demo] %s telemetry → %s\n", tag.c_str(), telemetry_json_path.c_str());
      }
    }
  }
  return true;
}

}  // namespace

int main(int argc, char** argv) {
  if (argc < 4) {
    PrintUsage(argv[0]);
    return 2;
  }
  const std::string input_path = argv[1];
  const std::string out_v1 = argv[2];
  const std::string out_v2 = argv[3];

  int frame_per_channel = 1024;
  int target_v1 = -12;
  int target_v2 = -12;
  int second_level_window_ms = 200;
  std::string classifier_csv_path;
  std::string telemetry_json_path;
  std::string gain_params_arg;
  for (int i = 4; i < argc; ++i) {
    std::string a = argv[i];
    if (a == "--gain-params" && i + 1 < argc) {
      gain_params_arg = argv[++i];
    } else if (a == "--frame" && i + 1 < argc) {
      frame_per_channel = std::atoi(argv[++i]);
    } else if (a == "--target-v1" && i + 1 < argc) {
      target_v1 = std::atoi(argv[++i]);
    } else if (a == "--target-v2" && i + 1 < argc) {
      target_v2 = std::atoi(argv[++i]);
    } else if (a == "--dump-classifier-csv" && i + 1 < argc) {
      classifier_csv_path = argv[++i];
    } else if (a == "--telemetry-json" && i + 1 < argc) {
      telemetry_json_path = argv[++i];
    } else if (a == "--second-level-window-ms" && i + 1 < argc) {
      second_level_window_ms = std::atoi(argv[++i]);
    } else {
      std::fprintf(stderr, "unknown arg: %s\n", a.c_str());
      PrintUsage(argv[0]);
      return 2;
    }
  }

  // 先打印输入信息（开一次 reader 读完关掉）
  {
    common::WavReader r(input_path);
    if (r.num_samples() == 0) {
      std::fprintf(stderr, "[demo] cannot open: %s\n", input_path.c_str());
      return 1;
    }
    std::fprintf(stderr, "[demo] input: %s, %d Hz, %zu ch, %.2f s (%zu samples)\n",
                 input_path.c_str(), r.sample_rate(), r.num_channels(),
                 static_cast<double>(r.num_samples()) /
                     (r.sample_rate() * r.num_channels()),
                 r.num_samples());
  }

  // 解析 --gain-params 到 base（含 V1 字段 + V2 presets）；不传则用结构体默认值。
  AGC_CONFIG base;
  if (!gain_params_arg.empty()) {
    const std::string json = LoadGainParams(gain_params_arg);
    if (apm::ParseAgcConfigJson(json, &base)) {
      std::fprintf(stderr, "[demo] gain-params parsed:\n%s", base.AGCConfigToString().c_str());
    } else {
      std::fprintf(stderr, "[demo] gain-params parse failed, use defaults. raw=%s\n", json.c_str());
    }
  }

  bool ok = true;
  ok &= RunOne(input_path, out_v1, AGC_VERSION_1, "V1", frame_per_channel, target_v1, base, "");
  ok &= RunOne(input_path, out_v2, AGC_VERSION_2, "V2", frame_per_channel, target_v2, base,
               classifier_csv_path, telemetry_json_path, second_level_window_ms);
  return ok ? 0 : 1;
}
