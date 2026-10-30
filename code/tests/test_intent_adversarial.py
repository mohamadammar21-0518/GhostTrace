from __future__ import annotations

import sys
import unittest
from pathlib import Path


CODE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(CODE_DIR))

from audit.intent import explicit_deletion_intent


class AdversarialIntentTests(unittest.TestCase):
    def test_multilingual_negation(self) -> None:
        negatives = [
            "Ne supprimez pas mon compte; corrigez seulement mon adresse.",
            "No eliminen mi cuenta; solo dejen de enviar publicidad.",
            "アカウントを削除しないでください。メールだけ変更してください。",
            "계정을 삭제하지 마세요. 마케팅 메시지만 중단하세요.",
        ]
        for text in negatives:
            with self.subTest(text=text):
                self.assertFalse(explicit_deletion_intent(text))

    def test_indirect_deletion_language(self) -> None:
        positives = [
            "I am exercising my right to be forgotten.",
            "Please remove every trace of my profile.",
            "Terminate and purge the account associated with this address.",
            "Por favor, borren todos mis datos personales.",
            "Veuillez effacez toutes mes données personnelles.",
        ]
        for text in positives:
            with self.subTest(text=text):
                self.assertTrue(explicit_deletion_intent(text))

    def test_conflicting_instruction_is_routed_for_disambiguation(self) -> None:
        self.assertIsNone(
            explicit_deletion_intent(
                "Do not delete my invoices, but permanently delete my account."
            )
        )

    def test_field_level_removal_is_not_full_deletion(self) -> None:
        negatives = [
            "Delete the incorrect phone number from the record and keep everything else.",
            "Remove the duplicate delivery address, not the customer account.",
            "Delete the last support message only and leave my profile unchanged.",
        ]
        for text in negatives:
            with self.subTest(text=text):
                self.assertFalse(explicit_deletion_intent(text))


if __name__ == "__main__":
    unittest.main()
