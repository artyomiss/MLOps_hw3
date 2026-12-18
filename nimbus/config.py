
from pathlib import Path
from copy import deepcopy
import yaml
from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parents[1]

load_dotenv(ROOT / ".env")

def load_yaml(path: Path) -> dict:
    with path.open("r", encoding="utf-8") as file:
        return yaml.safe_load(file) or {}


def get_config(preset: str = "baseline") -> dict:
    if preset not in {"baseline", "candidate"}:
        raise ValueError(f"Unknown configuration preset: {preset}")

    config = load_yaml(ROOT / "conf" / "config.yaml")
    override = load_yaml(ROOT / "conf" / "preset" / f"{preset}.yaml")

    result = deepcopy(config)
    for section, values in override.items():
        result.setdefault(section, {}).update(values)

    result["preset"] = preset
    return result
