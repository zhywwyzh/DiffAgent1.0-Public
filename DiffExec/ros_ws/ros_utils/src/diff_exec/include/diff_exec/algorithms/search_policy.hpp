#pragma once

#include "diff_exec/algorithms/geometry.hpp"

namespace diff_exec {

enum class SearchAction : int {
    Exhausted = 0,
    RotateYaw = 1,
    Rise = 2,
};

struct SearchPlan {
    SearchAction action;
    Pose6 waypoint;
    int yaw_steps_taken;
    int climb_steps_taken;
    double search_left_deg;
    double search_right_deg;
    double stable_height;
};

bool is_yaw_search_sweep_exhausted(
    int yaw_steps_taken,
    double max_yaw_search,
    double yaw_step_deg,
    double search_left_deg,
    double search_right_deg);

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
    double climb_step_m);

bool reacquire_due(double publish_time, double now, double interval);

int search_observation_status(bool nav_finish, int command_status);
bool search_far_push_requires_running(bool far_push, int command_status);
bool should_finish_search_action(int command_status);
bool should_replan_after_action(bool has_replan_command);

}  // namespace diff_exec
