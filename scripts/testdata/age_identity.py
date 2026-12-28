"""Create disposable identities matching the CI trace and checkpoint format."""

import subprocess
from pathlib import Path


def generate_x25519_identity(path: Path) -> str:
    # age 1.4 changed the default. Earlier releases may not know the -pq flag.
    help_text = subprocess.run(
        ["age-keygen", "--help"], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    ).stdout
    flags = ["-pq=false"] if "-pq=false" in help_text else []
    subprocess.run(["age-keygen", *flags, "-o", str(path)], check=True, capture_output=True)
    return subprocess.check_output(["age-keygen", "-y", str(path)], text=True).strip()
