#!/usr/bin/env python3
"""Stage only the pinned planner/SO3 packages; never mutate source checkouts."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[2]
TARGETS = {
    "ros_tcp_endpoint": [],
    "diff_planner": ["diff_planner_node", "traj_server"],
    "plan_env": ["plan_env"], "path_searching": ["path_searching"],
    "traj_opt": ["traj_opt"], "traj_utils": ["traj_utils"],
    "so3_control": ["SO3Control", "so3_control_nodelet", "control_example"],
    "so3_quadrotor_simulator": ["quadrotor_dynamics", "quadrotor_simulator_so3"],
    "uav_utils": [],
}


def run(*args):
    return subprocess.check_output(args, text=True).strip()


def patch_legacy_cmake(name, text):
    if name == "uav_utils":
        call = "catkin_add_gtest(${PROJECT_NAME}-test src/${PROJECT_NAME}_test.cpp)"
        guarded = "if(CATKIN_ENABLE_TESTING)\n  " + call + "\nendif()"
        if guarded not in text:
            if call not in text:
                raise RuntimeError("Pinned uav_utils gtest declaration changed")
            text = text.replace(call, guarded)
        # The pinned uav_utils package is header-only. Its gtest has no libuav_utils to link.
        text = text.replace(
            "if(TARGET ${PROJECT_NAME}-test)\n"
            "  target_link_libraries(${PROJECT_NAME}-test ${PROJECT_NAME})\n"
            "endif()\n", "")
    return text


def patch_simulation_launch(text):
    # ROS remapping is not recursive: a group remap of the destination of an
    # inner remap does not redirect the planner's subscription. Bind it directly.
    declaration = '<arg name="cloud_topic_full" default="/drone_$(arg drone_id)_$(arg cloud_topic)"/>'
    if declaration in text:
        return text
    anchor = '<arg name="drone_id"/>'
    mapping = '<remap from="~grid_map/cloud" to="/drone_$(arg drone_id)_$(arg cloud_topic)"/>'
    if anchor not in text or mapping not in text:
        raise RuntimeError('Pinned planner cloud launch declaration changed')
    return text.replace(anchor, anchor+'\n    '+declaration).replace(
        mapping, '<remap from="~grid_map/cloud" to="$(arg cloud_topic_full)"/>')



def patch_traj_server_initial_yaw(text):
    replacement='nh.param("initial_yaw", last_yaw_, 0.0);'
    if replacement in text:return text
    original='last_yaw_ = 0.0;'
    if text.count(original)!=1:raise RuntimeError('Pinned traj_server yaw initialization changed')
    return text.replace(original,replacement)


def patch_endpoint_publish(text):
    # Connector registers publishers once on connect and again from its queued
    # commands. Unregister/recreate can strand an in-flight TCPROS handshake.
    marker = "# Diff-Exec: repeated identical registrations preserve TCPROS links."
    if marker in text:return text
    anchor = "        old_node = self.tcp_server.publishers_table.get(topic)\n"
    if text.count(anchor)!=1:raise RuntimeError('Pinned Endpoint publisher registration changed')
    replacement = anchor + '''        # Diff-Exec: repeated identical registrations preserve TCPROS links.
        registration = (message_class, queue_size, latch)
        if old_node is not None and getattr(old_node, "_diff_exec_registration", None) == registration:
            return
'''
    creation = "        new_publisher = RosPublisher(topic, message_class, queue_size=queue_size, latch=latch)"
    if text.count(creation)!=1:raise RuntimeError('Pinned Endpoint publisher creation changed')
    return text.replace(anchor,replacement).replace(creation,creation+'\n        new_publisher._diff_exec_registration = registration')


def stage(source_root, output):
    lock = json.loads((ROOT / "simulation/dependencies.json").read_text())
    if output.exists():
        raise RuntimeError(f"Output already exists: {output}; select a new --output or remove it explicitly")
    output.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        work = Path(tmp)
        packages = work / "packages"
        packages.mkdir()
        for key, spec in lock.items():
            if source_root and "local_path" in spec:
                checkout = source_root / spec["local_path"]
                if run("git", "-C", str(checkout), "rev-parse", "HEAD") != spec["revision"]:
                    raise RuntimeError(f"{checkout}: revision differs from dependencies.json")
                if run("git", "-C", str(checkout), "status", "--porcelain"):
                    raise RuntimeError(f"{checkout}: uncommitted changes; refusing an unversioned snapshot")
            else:
                checkout = work / key
                subprocess.run(["git", "clone", "--no-checkout", spec["url"], str(checkout)], check=True)
                subprocess.run(["git", "-C", str(checkout), "checkout", "--detach", spec["revision"]], check=True)
            for rel in spec["packages"]:
                src = checkout / rel
                name = ET.parse(src / "package.xml").getroot().findtext("name")
                dest = packages / name
                shutil.copytree(src, dest, ignore=shutil.ignore_patterns(".git", "build", "devel"))
                if name == "ros_tcp_endpoint":
                    server = dest / "src/ros_tcp_endpoint/server.py"
                    server.write_text(patch_endpoint_publish(server.read_text()))
                if name == "diff_planner":
                    launch = dest / "launch/include/advanced_param_sim.xml"
                    launch.write_text(patch_simulation_launch(launch.read_text()))
                    server = dest / "src/traj_server.cpp"
                    server.write_text(patch_traj_server_initial_yaw(server.read_text()))
                # Legacy package.xml files mention a commented-out, nonexistent cmake_utils dependency.
                manifest = ET.parse(dest / "package.xml")
                for child in list(manifest.getroot()):
                    if (child.text or "").strip() == "cmake_utils":
                        manifest.getroot().remove(child)
                manifest.write(dest / "package.xml", encoding="unicode")
                cmake = dest / "CMakeLists.txt"
                cmake.write_text(patch_legacy_cmake(name, cmake.read_text()))
                with cmake.open("a") as f:
                    f.write("\n# Install rules for the community simulation runtime.\n")
                    f.write("include_directories(${EIGEN3_INCLUDE_DIRS})\n")
                    if name == "ros_tcp_endpoint":
                        f.write("catkin_install_python(PROGRAMS src/ros_tcp_endpoint/default_server_endpoint.py DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION})\n")
                    for target in TARGETS[name]:
                        f.write(f"add_dependencies({target} ${{${{PROJECT_NAME}}_EXPORTED_TARGETS}} ${{catkin_EXPORTED_TARGETS}})\n")
                    if TARGETS[name]:
                        f.write("install(TARGETS " + " ".join(TARGETS[name]) +
                                " RUNTIME DESTINATION ${CATKIN_PACKAGE_BIN_DESTINATION}"
                                " LIBRARY DESTINATION ${CATKIN_PACKAGE_LIB_DESTINATION}"
                                " ARCHIVE DESTINATION ${CATKIN_PACKAGE_LIB_DESTINATION})\n")
                    for folder in ["include", "launch", "config"]:
                        if (dest / folder).is_dir():
                            target = "${CATKIN_GLOBAL_INCLUDE_DESTINATION}" if folder == "include" else "${CATKIN_PACKAGE_SHARE_DESTINATION}"
                            f.write(f"install(DIRECTORY {folder}/ DESTINATION {target}" +
                                    (f"/{folder}" if folder != "include" else "") + ")\n")
                    if (dest / "nodelet_plugin.xml").exists():
                        f.write("install(FILES nodelet_plugin.xml DESTINATION ${CATKIN_PACKAGE_SHARE_DESTINATION})\n")
        # Changes remain in this generated copy, not in Diff-Navigation.
        env = packages / "plan_env/CMakeLists.txt"
        with env.open("a") as f:
            f.write("\ntarget_link_libraries(plan_env ${OpenCV_LIBRARIES})\n")
        shutil.copy(ROOT / "simulation/dependencies.json", packages / "dependencies.json")
        hashes = {str(p.relative_to(packages)): hashlib.sha256(p.read_bytes()).hexdigest()
                  for p in sorted(packages.rglob("*")) if p.is_file()}
        (packages / "SHA256SUMS.json").write_text(json.dumps(hashes, indent=2) + "\n")
        packages.rename(output)
    print(f"Prepared {len(TARGETS)} pinned ROS packages in {output}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, help="Existing clean Diff-Navigation checkout; otherwise fetch pinned repositories")
    parser.add_argument("--output", type=Path, default=ROOT / ".simulation/deps")
    args = parser.parse_args()
    stage(args.source.resolve() if args.source else None, args.output.resolve())
