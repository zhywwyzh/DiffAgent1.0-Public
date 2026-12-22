#pragma once

#include "diff_exec/algorithms/geometry.hpp"
#include "diff_exec/types/parsed_command.hpp"

#include <cstddef>
#include <optional>
#include <string>
#include <type_traits>
#include <utility>
#include <vector>

namespace diff_exec::ros1 {

class ObjectKey final {
 public:
  static ObjectKey fromName(const std::string& name);

  bool operator==(const ObjectKey& other) const {
    return value_ == other.value_;
  }

 private:
  explicit ObjectKey(std::string value) : value_(std::move(value)) {}

  std::string value_;
};

// The VLN FSM serializes history changes with its command and generation updates.
// Records are append-only so an action's ID survives vector reallocations.
class ReturnHistory final {
 public:
  class RecordId final {
    friend class ReturnHistory;
    explicit RecordId(std::size_t index) : index_(index) {}

    std::size_t index_;
  };

  class RecordSpec final {
    friend class ReturnHistory;
    explicit RecordSpec(const ParsedCommand& command)
        : object_key_(ObjectKey::fromName(command.object_name)),
          previous_return_(command.kind == CommandKind::Return &&
                           command.return_target == "previous"),
          exclude_from_previous_(previous_return_ || command.name == "return-previous-location") {}

    ObjectKey object_key_;
    // The command kind controls cursor reset. The historical task label also
    // excludes a record from traversal, even if supplied as the command name.
    bool previous_return_;
    bool exclude_from_previous_;
  };

  struct Match {
    Pose6 pose;
    std::optional<Pose6> object_pose;
  };

  ReturnHistory() = default;
  ReturnHistory(const ReturnHistory&) = delete;
  ReturnHistory& operator=(const ReturnHistory&) = delete;

  static RecordSpec prepare(const ParsedCommand& command) {
    return RecordSpec(command);
  }

  void onPlanAccepted() { previous_cursor_.reset(); }
  void onEmergencyStop() { previous_cursor_.reset(); }
  void resetCurrentCommand() { current_.reset(); }

  void append(RecordSpec spec, const Pose6& target,
              const std::optional<Pose6>& object_pose, int generation) {
    records_.push_back({std::move(spec.object_key_), target, object_pose,
                        generation, spec.exclude_from_previous_});
    current_ = RecordId{records_.size() - 1};
    if (!spec.previous_return_) previous_cursor_.reset();
  }

  std::optional<RecordId> currentId() const { return current_; }

  void complete(std::optional<RecordId> explicit_id, const Pose6& reached, int generation) {
    const auto id = explicit_id ? explicit_id : current_;
    if (id && id->index_ < records_.size() &&
        records_[id->index_].generation == generation) {
      auto& record = records_[id->index_];
      record.pose = reached;
      record.completed = true;
    }
  }

  std::optional<Pose6> takePrevious() {
    // Search [0, end). Only the first lookup skips the latest eligible record.
    std::size_t end = previous_cursor_ ? previous_cursor_->index_ : records_.size();
    bool skip_latest = !previous_cursor_;
    while (end != 0) {
      const std::size_t index = --end;
      const auto& record = records_[index];
      if (!record.completed || record.exclude_from_previous) continue;
      if (skip_latest) {
        skip_latest = false;
        continue;
      }
      previous_cursor_ = RecordId{index};
      return record.pose;
    }
    previous_cursor_.reset();
    return std::nullopt;
  }

  std::optional<Match> latestObject(const RecordSpec& spec) const {
    for (auto it = records_.rbegin(); it != records_.rend(); ++it) {
      if (it->completed && it->object_key == spec.object_key_) {
        return Match{it->pose, it->object_pose};
      }
    }
    return std::nullopt;
  }

 private:
  struct Record {
    ObjectKey object_key;
    Pose6 pose;
    std::optional<Pose6> object_pose;
    int generation;
    bool exclude_from_previous;
    bool completed = false;
  };

  std::vector<Record> records_;
  std::optional<RecordId> current_;
  std::optional<RecordId> previous_cursor_;
};

static_assert(!std::is_constructible_v<ReturnHistory::RecordId, std::size_t>);
static_assert(!std::is_convertible_v<std::string, ObjectKey>);

}  // namespace diff_exec::ros1
