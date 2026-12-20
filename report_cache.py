"""Read and atomically replace timestamped local report snapshots."""
import json
import os
import tempfile
from datetime import datetime
from pathlib import Path


def load_entry(path):
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
        if isinstance(data, dict) and isinstance(data.get('value'), dict):
            if datetime.fromisoformat(data['checked_at']).tzinfo is not None:
                return data
    except (OSError, ValueError, KeyError, TypeError):
        pass
    return None


def save_entry(path, entry):
    path.parent.mkdir(parents=True, exist_ok=True)
    out = tempfile.NamedTemporaryFile('w', encoding='utf-8', dir=path.parent, delete=False)
    temp = Path(out.name)
    try:
        with out:
            json.dump(entry, out, ensure_ascii=False, allow_nan=False)
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)
