"""Read-only source snapshot captured when the server imports, not at request time."""
from datetime import datetime, timezone
import hashlib
import json
from pathlib import Path


def capture_build_info(root=None):
    root = Path(root) if root is not None else Path(__file__).resolve().parents[1]
    paths = sorted(p for directory in ('backend', 'algorithms') for p in (root / directory).glob('*.py'))
    requirements = root / 'backend/requirements.txt'
    if requirements.exists():
        paths.append(requirements)
    files = {path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest() for path in paths}
    digest = hashlib.sha256(json.dumps(files, sort_keys=True, separators=(',', ':')).encode()).hexdigest()
    return {'format': 'skymind-runtime-source-v1', 'captured_at': datetime.now(timezone.utc).isoformat(),
            'runtime_source_sha256': digest, 'source_files': files,
            'scope': 'Backend/algorithm source snapshot at process import; simulation, no flight certification.'}


if __name__ == '__main__':
    print(json.dumps(capture_build_info(), ensure_ascii=False))
