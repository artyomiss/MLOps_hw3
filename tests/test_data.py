
import subprocess
import sys


def test_supplied_fixtures_are_valid():
    subprocess.run(
        [sys.executable, "tools/validate_data.py"],
        check=True,
    )
