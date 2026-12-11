from __future__ import annotations

import re


def normalize_text(text: str) -> str:
    text = (text or "").replace("\ufeff", "")
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    # normalize dashes
    text = text.replace("–", "-").replace("—", "-").replace("→", "->")
    # normalize weird spaces
    text = text.replace("\u00a0", " ")
    # collapse excessive blank lines
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def clean_line(line: str) -> str:
    line = line.strip()
    # remove markdown bullets / numbering prefix for field detection (keep original elsewhere when needed)
    line = re.sub(r"^\s*[-*•]+\s*", "", line)
    line = re.sub(r"^\s*\d+[.)]\s*", "", line)
    line = line.strip()
    return line


def strip_markdown(text: str) -> str:
    text = re.sub(r"\*\*(.+?)\*\*", r"\1", text)
    text = re.sub(r"__(.+?)__", r"\1", text)
    text = re.sub(r"`(.+?)`", r"\1", text)
    text = re.sub(r"^#{1,6}\s*", "", text, flags=re.MULTILINE)
    return text.strip()
