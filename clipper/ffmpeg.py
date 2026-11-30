"""Locate ffmpeg. yt-dlp needs a binary literally named ffmpeg(.exe), so the bundled one is copied to bin/."""
import os
import shutil

_BIN = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "bin")


def _find() -> str:
    exe = os.path.join(_BIN, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    if os.path.exists(exe):
        return exe
    system = shutil.which("ffmpeg")
    if system:
        return system
    import imageio_ffmpeg
    os.makedirs(_BIN, exist_ok=True)
    shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), exe)
    return exe


FFMPEG = _find()
# yt-dlp's partial-download path only searches PATH.
os.environ["PATH"] = os.path.dirname(FFMPEG) + os.pathsep + os.environ.get("PATH", "")
