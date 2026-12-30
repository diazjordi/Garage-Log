"""Make/model suggestions: a bundled starter list, optionally extended by DATA_DIR/catalog.json."""
import json
from pathlib import Path

from . import db

BUNDLED = Path(__file__).with_name("catalog.json")


def load_catalog(data_dir=None):
    """Return {category: {make: [models]}}. A user file merges in; bad files are ignored."""
    cat = json.loads(BUNDLED.read_text(encoding="utf-8"))
    extra = Path(data_dir or db.DATA_DIR) / "catalog.json"
    if not extra.is_file():
        return cat
    try:
        user = json.loads(extra.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return cat
    if not isinstance(user, dict):
        return cat
    for category, makes in user.items():
        if category not in cat or not isinstance(makes, dict):
            continue
        for make, models in makes.items():
            if isinstance(models, list):
                merged = set(cat[category].get(make, [])) | {str(m) for m in models}
                cat[category][make] = sorted(merged, key=str.lower)
    return dict(cat)
