# SPDX-License-Identifier: Apache-2.0
"""Published artifacts and sources. Sizes in bytes, SHA-256 over the entire file."""
from pathlib import Path
from typing import NamedTuple


class File(NamedTuple):
    repo: str
    revision: str
    name: str
    size: int
    digest: str

    @property
    def identity(self):
        return self.size, self.digest

    @property
    def url(self):
        return f"https://huggingface.co/{self.repo}/resolve/{self.revision}/{self.name}?download=true"


MIXED = File(
    "RishTheFish/Muse-Glimmer-1.5-30B-Mixed-GGUF",
    "88dbcc1b2504c7263c0081811164541ee70b9d65",
    "Muse-Glimmer-1.5-30B-Mixed.gguf",
    10_740_459_520,
    "e30a30d00f23a8347100167f5938afc1ec1661efe65778c7929ec3f12a6cf119",
)
DRAFT = File(
    "meta-models/Muse-Glimmer-1.5-30B-GGUF",
    "916bf4e6737f6e99751310a7d4c569f21da516aa",
    "dflash-Muse-Glimmer-1.5-30B-INT4-Q4_K.gguf",
    1_883_980_192,
    "f60ab6dee1087d830cea161e8b9aa0190fe4e1dd857a78caa892aa2664f461d2",
)
DEFAULT = Path.home() / "Models" / "Muse"
DONOR_FILES = {
    "ora230": (
        8878685888,
        "e1fc18e10f3280b8fbe304de0b82f09ad3ef8c8aa701224a83525ebd6f2a705c",
    ),
    "ora25": (
        8878685888,
        "4d89510f733a0d9ef08eda22157f7ac7df6e1fdd0c3c3186085c9bb68a6567f8",
    ),
    "ista": (
        10989277440,
        "06ad2611f6118d314d478f52d9b99bc74e58e6185b6f7fe923e3d97ce81f9484",
    ),
    "unsloth": (
        10740580128,
        "e47bd96abd79f277b86a73869b8cdcd29236b8a3a292940aff608cf5ea921339",
    ),
}
