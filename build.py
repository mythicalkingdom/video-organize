"""Build the program as one executable with PyInstaller: dist/VideoOrganize[.exe]."""

import os
import subprocess
import sys

root = os.path.dirname(os.path.abspath(__file__))
os.chdir(root)
sizes = (16, 32, 48, 64, 256)
data = [f"--add-data=icons/video_organize-{n}.png{os.pathsep}icons" for n in sizes]
subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", "--onefile", "--windowed",
                "--name=VideoOrganize", f"--icon={os.path.join(root, 'icons', 'video_organize.ico')}", "--specpath=build",
                *[a.replace("icons/", os.path.join(root, "icons", ""), 1) for a in data],
                "video_organize_gui.py"], check=True)
