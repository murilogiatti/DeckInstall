"""Tests for deckinstall i18n locale parity."""

from __future__ import annotations

import json
import re
import unittest
from pathlib import Path


class TestI18nRegressions(unittest.TestCase):
    def test_i18n_keys_and_placeholders_parity(self) -> None:
        locales_dir = Path(__file__).resolve().parent.parent / "src" / "deckinstall" / "locales"
        en = json.loads((locales_dir / "en.json").read_text(encoding="utf-8"))
        pt = json.loads((locales_dir / "pt_BR.json").read_text(encoding="utf-8"))

        self.assertEqual(set(en.keys()), set(pt.keys()))
        placeholder_re = re.compile(r"\{([a-zA-Z0-9_]+)\}")
        for key in sorted(en.keys()):
            en_ph = set(placeholder_re.findall(str(en[key])))
            pt_ph = set(placeholder_re.findall(str(pt[key])))
            self.assertEqual(en_ph, pt_ph, f"Placeholder mismatch for i18n key {key!r}")
