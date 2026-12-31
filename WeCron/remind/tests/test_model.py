# coding: utf-8

import datetime
from datetime import timedelta
from io import StringIO
from unittest import mock

from django.core.management import call_command
from django.test import TestCase
from django.utils import timezone
from remind.models import Remind
from remind.models.remind import notify_jitter
from remind.schedule import ScheduleRule
from remind.models.scheduler import RemindScheduler
from wechat_user.models import WechatUser


class RemindModelTestCase(TestCase):

    def setUp(self):
        u = WechatUser(openid='miao', nickname='miaomiao', subscribe=True, last_message_time=timezone.now())
        u.save()

    def test_add_add_participant(self):
        WechatUser(openid='abc', nickname='abcabc', subscribe=True).save()
        r = Remind(time=timezone.now(), owner_id='miao', event='吃饭', desc='吃饭饭')
        r.save()
        r.add_participant('abc')
        r.add_participant('abc')

        self.assertEqual(r.participants, ['abc'])

    def test_notify_time_update(self):
        n = timezone.now()
        r = Remind(time=n, owner_id='miao', event='吃饭', desc='吃饭饭')
        r.save()
        self.assertEqual(r.notify_time, n + notify_jitter(r.time, r.pk))
        r.defer = -10
        r.save()
        self.assertEqual(r.notify_time, n - timedelta(minutes=10) + notify_jitter(r.time, r.pk))
        self.assertEqual(r.nature_time_defer(), '提前 10 分钟')

    def test_reschedule(self):
        n = timezone.now() - timedelta(minutes=10)
        local = timezone.localtime(n)
        rule = ScheduleRule('solar', 1, 'day', clock=local.time().isoformat(), anchor=local.date())
        r = Remind(time=n, owner_id='miao', event='吃饭', desc='吃饭饭', rule=rule.to_dict(), defer=-60)
        r.save()
        self.assertEqual(r.notify_time, n - timedelta(minutes=60) + timedelta(days=1) + notify_jitter(r.time, r.pk))

    def test_reschedule_monthly_edge_case(self):
        initial_time = datetime.datetime(2024, 1, 30, 10, 0, tzinfo=timezone.get_default_timezone())
        rule = ScheduleRule('solar', 1, 'month', {'day': 30}, '10:00:00', 0, initial_time.date())
        r = Remind(
            time=initial_time,
            owner_id='miao',
            event='月底提醒',
            rule=rule.to_dict()
        )
        jitter = notify_jitter(r.time, r.pk)
        self.assertTrue(r.reschedule(initial_time + jitter))
        self.assertEqual(r.notify_time, datetime.datetime(2024, 2, 29, 10, 0, tzinfo=timezone.get_default_timezone()) + jitter)
        # next reschedule should correct to 30
        self.assertTrue(r.reschedule(r.notify_time))
        self.assertEqual(r.notify_time, datetime.datetime(2024, 3, 30, 10, 0, tzinfo=timezone.get_default_timezone()) + jitter)

    def test_repeat_rule_keeps_target_day_after_midnight(self):
        tz = timezone.get_default_timezone()
        rule = ScheduleRule('solar', 1, 'month', {'day': 28}, '00:00:00', 1, datetime.date(2024, 1, 28))
        r = Remind(time=datetime.datetime(2024, 1, 29, 0, 0, tzinfo=tz), owner_id='miao',
                   event='还款', rule=rule.to_dict(), done=True)
        self.assertTrue(r.reschedule(r.time))
        self.assertEqual(r.time, datetime.datetime(2024, 2, 29, 0, 0, tzinfo=tz))
        r.done = True
        self.assertTrue(r.reschedule(r.time))
        self.assertEqual(r.time, datetime.datetime(2024, 3, 29, 0, 0, tzinfo=tz))

        rule = ScheduleRule('solar', 1, 'year', {'month': 12, 'day': 31}, '00:00:00', 1, datetime.date(2024, 12, 31))
        r = Remind(time=datetime.datetime(2025, 1, 1, 0, 0, tzinfo=tz), owner_id='miao',
                   event='跨年', rule=rule.to_dict(), done=True)
        self.assertTrue(r.reschedule(r.time))
        self.assertEqual(r.time, datetime.datetime(2026, 1, 1, 0, 0, tzinfo=tz))

    @mock.patch('remind.models.scheduler.close_old_connections')
    @mock.patch('remind.models.remind.notify_executor')
    def test_scheduler_skips_missed_repeat(self, executor, _):
        now = timezone.now()
        due = Remind(time=now - timedelta(minutes=1), owner_id='miao', desc='due')
        due.save()
        missed_time = now - timedelta(hours=3)
        local = timezone.localtime(missed_time)
        rule = ScheduleRule('solar', 1, 'day', clock=local.time().isoformat(), anchor=local.date())
        missed = Remind(time=now, owner_id='miao', desc='missed', rule=rule.to_dict())
        missed.save()
        # Simulate a downtime, bypassing the pre_save hook which reschedules on save
        Remind.objects.filter(pk=missed.pk).update(time=missed_time, notify_time=missed_time)

        with self.captureOnCommitCallbacks(execute=True):
            RemindScheduler()._process_jobs()

        executor.submit.assert_called_once()  # only the due remind is sent
        due.refresh_from_db()
        missed.refresh_from_db()
        self.assertTrue(due.done)
        self.assertFalse(missed.done)
        self.assertEqual(missed.notify_time, missed_time + timedelta(days=1) + notify_jitter(missed.time, missed.pk))

    def test_purge_reminds(self):
        now = timezone.now()
        old = now - timedelta(days=5 * 366)
        # bulk_create skips the pre_save hook, which would reschedule the stopped one
        repeat = ScheduleRule('solar', 1, 'day', clock='10:00:00', anchor=datetime.date(2020, 1, 1)).to_dict()
        sent, stopped, repeating, just_created = Remind.objects.bulk_create([
            Remind(time=old, create_time=old, owner_id='miao', done=True),
            Remind(time=old, create_time=old, owner_id='miao', rule=repeat),
            Remind(time=now + timedelta(days=1), create_time=old, owner_id='miao', rule=repeat),
            Remind(time=old, owner_id='miao'),
        ])
        call_command('purge_reminds', stdout=StringIO())
        self.assertCountEqual(Remind.objects.values_list('pk', flat=True), [repeating.pk, just_created.pk])
