from dataclasses import dataclass, field
from pathlib import Path

import yaml

FILE = Path(__file__).resolve().parent / "callers.yaml"


@dataclass
class Caller:
    id: str
    account: str
    voice: str
    replies: dict[str, list]
    expect: dict
    barge_in: dict | None = None

    def all_lines(self) -> list[str]:
        out = []
        for items in self.replies.values():
            for it in items:
                if isinstance(it, str):
                    out.append(it)
                elif isinstance(it, dict) and "say" in it:
                    out.extend(it["say"])
        if self.barge_in:
            out.append(self.barge_in["say"])
        return out


def load_callers(path: Path = FILE) -> list[Caller]:
    return [Caller(**c) for c in yaml.safe_load(path.read_text())]
