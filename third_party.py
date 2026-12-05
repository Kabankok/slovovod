"""Copy notices from the same Python environment that built the portable app."""
from importlib.metadata import distribution
from pathlib import Path
import shutil
import sys

from packaging.requirements import Requirement

root = Path(sys.argv[1])
root.mkdir(parents=True, exist_ok=True)
queue = Path("requirements.txt").read_text(encoding="ascii").splitlines()
done = set()
index = ["# Runtime and build components"]
while queue:
    item = Requirement(queue.pop())
    if item.marker is not None and not item.marker.evaluate():
        continue
    package = distribution(item.name)
    name = package.metadata["Name"]
    if name.casefold() in done:
        continue
    done.add(name.casefold())
    queue.extend(package.requires or ())
    index.append(f"- {name} {package.version} — https://pypi.org/project/{name}/{package.version}/")
    for entry in package.files or ():
        origin = package.locate_file(entry)
        is_notice = entry.parts[0].endswith(".dist-info") and ("licenses" in entry.parts or entry.name.lower().startswith(("license", "copying", "notice", "copyright")))
        if is_notice and origin.is_file():
            target = root / name / (Path(*entry.parts[1:]) if len(entry.parts) > 1 else entry.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(origin, target)
python_notice = Path(sys.base_prefix) / "LICENSE.txt"
if python_notice.is_file():
    shutil.copyfile(python_notice, root / "Python-and-Tk-LICENSE.txt")
(root / "package-versions.md").write_text("\n".join(index) + "\n", encoding="utf-8")
