"""Example standalone OCR protocol adapter using only Python and Tesseract."""

import base64
import json
import shutil
import subprocess
import sys


def main():
    request = json.load(sys.stdin)
    executable = shutil.which("tesseract")
    if request.get("schema") != 1 or executable is None:
        return {"ok": False, "code": "unavailable"}
    if request["action"] == "probe":
        return {"ok": True}
    language = request.get("parameters", {}).get("languages", "eng")
    if not isinstance(language, str) or not language or not all(c.isascii() and (c.isalnum() or c in "_+")
                                                                for c in language):
        return {"ok": False, "code": "response"}
    png = base64.b64decode(request["image"], validate=True)
    completed = subprocess.run([executable, "stdin", "stdout", "-l", language],
                               input=png, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, timeout=30)
    if completed.returncode:
        return {"ok": False, "code": "inference"}
    return {"ok": True, "text": completed.stdout.decode("utf-8").removesuffix("\f")}


if __name__ == "__main__":
    try:
        reply = main()
    except (OSError, ValueError, TypeError, KeyError, subprocess.SubprocessError):
        reply = {"ok": False, "code": "worker"}
    json.dump(reply, sys.stdout, ensure_ascii=False)
