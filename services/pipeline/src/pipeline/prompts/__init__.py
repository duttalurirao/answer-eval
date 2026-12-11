"""Versioned prompt templates.

Each file `<name>_v<N>.md` has a `---system---` and a `---user---` section, with
`$placeholders` filled by string.Template. A prompt change is a NEW version file,
so model_calls rows always point at the exact text that was used.
"""

import hashlib
from dataclasses import dataclass
from pathlib import Path
from string import Template

PROMPTS_DIR = Path(__file__).parent


@dataclass(frozen=True)
class RenderedPrompt:
    name: str
    version: str
    system: str
    user: str

    @property
    def sha256(self) -> str:
        return hashlib.sha256(f"{self.system}\n---\n{self.user}".encode()).hexdigest()


def render(name: str, version: str, **values: object) -> RenderedPrompt:
    raw = (PROMPTS_DIR / f"{name}_{version}.md").read_text()
    _, rest = raw.split("---system---\n", 1)
    system, user = rest.split("---user---\n", 1)
    # substitute (not safe_substitute): a missing value is a bug, not a blank.
    filled = Template(user).substitute({k: str(v) for k, v in values.items()})
    return RenderedPrompt(name=name, version=version, system=system.strip(), user=filled.strip())
