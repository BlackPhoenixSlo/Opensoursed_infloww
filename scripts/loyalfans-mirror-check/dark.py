import runpy
from mocks import SHARED

runpy.run_path(f"{SHARED}/dark.py", run_name="__main__")
