"""Resolve explicit user references and capture Windows clipboard images."""

import os
import re
import subprocess
import time
from itertools import islice
from pathlib import Path
from stat import S_ISREG

from core.security import FileScope


_REFERENCE = re.compile(r'(?<!\S)(?:/clip(?=\s|$)|@"([^"\r\n]+)"|@(?!@)([^\s"]+))')
_IMAGES = {".png", ".jpg", ".jpeg", ".webp"}
_CLIP = """
$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Windows.Forms
$image = [Windows.Forms.Clipboard]::GetImage()
if ($null -eq $image) { throw 'The Windows clipboard does not contain an image' }
try { $image.Save($env:GRAFT_CLIP_PATH, [Drawing.Imaging.ImageFormat]::Png) }
finally { $image.Dispose() }
"""


def capture_clip(project_dir):
    path = (Path(project_dir) / ".graft" / "logs" / f"clip_{time.time_ns()}.png").resolve()
    path.parent.mkdir(parents=True, exist_ok=True)
    result = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-STA", "-Command", _CLIP],
                            env={**os.environ, "GRAFT_CLIP_PATH": str(path)}, capture_output=True,
                            encoding="utf-8", errors="replace", timeout=10)
    if result.returncode or not path.is_file():
        path.unlink(missing_ok=True)
        raise ValueError(result.stderr.strip() or "Could not capture a clipboard image")
    return path


def resolve_references(project_dir, request):
    images, notes = [], []
    scope = FileScope(project_dir)

    def substitute(match):
        if match[0] == "/clip":
            images.append(capture_clip(project_dir))
            return ""
        reference = match[1] or match[2].rstrip(",.;)")
        if not reference:
            return match[0]
        path = scope.resolve(reference, "READ")
        if not S_ISREG(path.stat().st_mode):
            raise ValueError(f"Attachment is not a file: {reference}")
        if path.suffix.casefold() in _IMAGES:
            images.append(path)
        else:
            with path.open(encoding="utf-8") as source:
                content = "".join(islice(source, 200))
                if source.read(1):
                    content += "\n[Excerpt limited to 200 lines]"
            notes.append(f"## Referenced file: {reference}\n\n{content}")
        return ""

    text = _REFERENCE.sub(substitute, request).strip()
    if notes:
        text += "\n\n" + "\n\n".join(notes)
    return text, list(dict.fromkeys(images))
