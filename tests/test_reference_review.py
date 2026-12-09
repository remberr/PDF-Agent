import copy
import json
import unittest
from pathlib import Path

from evaluation.real_pdf import validate_real_cases


class ReferenceReviewTests(unittest.TestCase):
    def setUp(self):
        self.case = copy.deepcopy(json.loads(Path('evaluation/real_pdf_cases.json').read_text(encoding='utf-8'))[0])

    def validate(self):
        validate_real_cases([self.case], self.case['pdf_files'])

    def test_unreviewed_flags_cannot_claim_human_truth(self):
        for status, flag in [('human_verified', False), ('pending_human_review', True),
                             ('human_verified', 'true')]:
            self.case['annotation'].update(status=status, human_verified=flag)
            with self.subTest(status=status, flag=flag), self.assertRaises(ValueError):
                self.validate()

    def test_human_confirmation_requires_reviewer_date_and_basis(self):
        self.case['annotation'].update(status='human_verified', human_verified=True)
        with self.assertRaises(ValueError):
            self.validate()
        self.case['annotation'].update(reviewed_by='project owner', reviewed_on='2026-12-09',
                                       review_basis='Reviewed facts, physical pages and evidence limits.')
        self.validate()
        self.case['annotation']['reviewed_on'] = '2026-99-99'
        with self.assertRaises(ValueError):
            self.validate()

    def test_assistant_evidence_review_preserves_provisional_status(self):
        self.case['annotation']['evidence_review'] = {
            'reviewer_type': 'assistant', 'reviewed_on': '2026-12-09',
            'basis': 'SHA-256, physical pages, quotations and evidence limitations checked.'}
        self.validate()
        self.assertFalse(self.case['annotation']['human_verified'])
        self.assertEqual(self.case['annotation']['status'], 'pending_human_review')

    def test_empty_reference_set_cannot_be_reported_as_verified(self):
        with self.assertRaises(ValueError):
            validate_real_cases([], self.case['pdf_files'])
