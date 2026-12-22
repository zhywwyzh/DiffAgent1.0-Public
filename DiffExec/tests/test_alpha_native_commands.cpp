#include "diff_exec/algorithms/camera_geometry.hpp"
#include "diff_exec/algorithms/geometry.hpp"
#include "diff_exec/algorithms/motion_waypoints.hpp"
#include "diff_exec/inference/operator_commands.hpp"

#include <algorithm>
#include <cassert>
#include <cmath>
#include <limits>

namespace {
using namespace diff_exec;

constexpr BackoffOptions kBackoff{0.4, 0.2, 0.8, 2.0, std::nullopt, 0.7, 0.35};

double distance_to(const Pose6& pose, const Vec3& point) {
  return std::hypot(pose[0] - point[0], pose[1] - point[1], pose[2] - point[2]);
}

std::optional<BackoffSelection> backoff(
    const Pose6& current, const std::vector<Vec3>& obstacles,
    const BackoffOptions& options = kBackoff) {
  const Vec3 origin{current[0], current[1], current[2]};
  const auto near = filter_near_points(obstacles, origin, options.clearance);
  const auto result = select_directional_backoff(current, near, obstacles, options);
  if (result) {
    const auto& target = result->waypoint;
    assert(target[5] == current[5]);
    assert(std::isfinite(target[2]));
    assert(!options.minimum_height || target[2] >= *options.minimum_height);
    assert(!options.maximum_height || target[2] < *options.maximum_height);
    assert(std::abs(distance_to(target, origin) - options.back_distance) < 1e-9);
    double nearest = std::numeric_limits<double>::infinity();
    for (const auto& point : obstacles) {
      nearest = std::min(nearest, distance_to(target, point));
    }
    assert(nearest > options.clearance);
    assert(std::abs(result->min_obstacle_distance_m - nearest) < 1e-9);
    double sum = 0.0;
    for (const auto& point : near) sum += distance_to(target, point);
    const double mean = sum / near.size();
    assert(std::abs(result->mean_near_distance_m - mean) < 1e-9);
    const double score = options.primary_weight * nearest + options.secondary_weight * mean;
    assert(std::abs(result->combined_score - score) < 1e-9);
  }
  return result;
}

void test_backoff_directions() {
  const Pose6 low{0.0, 0.0, 0.8, 0.0, 0.0, 1.1};
  const auto rise = backoff(low, {{0.0, 0.0, 0.65}});
  assert(rise && rise->waypoint[0] == 0.0 && rise->waypoint[1] == 0.0);
  assert(std::abs(rise->waypoint[2] - 1.2) < 1e-9);

  const Pose6 current{1.0, -2.0, 1.4, 0.0, 0.0, -0.7};
  const auto drop = backoff(current, {{1.0, -2.0, 1.55}});
  assert(drop && drop->waypoint[0] == 1.0 && drop->waypoint[1] == -2.0);
  assert(std::abs(drop->waypoint[2] - 1.0) < 1e-9);
  const auto away = backoff(current, {{1.1, -2.0, 1.4}});
  assert(away && std::abs(away->waypoint[0] - 0.6) < 1e-9);
  assert(away->waypoint[1] == -2.0 && away->waypoint[2] == current[2]);
  assert(!backoff(current, {{2.0, -2.0, 1.4}}));
}

void test_office_backoff() {
  const Pose6 current{0.0, 0.0, 0.8, 0.0, 0.0, 0.0};
  std::vector<Vec3> grid{{0.125, 0.0, 0.675}, {0.0625, 0.0, 0.675}};
  const auto floor_only = backoff(current, grid);
  constexpr double shelf_x = -0.375;
  assert(floor_only && floor_only->waypoint[2] > current[2]);
  assert(std::abs(floor_only->waypoint[0] - shelf_x) < kBackoff.clearance);
  // All bookcase cells are outside the trigger sphere.
  for (int y = -8; y <= 8; ++y) {
    for (int z = -2; z <= 8; ++z) {
      grid.push_back({shelf_x, y * 0.0625, current[2] + z * 0.0625});
    }
  }
  const auto escape = backoff(current, grid);
  assert(escape && escape->waypoint[2] > current[2]);
  assert(escape->waypoint[0] >= current[0]);
  const auto repeat = backoff(current, grid);
  assert(repeat && repeat->waypoint == escape->waypoint);
}

void test_backoff_height_limits() {
  const Pose6 high{0.0, 0.0, 1.6, 0.0, 0.0, 0.0};
  const auto up = backoff(high, {{0.0, 0.0, 1.5}});
  assert(up && up->waypoint[2] > high[2] && up->waypoint[2] < 2.0);
  const Pose6 low{0.0, 0.0, 1.0, 0.0, 0.0, 0.0};
  const auto down = backoff(low, {{0.0, 0.0, 1.1}});
  assert(down && down->waypoint[2] < low[2] && down->waypoint[2] >= 0.8);
  const Pose6 minimum{0.0, 0.0, 0.8, 0.0, 0.0, 0.0};
  const auto level = backoff(minimum, {{0.0, 0.0, 0.9}});
  assert(level && level->waypoint[2] == 0.8);

  auto stable = kBackoff;
  stable.stable_height = 1.1;
  const auto fixed = backoff(low, {{0.0, 0.0, 0.9}}, stable);
  assert(fixed && fixed->waypoint[2] == *stable.stable_height);
  stable.stable_height = 2.0;
  assert(!backoff(high, {{0.0, 0.0, 1.5}}, stable));
}

void test_independent_backoff_height_switches() {
  const Pose6 low{0.0, 0.0, 0.8, 0.0, 0.0, 0.0};
  const Pose6 high{0.0, 0.0, 1.8, 0.0, 0.0, 0.0};
  for (bool floor_enabled : {false, true}) {
    for (bool ceiling_enabled : {false, true}) {
      auto options = kBackoff;
      if (!floor_enabled) options.minimum_height.reset();
      if (!ceiling_enabled) options.maximum_height.reset();

      // Without the relevant bound, the best escape is purely vertical.
      const auto down = backoff(low, {{0.0, 0.0, 0.9}}, options);
      assert(down && down->waypoint[2] == (floor_enabled ? 0.8 : 0.4));
      const auto up = backoff(high, {{0.0, 0.0, 1.7}}, options);
      assert(up && up->waypoint[2] > high[2]);
      assert(ceiling_enabled ? up->waypoint[2] < 2.0 : up->waypoint[2] == 2.2);

      // Fixed-height rings use the same inclusive floor and exclusive ceiling.
      options.stable_height = 0.8;
      assert(backoff(low, {{0.0, 0.0, 0.9}}, options));
      options.stable_height = 0.6;
      assert(backoff(low, {{0.0, 0.0, 0.9}}, options).has_value() == !floor_enabled);
      options.stable_height = 2.0;
      assert(backoff(high, {{0.0, 0.0, 1.7}}, options).has_value() == !ceiling_enabled);
      options.stable_height = std::numeric_limits<double>::quiet_NaN();
      assert(!backoff(high, {{0.0, 0.0, 1.7}}, options));
    }
  }
}

void test_backoff_obstructions() {
  const Pose6 current{0.0, 0.0, 1.4, 0.0, 0.0, 0.3};
  const Vec3 front{0.1, 0.0, 1.4};
  // At fixed height, only the two tangents leave both trigger spheres.
  auto stable = kBackoff;
  stable.stable_height = current[2];
  const auto tangent = backoff(current, {front, {-0.1, 0.0, 1.4}}, stable);
  assert(tangent && std::abs(tangent->waypoint[0]) < 1e-9);
  assert(tangent->waypoint[2] == current[2]);

  // Even with only the near-point score, a clear endpoint cannot justify
  // crossing an external cell halfway along the preferred negative-X step.
  auto options = kBackoff;
  options.primary_weight = 0.0;
  options.back_distance = 0.6;
  const Vec3 midway{-0.3, 0.0, 1.4};
  const auto detour = backoff(current, {front, midway}, options);
  assert(detour);
  const double transverse = std::hypot(detour->waypoint[1], detour->waypoint[2] - current[2]);
  assert(0.3 * transverse / options.back_distance > options.clearance);
  assert(backoff(current, {front, {-0.65, 0.0, 1.4}}, options));

  std::vector<Vec3> blocked{front};
  for (int axis = 0; axis < 3; ++axis) {
    for (double sign : {-1.0, 1.0}) {
      Vec3 cell{current[0], current[1], current[2]};
      cell[axis] += sign * 0.23;
      blocked.push_back(cell);
    }
  }
  assert(!backoff(current, blocked));
}
}  // namespace

int main() {
  using namespace diff_exec;
  test_backoff_directions();
  test_office_backoff();
  test_backoff_height_limits();
  test_independent_backoff_height_switches();
  test_backoff_obstructions();

  const auto takeoff = parse_native_operator_command(" Take OFF! ");
  const auto landing = parse_native_operator_command("降落。");
  const auto stop = parse_native_operator_command("/stop");
  assert(takeoff && takeoff->kind == CommandKind::Takeoff);
  assert(landing && landing->kind == CommandKind::Landing);
  assert(stop && stop->kind == CommandKind::EmergencyStop);
  assert(!parse_native_operator_command("take off, then search the chair"));

  // Return-to-object matching relies on this normalization for both labels.
  assert(clean_native_object_name("  THE chair。!?  ") == "chair");
  assert(clean_native_object_name("An apple.") == "apple");
  assert(clean_native_object_name("a red chair!") == "red chair");
  assert(clean_native_object_name("  那个椅子。 ") == "那个椅子");

  // These are the internal representations emitted by basic_flight.translate.
  const Pose6 current{0.0, 0.0, 2.0, 0.0, 0.0, 0.0};
  const auto back = translation_waypoint(current, "back", 2.0, 0.0, "", "", 0, false, 2.0);
  assert(back && back->waypoint[0] == -2.0 && back->waypoint[1] == 0.0);
  const double component = std::sqrt(2.0);
  for (const char* side : {"left", "right"}) {
    const auto diagonal = translation_waypoint(
        current, "angled", 2.0, 45.0, "backward", side, 0, false, 2.0);
    assert(diagonal);
    assert(std::abs(diagonal->waypoint[0] + component) < 1e-9);
    const double expected_y = side[0] == 'l' ? component : -component;
    assert(std::abs(diagonal->waypoint[1] - expected_y) < 1e-9);
    assert(diagonal->waypoint[2] == current[2] && diagonal->waypoint[5] == current[5]);
  }
}
