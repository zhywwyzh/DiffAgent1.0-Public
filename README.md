# DiffAgent1.0-Public

本仓库通过 `git subtree`（`--squash`）整合以下两个子仓库，拉取本仓库即可获得全部代码，无需单独的子仓库权限：

| 目录 | 来源仓库 | 跟踪分支 |
| --- | --- | --- |
| `DiffPaw/` | `https://github.com/zhywwyzh/DiffPaw.git` | `main` |
| `DiffExec/` | `https://github.com/zhywwyzh/DiffExec.git` | `open-diff-exec-open-planner` |

## 常用同步命令（需要对应子仓库权限）

首次克隆本仓库后，如需同步子仓库更新，先添加 remote：

```bash
git remote add diffpaw https://github.com/zhywwyzh/DiffPaw.git
git remote add vla-diff https://github.com/zhywwyzh/DiffExec.git
```

从子仓库拉取更新：

```bash
git subtree pull --prefix=DiffPaw diffpaw main --squash
git subtree pull --prefix=DiffExec vla-diff open-diff-exec-open-planner --squash
```

如需将本仓库中对应目录的改动推回子仓库：

```bash
git subtree push --prefix=DiffPaw diffpaw main
git subtree push --prefix=DiffExec vla-diff open-diff-exec-open-planner
```
