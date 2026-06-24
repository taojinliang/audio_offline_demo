// demo stub for kwai/common/common_util.h
// 真实实现里 GetFilePathByfileName 会拼上 sandbox / 沙箱目录前缀；
// demo 离线场景下文件名直接当成绝对/相对路径用，identity 即可。
#ifndef AUDIO_OFFLINE_DEMO_STUB_KWAI_COMMON_COMMON_UTIL_H_
#define AUDIO_OFFLINE_DEMO_STUB_KWAI_COMMON_COMMON_UTIL_H_

#include <string>

namespace kwai {
namespace common {

class CommonPathUtil {
 public:
  static std::string GetFilePathByfileName(const std::string& name) { return name; }
};

}  // namespace common
}  // namespace kwai

#endif  // AUDIO_OFFLINE_DEMO_STUB_KWAI_COMMON_COMMON_UTIL_H_
