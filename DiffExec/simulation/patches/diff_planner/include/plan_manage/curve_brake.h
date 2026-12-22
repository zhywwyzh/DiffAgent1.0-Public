#pragma once

#include <algorithm>
#include <cmath>
#include <optimizer/poly_traj_utils.hpp>

namespace diff_planner {
namespace curve_brake {

struct State {
  Eigen::Vector3d p, v, a;
};

// Diff's curve_brake::retime. Progress rate falls from 1 to 0 and consumes
// T/2 of the committed path clock. Preserve both terms of the acceleration.
inline State retime(const poly_traj::Trajectory& path, double start, double T, double u) {
  const double t = start + T * (u - u*u*u + .5*u*u*u*u);
  const double rate = (1.-u)*(1.-u)*(1.+2.*u);
  const double acc = -6.*u*(1.-u)/T;
  return {path.getPos(t), rate * path.getVel(t),
          rate*rate * path.getAcc(t) + acc * path.getVel(t)};
}

// Quintic Hermite segments in Bezier form. Derivative control polygons
// bound velocity and acceleration throughout a segment, including its interior.
inline bool append(poly_traj::Trajectory& result, const State& left, const State& right,
                   double dt, double max_speed, double max_acc) {
  poly_traj::CoefficientMat b, c;
  b.col(0) = left.p;
  b.col(1) = left.p + dt/5 * left.v;
  b.col(2) = left.p + .4*dt * left.v + dt*dt/20 * left.a;
  b.col(3) = right.p - .4*dt * right.v + dt*dt/20 * right.a;
  b.col(4) = right.p - dt/5 * right.v;
  b.col(5) = right.p;
  double factor = 1.;
  for (int k = 0; k <= 5; ++k) {
    c.col(5-k) = factor * b.col(0);
    for (int j = 0; j < 5-k; ++j) {
      b.col(j) = b.col(j+1) - b.col(j);
      if (k == 0 && 5*b.col(j).norm() > max_speed*dt) return false;
      if (k == 1 && 20*b.col(j).norm() > max_acc*dt*dt) return false;
    }
    factor *= double(5-k) / ((k+1)*dt);
  }
  result.emplace_back(dt, c);
  return true;
}

inline bool build(const poly_traj::Trajectory& path, double start, double max_speed,
                  double max_acc, poly_traj::Trajectory& result) {
  if (path.getPieceNum() == 0 || start < 0. || start >= path.getTotalDuration()) return false;
  const double speed = path.getVel(start).norm();
  if (speed == 0.) return false;
  // The retimed path consumes T/2 and has peak clock deceleration 1.5/T.
  // Account for speed growth on the committed curve by sizing for the
  // permitted speed, within Diff's [base, 1.6*base] interval. Build once.
  const double base = std::max(.25, 1.5 * speed / max_acc);
  const double available = 2. * (path.getTotalDuration() - start);
  if (base > available) return false;
  const double T = std::min({available, 1.6 * base, 1.5 * max_speed / max_acc});
  const int n = std::max(3, static_cast<int>(std::ceil(T/.08)));
  poly_traj::Trajectory candidate;
  State left = retime(path, start, T, 0.);
  for (int i = 1; i <= n; ++i) {
    const State right = retime(path, start, T, double(i)/n);
    if (!append(candidate, left, right, T/n, max_speed, max_acc)) return false;
    left = right;
  }
  result = std::move(candidate);
  return true;
}

// EGO's two one-second pieces with identical P and zero V/A. The exact
// polynomial is constant, so it needs no obstacle sampling or optimization.
inline poly_traj::Trajectory stationary(const Eigen::Vector3d& position) {
  poly_traj::CoefficientMat c = poly_traj::CoefficientMat::Zero();
  c.col(5) = position;
  poly_traj::Trajectory hold;
  hold.emplace_back(1., c);
  hold.emplace_back(1., c);
  return hold;
}

}  // namespace curve_brake
}  // namespace diff_planner
