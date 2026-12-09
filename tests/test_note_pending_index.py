import unittest

from audit_core.facts import FactCollection
from audit_core.organizer.fact_book import FactBook
from audit_core.organizer.note_pending_index import (
    build_note_heading_reference_index,
    build_note_pending_index,
    heading_exists,
    pending_note_details,
)


def _book(*, pending_items=(), identity_records=()):
    return FactBook(FactCollection([], diagnostics={
        "note_fact_producer": {
            "pending_items": list(pending_items),
            "identity_records": list(identity_records),
        },
    }))


class NotePendingIndexTests(unittest.TestCase):
    def test_pending_lookup_uses_scope_wildcards_in_stable_order(self):
        exact = {
            "evidence": {"note_identity": {
                "chapter_scope": "merged",
                "explicit_reference": "12",
                "child_reference": "1",
            }},
            "reasons": ["unit_unbound"],
        }
        wildcard = {
            "evidence": {"note_identity": {
                "chapter_scope": "*",
                "explicit_reference": "12",
                "child_reference": "1",
            }},
            "reasons": ["currency_unbound"],
        }
        unknown = {
            "evidence": {"note_identity": {
                "chapter_scope": "unknown",
                "explicit_reference": "12",
                "child_reference": "1",
            }},
            "reasons": ["period_unbound"],
        }
        pending = build_note_pending_index(_book(
            pending_items=(exact, wildcard, unknown),
        ))

        details = pending_note_details(pending, "merged", "12", "1")

        self.assertEqual([exact, wildcard, unknown], details)

    def test_heading_reference_index_supports_scope_and_global_lookup(self):
        book = _book(identity_records=(
            {
                "chapter_scope": "unknown",
                "explicit_reference": "12",
                "child_reference": "1",
                "sequence_reference": "12",
            },
        ))
        headings = build_note_heading_reference_index(book)

        self.assertTrue(heading_exists(headings, "merged", "12", "12(1)"))
        self.assertFalse(heading_exists(headings, "merged", "13"))


if __name__ == "__main__":
    unittest.main()
