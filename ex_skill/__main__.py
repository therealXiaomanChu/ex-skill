"""Run from a checkout or point Python at an installed Skill's ex_skill/ directory."""

from pathlib import Path
import sys


def _internal_writer(args):
    """Use the embedded legacy writer when sys.executable is the packaged app."""
    from ex_skill.storage import _directory, _validate_slug
    from ex_skill._legacy import skill_writer

    if len(args) != 3 or args[0] not in ("init", "combine"):
        return 2
    action, root, slug = args
    folder = Path(root)
    _validate_slug(slug, new=True)
    if (not folder.name.startswith(".ex-skill-") or not _directory(folder)
            or not _directory(folder / slug)):
        return 2
    fn = skill_writer.init_skill if action == "init" else skill_writer.combine_skill
    fn(root, slug)
    return 0

if __name__ == "__main__":
    # A global Skill may run from another project. Never chdir to the install path.
    if not __package__ and not getattr(sys, "frozen", False):
        sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    if getattr(sys, "frozen", False) and sys.argv[1:2] == ["--internal-writer"]:
        raise SystemExit(_internal_writer(sys.argv[2:]))
    from ex_skill.cli import main

    raise SystemExit(main())
