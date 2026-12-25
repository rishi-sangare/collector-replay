from dataclasses import dataclass
from datetime import date
from functools import lru_cache
from pathlib import Path

import yaml

DATA = Path(__file__).resolve().parent.parent / "data" / "accounts.yaml"


@dataclass(frozen=True)
class Account:
    id: str
    first_name: str
    last_name: str
    dob: date
    balance: float
    product: str
    last4: str
    days_overdue: int

    @property
    def full_name(self) -> str:
        return f"{self.first_name} {self.last_name}"


@lru_cache
def all_accounts() -> dict[str, Account]:
    raw = yaml.safe_load(DATA.read_text())
    return {k: Account(id=k, **v) for k, v in raw.items()}


def get_account(account_id: str) -> Account:
    return all_accounts()[account_id]
