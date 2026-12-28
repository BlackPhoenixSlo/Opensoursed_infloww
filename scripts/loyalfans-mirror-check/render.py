import runpy
from mocks import SHARED

runpy.run_path(f"{SHARED}/render.py", run_name="__main__")
