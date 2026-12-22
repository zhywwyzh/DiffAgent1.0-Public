#pragma once

#include <type_traits>

#include <opencv2/core/mat.hpp>

namespace diff_exec {
namespace ros1 {
class RosImageEncoder;
}

// Copy pixels once at ingress. Copies of this wrapper share only read access.
class ImmutableImage final {
 public:
    static ImmutableImage copyOf(const cv::Mat& image) {
        return ImmutableImage(image);
    }

    bool empty() const { return pixels_.empty(); }
    int rows() const { return pixels_.rows; }
    int cols() const { return pixels_.cols; }
    cv::Mat clone() const { return pixels_.clone(); }

    template<class T>
    T at(int row, int col) const {
        static_assert(std::is_same_v<T, unsigned char> || std::is_same_v<T, cv::Vec3b>);
        return pixels_.at<T>(row, col);
    }

 private:
    friend class VlmClient;
    friend class ros1::RosImageEncoder;

    explicit ImmutableImage(const cv::Mat& image) : pixels_(image.clone()) {}
    cv::Mat pixels_;
};

static_assert(!std::is_convertible_v<const ImmutableImage&, cv::Mat>);
static_assert(!std::is_convertible_v<const ImmutableImage&, const cv::Mat&>);

}  // namespace diff_exec
