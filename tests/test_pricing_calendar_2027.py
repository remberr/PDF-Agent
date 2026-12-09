import json
import os
import unittest
from datetime import datetime, timedelta, date
from pathlib import Path
from unittest.mock import patch

from utils.pricing import BEIJING, get_model_pricing


class Pricing2027Tests(unittest.TestCase):
    def setUp(self):
        self.environment = patch.dict(os.environ, {}, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def test_regular_weekday_and_beijing_boundaries(self):
        for hour, minute, tier in [(8, 59, 'off_peak'), (9, 0, 'peak'),
                                   (11, 59, 'peak'), (12, 0, 'off_peak'),
                                   (14, 0, 'peak'), (17, 59, 'peak'), (18, 0, 'off_peak')]:
            with self.subTest(hour=hour, minute=minute):
                at = datetime(2027, 1, 4, hour, minute, tzinfo=BEIJING)
                self.assertEqual(get_model_pricing('deepseek-flash', at)['tier'], tier)

    def test_every_official_holiday_date_is_off_peak_in_both_currencies(self):
        breaks = [('2027-01-01', '2027-01-03'), ('2027-02-05', '2027-02-13'),
                  ('2027-04-03', '2027-04-05'), ('2027-05-01', '2027-05-05'),
                  ('2027-06-09', '2027-06-09'), ('2027-09-15', '2027-09-15'),
                  ('2027-10-01', '2027-10-07')]
        for start, end in breaks:
            current = date.fromisoformat(start)
            while current <= date.fromisoformat(end):
                for currency in ('USD', 'CNY'):
                    with self.subTest(day=current, currency=currency):
                        at = datetime.combine(current, datetime.min.time(), tzinfo=BEIJING).replace(hour=10)
                        self.assertEqual(get_model_pricing('deepseek-flash', at, currency)['tier'], 'off_peak')
                current += timedelta(days=1)

    def test_makeup_weekends_remain_off_peak_under_provider_rule(self):
        for month, day in [(1, 31), (2, 14), (5, 8), (9, 26), (10, 9)]:
            self.assertEqual(get_model_pricing('deepseek-flash', datetime(2027, month, day, 10, tzinfo=BEIJING))['tier'], 'off_peak')

    def test_new_calendar_has_traceable_source_and_makeup_days(self):
        calendar = json.loads(Path('utils/china_holidays.json').read_text(encoding='utf-8'))['years']['2027']
        self.assertEqual(calendar['notice'], '国办发明电〔2026〕10号')
        self.assertEqual(calendar['verified_on'], '2026-12-09')
        self.assertIn('gov.cn', calendar['mirror'])
        self.assertEqual(len(calendar['makeup_workdays']), 5)

    def test_retired_names_unavailable_and_supported_compatibility_aliases_preserved(self):
        at = datetime(2027, 1, 4, 10, tzinfo=BEIJING)
        for name in ('deepseek-chat', 'deepseek-reasoner'):
            self.assertFalse(get_model_pricing(name, at)['available'])
        for name in ('deepseek-v4-flash', 'deepseek-v4-flash-vision-exp'):
            self.assertEqual(get_model_pricing(name, at), get_model_pricing('deepseek-flash', at))
