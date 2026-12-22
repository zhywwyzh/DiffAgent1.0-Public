// ROS-independent tests using the pinned polynomial implementation.
#include <plan_manage/curve_brake.h>
#include <plan_manage/yaw_integrator.h>
#include <diff_exec/algorithms/motion_policy.hpp>

#include <cassert>
#include <cmath>
#include <iostream>

namespace {
using diff_planner::YawIntegrator;
namespace brake = diff_planner::curve_brake;
constexpr double speed = 1.04719755, acc = 2.0943951, eps = 1e-9;

void turn(double start, double goal) {
  YawIntegrator y{start, 0., speed, acc};
  const double initial = std::remainder(goal - start, 2*M_PI);
  double angle = 0.;
  for (int i = 0; i < 500; ++i) {
    const double dt = i%2 ? .012 : .008;
    const auto last = y;
    y.step(dt, true, goal);
    const double delta = std::remainder(y.yaw - last.yaw, 2*M_PI);
    assert(std::abs(delta - y.rate*dt) < eps);
    assert(std::abs(y.rate) <= speed + eps);
    assert(std::abs(y.rate - last.rate) <= acc*dt + eps);
    angle += delta;
  }
  assert(std::abs(initial - angle) < eps);
  assert(std::abs(y.rate) < eps);
}

void testYaw() {
  turn(3.12, -3.12);
  turn(-3.12, 3.12);
  turn(-.16, -.71);
  turn(0., 3.);
  turn(-1., -1.);
  YawIntegrator y{0., 0., speed, acc};
  for (int i = 0; i < 80; ++i) y.step(.01, true, -2.);
  assert(std::abs(y.rate + speed) < eps);
  for (int i = 0; i < 60; ++i) {
    const auto last = y;
    y.step(.01, false, 2.);  // STOP ignores the earlier heading.
    assert(y.rate >= last.rate && y.rate <= 0.);
    assert(y.rate - last.rate <= acc*.01 + eps);
  }
  const double stopped = y.yaw;
  y.step(.01, false, -2.);
  assert(y.yaw == stopped && y.rate == 0.);
  y.step(.01, true, stopped + .5);
  assert(std::abs(y.rate - .01*acc) < eps);

  // The bearing to a fixed goal can cross +/-pi as the trajectory bends.
  YawIntegrator moving{std::atan2(.1, -1.), 0., speed, acc};
  for (int i = 1; i <= 100; ++i) {
    const double bearing = std::atan2(.1 - .002*i, -1.);
    moving.step(.01, true, bearing);
    assert(moving.rate >= 0. && moving.rate <= speed);
    assert(std::abs(std::remainder(bearing - moving.yaw, 2*M_PI)) < .02);
  }
  assert(moving.yaw < 0.);
}

void testCurve() {
  poly_traj::CoefficientMat c = poly_traj::CoefficientMat::Zero();
  c(0,4) = .7;
  c(1,3) = .1;
  poly_traj::Trajectory path, result;
  path.emplace_back(3., c);  // p(t) = (.7t, .1t², 0)
  const double start = .4;
  assert(brake::build(path, start, 1., 2., result));
  const double T = result.getTotalDuration();
  assert((path.getPos(start) - result.getPos(0.)).norm() < eps);
  assert((path.getVel(start) - result.getVel(0.)).norm() < eps);
  assert((path.getAcc(start) - result.getAcc(0.)).norm() < eps);
  double last_rate = 1.;
  for (int i = 0; i <= 500; ++i) {
    const double u = double(i)/500;
    const auto p = result.getPos(T*u);
    const auto v = result.getVel(T*u);
    const auto a = result.getAcc(T*u);
    assert((p - brake::retime(path, start, T, u).p).norm() < 1e-7);
    assert(v.norm() <= 1. && a.norm() <= 2.);
    const double rate = v.x() / .7;
    assert(rate >= -eps && rate <= last_rate + eps);
    last_rate = rate;
  }
  assert((result.getPos(T) - path.getPos(start + T/2)).norm() < eps);
  assert(result.getVel(T).norm() < eps && result.getAcc(T).norm() < eps);
  assert(!brake::build(path, 2.99, 1., 2., result));  // Out of committed path.
  assert(!brake::build(path, start, .5, 2., result));  // Dynamic bound.
  assert(!brake::build(poly_traj::Trajectory{}, 0., 1., 2., result));
  // Accelerating segment captured from the SO3 handover test. The original
  // 1.6*v/a duration made the acceleration hull exceed 2 m/s² at this time.
  c.setZero();
  c.row(0) << -.01199095510, .00055687135, .022303259, .124176517, .644747615, 1.224951386;
  poly_traj::Trajectory accelerating;
  accelerating.emplace_back(1.288140535, c);
  assert(brake::build(accelerating, .442260929, 1.05, 2., result));
  // A rising speed on the 4.20, -0.80, -0.41 m approach consumes more
  // acceleration than a stop sized only for the initial speed.
  c << .000506645, .028393744, -.183751598, .381478608, .664671957, 1.52575505,
       -.000096502, -.005408355, .03500041, -.072662845, -.126603991, -.30252457,
       -.000046002, -.002814465, .018144866, -.037721414, -.06452994, 1.90354109;
  poly_traj::Trajectory approach;
  approach.emplace_back(1.590250134, c);
  assert(brake::build(approach, .174197737, 1.05, 2., result));
  const Eigen::Vector3d position(-.393437, 7.178396, 1.770425);
  const auto hold = brake::stationary(position);
  assert(hold.getTotalDuration() == 2.);
  for (double t : {0., .2, 1., 1.99, 2.}) {
    assert(hold.getPos(t) == position);
    assert(hold.getVel(t).isZero() && hold.getAcc(t).isZero() && hold.getJer(t).isZero());
  }
}

void testPolicy() {
  struct Command {
    enum { NAVIGATE, ROTATE, STOP };
    enum { HOLD, APPROACH, ALIGN_AT_END };
    int kind, yaw_policy;
  };
  Command m{Command::NAVIGATE, Command::APPROACH};
  const double tol = 5*M_PI/180.;
  assert(std::abs(diff_exec::motionYaw(m, 4.2, -.8, -.71) - std::atan2(-.8,4.2)) < eps);
  assert(diff_exec::yawSatisfied(m, -.71, -.16, tol));
  assert(!diff_exec::needsYawTarget(m));
  assert(diff_exec::motionYaw(m, 0., 0., -.71) == -.71);
  m.yaw_policy = Command::HOLD;
  assert(!diff_exec::needsYawTarget(m));
  assert(diff_exec::motionYaw(m, -1., 0., -.16) == -.16);
  assert(diff_exec::yawSatisfied(m, -.71, -.16, tol));
  m.yaw_policy = Command::ALIGN_AT_END;
  assert(diff_exec::needsYawTarget(m));
  assert(!diff_exec::yawSatisfied(m, -.71, -.16, tol));
  assert(diff_exec::yawSatisfied(m, -3.12, 3.12, tol));
  m = {Command::ROTATE, Command::HOLD};
  assert(!diff_exec::yawSatisfied(m, -.71, -.16, tol));
  assert(diff_exec::needsYawTarget(m));
}
}  // namespace

int main() {
  testYaw();
  testCurve();
  testPolicy();
  std::cout << "yaw, curve brake, stationary hold and completion policy passed\n";
}
