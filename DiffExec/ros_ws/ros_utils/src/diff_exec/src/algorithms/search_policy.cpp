#include "diff_exec/algorithms/search_policy.hpp"

#include <cmath>

namespace diff_exec {
namespace {

constexpr double kPi = 3.141592653589793238462643383279502884;

constexpr int kCommandStatusRunning = 0;
constexpr int kCommandStatusMissionDone = 1;
constexpr int kCommandStatusAdvanceReady = 2;

bool is_finished_status(int command_status) {
    return command_status == kCommandStatusMissionDone ||
        command_status == kCommandStatusAdvanceReady;
}

double yaw_delta_for_step(int step, double yaw_step_deg) {
    if (step == 0) {
        return yaw_step_deg;
    }
    if (step == 1) {
        return -2.0 * yaw_step_deg;
    }
    return -yaw_step_deg;
}

}  // namespace

bool is_yaw_search_sweep_exhausted(
    int yaw_steps_taken,
    double max_yaw_search,
    double yaw_step_deg,
    double search_left_deg,
    double search_right_deg) {
    if (static_cast<double>(yaw_steps_taken) >= max_yaw_search) {
        return true;
    }
    if (yaw_steps_taken == 0) {
        return false;
    }
    const double yaw_delta_deg = yaw_delta_for_step(
        yaw_steps_taken, yaw_step_deg);
    if (yaw_delta_deg >= 0.0) {
        return false;
    }
    const double next_right = search_right_deg + std::abs(yaw_delta_deg);
    return next_right - search_left_deg >= 360.0;
}

SearchPlan plan_search_action(
    const Pose6& current_state,
    bool is_stable,
    double stable_height,
    int yaw_steps_taken,
    double max_yaw_search,
    int climb_steps_taken,
    double max_z_search,
    double yaw_step_deg,
    double search_left_deg,
    double search_right_deg,
    double climb_step_m) {
    SearchPlan result{
        SearchAction::Exhausted,
        {0.0, 0.0, 0.0, 0.0, 0.0, 0.0},
        yaw_steps_taken,
        climb_steps_taken,
        search_left_deg,
        search_right_deg,
        stable_height,
    };
    double target_z = is_stable ? stable_height : current_state[2];

    if (static_cast<double>(yaw_steps_taken) < max_yaw_search) {
        const double yaw_delta_deg = yaw_delta_for_step(
            yaw_steps_taken, yaw_step_deg);
        bool need_rise_before_right_turn = false;
        if (yaw_delta_deg < 0.0) {
            const double next_right = search_right_deg + std::abs(yaw_delta_deg);
            need_rise_before_right_turn =
                next_right - search_left_deg >= 360.0;
        }
        if (!need_rise_before_right_turn) {
            result.action = SearchAction::RotateYaw;
            result.yaw_steps_taken = yaw_steps_taken + 1;
            if (yaw_delta_deg >= 0.0) {
                result.search_left_deg += yaw_delta_deg;
            } else {
                result.search_right_deg += std::abs(yaw_delta_deg);
            }
            result.waypoint = {
                current_state[0],
                current_state[1],
                target_z,
                0.0,
                0.0,
                current_state[5] + yaw_delta_deg * kPi / 180.0,
            };
            return result;
        }
    }

    if (static_cast<double>(climb_steps_taken) < max_z_search) {
        result.action = SearchAction::Rise;
        result.climb_steps_taken = climb_steps_taken + 1;
        result.yaw_steps_taken = 0;
        result.search_left_deg = 0.0;
        result.search_right_deg = 0.0;
        if (is_stable) {
            result.stable_height = stable_height + climb_step_m;
            target_z = result.stable_height;
        } else {
            target_z = current_state[2] + climb_step_m;
        }
        result.waypoint = {
            current_state[0],
            current_state[1],
            target_z,
            0.0,
            0.0,
            current_state[5],
        };
    }
    return result;
}

bool reacquire_due(double publish_time, double now, double interval) {
    if (publish_time <= 0.0) {
        return false;
    }
    return !(now - publish_time < interval);
}

int search_observation_status(bool nav_finish, int command_status) {
    if (!nav_finish) {
        return kCommandStatusRunning;
    }
    if (command_status == kCommandStatusRunning) {
        return kCommandStatusMissionDone;
    }
    return command_status;
}

bool search_far_push_requires_running(bool far_push, int command_status) {
    return far_push && is_finished_status(command_status);
}

bool should_finish_search_action(int command_status) {
    return is_finished_status(command_status);
}

bool should_replan_after_action(bool has_replan_command) {
    return has_replan_command;
}

}  // namespace diff_exec
