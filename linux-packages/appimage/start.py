"""Starts the packaged app from the AppImage.

Upstream's packaging/linux/lastbook.py marks the run as packaged (sys.frozen, sys._MEIPASS) so every
packaged-app rule in the engine holds: program files come from this folder only, never from a data folder.
That is all this copy does too, with one difference: the Python packages live in a folder per Python
version (lib-312, lib-313, lib-314), because the wheels Ubuntu builds are tied to Ubuntu's python3 and an
AppImage cannot know which python3 the computer that runs it has. appimage/AppRun has already checked that
one of those folders matches, and that PyGObject, GTK 3 and WebKitGTK 4.1 are there.
"""
import os
import runpy
import sys

ROOT = os.path.dirname(os.path.realpath(__file__))
LIB = os.path.join(ROOT, 'lib-%d%d' % sys.version_info[:2])
if not os.path.isdir(LIB):
    sys.exit('This build of Lastbook has no Python %d.%d packages.' % sys.version_info[:2])

sys.frozen = True
sys._MEIPASS = ROOT
# app/ first: the app's own modules, then the engine, then the packages (upstream's order, and its reason: a
# data folder never supplies code)
sys.path[:0] = [os.path.join(ROOT, 'app'), ROOT, LIB]
runpy.run_path(os.path.join(ROOT, 'app', 'main.py'), run_name='__main__')
