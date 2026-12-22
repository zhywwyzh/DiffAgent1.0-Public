#pragma once

#include <algorithm>
#include <cmath>

namespace diff_planner {

struct YawIntegrator {
  double yaw = 0.;
  double rate = 0.;
  double max_rate = 0.;
  double max_acc = 0.;

  // With semi-implicit integration the remaining stopping distance is a
  // discrete sum, dt*(v + (v-a*dt) + ...). Invert that sum to get the
  // square-root braking profile without overshooting on the last tick.
  void step(double dt, bool track, double target) {
    if (dt <= 0.) return;
    const double delta = max_acc * dt;
    double desired = 0.;
    if (track) {
      const double error = std::remainder(target - yaw, 2*M_PI);
      const double d = std::abs(error);
      const double ticks = std::max(1., std::ceil((std::sqrt(1. + 8.*d/(delta*dt)) - 1.)/2.));
      const double speed = d/(ticks*dt) + .5*(ticks-1.)*delta;
      desired = std::copysign(std::min(max_rate, speed), error);
    }
    rate = std::max(rate - delta, std::min(rate + delta, desired));
    yaw = std::remainder(yaw + rate*dt, 2*M_PI);
  }
};

}  // namespace diff_planner
