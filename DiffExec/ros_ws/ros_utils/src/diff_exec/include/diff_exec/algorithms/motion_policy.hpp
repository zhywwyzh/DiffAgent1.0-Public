#pragma once

#include <cmath>

namespace diff_exec {

template <class Command>
bool needsYawTarget(const Command& action) {
  return action.kind == Command::ROTATE || action.yaw_policy == Command::ALIGN_AT_END;
}

// Resolve once at dispatch. Replanned pieces keep the same approach bearing.
template <class Command>
double motionYaw(const Command& action, double dx, double dy, double current) {
  if (action.yaw_policy == Command::APPROACH && (dx != 0 || dy != 0))
    return std::atan2(dy, dx);
  return current;
}

template <class Command>
bool yawSatisfied(const Command& action, double target, double measured, double tolerance) {
  if (!needsYawTarget(action)) return true;
  return std::abs(std::remainder(target - measured, 2 * M_PI)) <= tolerance;
}

}  // namespace diff_exec
