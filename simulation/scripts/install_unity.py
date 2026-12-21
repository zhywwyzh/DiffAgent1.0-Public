#!/usr/bin/env python3
"""Copy the community integration into its own Assets folder; do not save scenes."""
import argparse
import shutil
from pathlib import Path


RUNTIME_FILES = ("DiffVlnMeshBridge.cs", "DiffVlnSensors.cs", "DiffVlnSurfaces.cs",
                 "DiffVlnBakedLighting.cs", "Editor/DiffVlnBake.cs", "DiffVlnDetails.cs",
                 "Editor/DiffVlnDetailImporter.cs", "Resources/DiffVlnFoliage.shader",
                 "Resources/DiffVlnCabinet.shader", "Resources/DiffVlnPane.shader",
                 "Resources/DiffVlnCamera.shader", "Resources/DiffVlnSurface.shader")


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
    src = Path(__file__).resolve().parents[1] / "unity/Assets/DiffVlnSimulation"
    dest = project / "Assets/DiffVlnSimulation"
    if args.update_sensors:
        import tempfile
        if (project/"Temp/UnityLockfile").exists():
            raise SystemExit("Close the Editor or use an independent project copy before updating")
        if not (dest/"DiffVlnMeshBridge.cs").is_file():
            raise SystemExit("Existing Diff-VLN integration required")
        backup = Path(tempfile.mkdtemp(prefix="sensor-backup-", dir=project))
        # Preserve existing Unity .meta GUIDs, including the park prefab's script reference.
        for name in (*RUNTIME_FILES, "Resources/DiffVlnDepth.shader", "DiffVlnSceneCatalog.cs",
                     "DiffVlnTimberLighting.cs", "DiffVlnParkPeople.cs",
                     "Editor/DiffVlnIntegration.cs", "Editor/DiffVlnScenes.cs",
                     "Editor/DiffVlnTimberHousePolish.cs"):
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
    print(f"Installed {dest}; open Editor, then use Diff-VLN > Open Office or Open Neighborhood")


if __name__ == "__main__":
    main()
