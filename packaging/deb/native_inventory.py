"""List the actual private-runtime ELF files and their dynamic dependencies."""

import re
import subprocess
import sys
from pathlib import Path


root = Path(sys.argv[1])
print("path\tsoname\tdt_needed\trpath")
for path in sorted(root.rglob("*")):
    if not path.is_file():
        continue
    with path.open("rb") as stream:
        if stream.read(4) != b"\x7fELF":
            continue
    result = subprocess.run(["readelf", "--wide", "-d", str(path)], check=True,
                            capture_output=True, text=True)
    fields = re.findall(r"\((NEEDED|SONAME|RUNPATH|RPATH)\).*?\[([^\]]+)\]", result.stdout)
    tags = [",".join(value for name, value in fields if name in keys)
            for keys in (("SONAME",), ("NEEDED",), ("RUNPATH", "RPATH"))]
    print(path.relative_to(root), *tags, sep="\t")
