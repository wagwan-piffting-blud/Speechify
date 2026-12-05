"""Launch the Speechify Visualizer. Run from the project root."""
import os
import sys

# Ensure project root is on the path: this file's folder when a copy sits at the root (as on the server), its parent
# when it is run from viz/ (python viz/run_viz.py)
here = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.dirname(here) if os.path.basename(here) == "viz" else here)

from viz.app import main as app

if __name__ == '__main__':
    app()
