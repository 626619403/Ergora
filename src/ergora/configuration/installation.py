"""Prepare and verify the registered training comparator without starting a job."""

import hashlib
import json
from pathlib import Path
from tempfile import TemporaryDirectory

from ergora._paths import DATA_ROOT
from ergora.storage.assets import publish_directory, read_raw, write_atomic_bytes

TRAINING_PROTOCOL = "training-executor-admission"
RESOURCE_DIRECTORY = DATA_ROOT / "training"


def training_descriptor(raw: bytes) -> dict:
    expected = read_raw(RESOURCE_DIRECTORY / "installation.json", 65_536)
    if raw != expected:
        raise ValueError("Unsupported or incomplete training installation descriptor")
    return json.loads(raw)


def validate_installation(installation: Path, *, training: bool = False) -> Path:
    root = installation.expanduser().resolve(strict=True)
    if not root.is_dir():
        raise ValueError("Execution installation must be a directory")
    descriptor = root / "ergora-native-runtime.json"
    if training or descriptor.exists() or descriptor.is_symlink() or (root / "compare_runs.py").exists():
        declared = training_descriptor(read_raw(descriptor, 65_536))
        for comparator in (root / "compare_runs.py", RESOURCE_DIRECTORY / "compare_runs.py"):
            if hashlib.sha256(read_raw(comparator)).hexdigest() != declared["comparator_sha256"]:
                raise ValueError("Training comparator differs from its installation descriptor")
    return root


def prepare_training(directory: Path, *, protocol: str = TRAINING_PROTOCOL) -> dict:
    if protocol != TRAINING_PROTOCOL:
        raise ValueError("Unsupported training installation protocol")
    root = directory.expanduser().absolute()
    root.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".training-", dir=root.parent) as temporary:
        stage = Path(temporary) / "installation"
        stage.mkdir()
        for source, destination in (("compare_runs.py", "compare_runs.py"), ("installation.json", "ergora-native-runtime.json")):
            write_atomic_bytes(stage / destination, read_raw(RESOURCE_DIRECTORY / source), exclusive=True)
        validate_installation(stage, training=True)
        publish_directory(stage, root)
    return {"status": "source_prepared", "protocol": protocol, "installation": str(root),
            "dependencies_installed": False, "runtime_started": False, "execution_authorized": False}
