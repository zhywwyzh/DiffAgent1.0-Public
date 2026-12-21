// Compile once per header. Both binaries exercise the real More-Thuente search.
#include <optimizer/lbfgs.hpp>

#include <cassert>
#include <cmath>
#include <iostream>
#include <vector>

namespace {
using namespace lbfgs;

struct Quadratic {
  double h, offset;
  std::vector<double> limits;
  int evaluations = 0;
  std::vector<double> starts{};

  static double evaluate(void* context, const double* x, double* g, int) {
    auto& q = *static_cast<Quadratic*>(context);
    ++q.evaluations;
    g[0] = q.h * x[0];
    return .5 * g[0] * x[0] + q.offset;
  }

  // Called exactly once per outer iteration, independent of line-search trials.
  static double stepBound(void* context, const double* x, const double* d, int) {
    auto& q = *static_cast<Quadratic*>(context);
    assert(std::isfinite(d[0]));
    q.starts.push_back(x[0]);
    return q.limits.size() == 1 ? q.limits.front() : q.limits.at(q.starts.size() - 1);
  }
};

void solve(const char* name, Quadratic q, double x, lbfgs_parameter_t params) {
  double fx;
  const int rc = lbfgs_optimize(1, &x, &fx, Quadratic::evaluate, Quadratic::stepBound,
                                nullptr, &q, &params);
  assert(std::isfinite(x) && std::isfinite(fx));
  assert(rc == LBFGSERR_MAXIMUMITERATION || rc == LBFGS_STOP || rc == LBFGS_CONVERGENCE);
  const char* reason = rc == LBFGSERR_MAXIMUMITERATION ? "limit" :
                       rc == LBFGS_STOP ? "past" : "gradient";
  std::cout << name << ' ' << reason << ' ' << q.starts.size() << ' ' << q.evaluations;
  if (q.limits.size() > 1) {
    assert(x == 0 && fx == 0);
    std::cout << ' ';
  }
  // Reconstruct which pairs qualified for the next direction. The terminal
  // point exits before any history update.
  for (size_t i = 1; i < q.starts.size(); ++i) {
    const double s = q.starts[i] - q.starts[i - 1];
    const bool accepted = q.h * s * s > DBL_EPSILON;
    if (q.limits.size() == 1) assert(!accepted);
    else std::cout << (accepted ? 'A' : 'S');
  }
  std::cout << '\n';
}

// Compare every evaluated point on an ordinary positive definite problem.
double ellipsoid(void*, const double* x, double* g, int) {
  std::cout << ' ' << x[0] << ' ' << x[1];
  g[0] = x[0];
  g[1] = 4 * x[1];
  return .5 * (g[0] * x[0] + g[1] * x[1]);
}
}  // namespace

int main() {
  lbfgs::lbfgs_parameter_t params;
  lbfgs::lbfgs_load_default_parameters(&params);
  params.mem_size = 16;
  params.max_iterations = 200;
  params.min_step = 1e-32;
  params.past = 3;
  params.delta = .01;

  // The line search halves the supplied bound to 2^-103. The old solver
  // naturally converges after 216 steps, even when its k stays at one.
  const double start = std::ldexp(1., -75);
  Quadratic tiny{std::ldexp(1., 100), 0., {std::ldexp(1., -102)}};
  solve("limit", tiny, start, params);
  tiny.offset = std::ldexp(48., -51);  // Three-step decrease crosses .01 on step four.
  solve("past", tiny, start, params);
  tiny.offset = 0.;
  params.max_iterations = 1;
  solve("one", tiny, start, params);
  params.max_iterations = 0;
  solve("unlimited", tiny, start, params);

  params.past = 0;
  params.g_epsilon = 0.;
  params.max_iterations = 3;
  solve("mixed", {.5, 0., {.5, 2., 2.}}, std::ldexp(1., -24), params);
  params.mem_size = 2;
  params.max_iterations = 5;
  solve("wrap", {.5, 0., {2., 1., .25, 2., 2.}}, std::ldexp(1., -22), params);

  params.max_iterations = 200;
  params.g_epsilon = 1e-5;
  double x[] = {3., -2.}, fx;
  std::cout << "normal" << std::hexfloat;
  const int rc = lbfgs::lbfgs_optimize(2, x, &fx, ellipsoid, nullptr, nullptr, nullptr, &params);
  assert(rc == lbfgs::LBFGS_CONVERGENCE && fx < 1e-10);
  std::cout << ' ' << rc << ' ' << x[0] << ' ' << x[1] << ' ' << fx << '\n';
}
