"""Check the test target in the staged, header-only uav_utils package."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from prepare_navigation import patch_legacy_cmake


class PrepareNavigationTests(unittest.TestCase):
    def test_uav_utils_keeps_gtest_without_linking_a_nonexistent_library(self):
        gtest = "catkin_add_gtest(${PROJECT_NAME}-test src/${PROJECT_NAME}_test.cpp)"
        original = (
            f"{gtest}\n"
            "if(TARGET ${PROJECT_NAME}-test)\n"
            "  target_link_libraries(${PROJECT_NAME}-test ${PROJECT_NAME})\n"
            "endif()\n"
        )
        patched = patch_legacy_cmake("uav_utils", original)
        self.assertEqual(patched, f"if(CATKIN_ENABLE_TESTING)\n  {gtest}\nendif()\n")
        self.assertEqual(patch_legacy_cmake("uav_utils", patched), patched)
        self.assertEqual(patch_legacy_cmake("traj_utils", original), original)
