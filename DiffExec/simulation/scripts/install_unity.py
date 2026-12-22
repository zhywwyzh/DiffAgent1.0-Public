#!/usr/bin/env python3
"""Copy the community integration into its own Assets folder; do not save scenes."""
import argparse
import shutil
from pathlib import Path


RUNTIME_FILES = ("DiffExecMeshBridge.cs", "DiffExecSensors.cs", "DiffExecSurfaces.cs",
                 "DiffExecBakedLighting.cs", "Editor/DiffExecBake.cs", "DiffExecDetails.cs",
                 "Editor/DiffExecDetailImporter.cs", "Resources/DiffExecFoliage.shader",
                 "Resources/DiffExecCabinet.shader", "Resources/DiffExecPane.shader",
                 "Resources/DiffExecCamera.shader", "Resources/DiffExecSurface.shader")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, required=True)
    parser.add_argument("--update-sensors", action="store_true",
                        help="Update the simulation bridge, camera and lighting tools in a closed project, with backup")
    args = parser.parse_args()
    project = args.project.resolve()
    for scene in ["MainScene", "Office", "Neighborhood"]:
        if not (project / f"Assets/Scenes/{scene}.unity").is_file():
            raise SystemExit(f"Missing scene {scene} in {project}")
    src = Path(__file__).resolve().parents[1] / "unity/Assets/DiffExecSimulation"
    dest = project / "Assets/DiffExecSimulation"
    if args.update_sensors:
        import tempfile
        if (project/"Temp/UnityLockfile").exists():
            raise SystemExit("Close the Editor or use an independent project copy before updating")
        if not (dest/"DiffExecMeshBridge.cs").is_file():
            raise SystemExit("Existing Diff-Exec integration required")
        backup = Path(tempfile.mkdtemp(prefix="sensor-backup-", dir=project))
        # Preserve existing Unity .meta GUIDs, including the park prefab's script reference.
        for name in (*RUNTIME_FILES, "Resources/DiffExecDepth.shader", "DiffExecSceneCatalog.cs",
                     "DiffExecTimberLighting.cs", "DiffExecParkPeople.cs",
                     "Editor/DiffExecIntegration.cs", "Editor/DiffExecScenes.cs",
                     "Editor/DiffExecTimberHousePolish.cs"):
            target = dest/name
            if target.exists():
                (backup/name).parent.mkdir(parents=True,exist_ok=True)
                shutil.copy2(target,backup/name)
            target.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(src/name,target)
        print(f"Updated {dest}. Previous files in {backup}")
        return
    if dest.exists():
        raise SystemExit(f"{dest} exists; review changes before replacing it")
    shutil.copytree(src, dest)
    print(f"Installed {dest}; open Editor, then use Diff-Exec > Open Office or Open Neighborhood")


if __name__ == "__main__":
    main()
