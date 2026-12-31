# coding: utf-8
import logging
import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import timezone as dt_timezone
from urllib.parse import urljoin

from django.db import models, transaction
from django.db.models import F, Func, Value
from django.urls import reverse
from django.conf import settings
from django.contrib.auth import get_user_model
from django.utils.timezone import localtime, now, timedelta, override, get_current_timezone
from django.utils.html import escape
from django.utils.formats import date_format
from django.contrib.postgres.fields import ArrayField
from django.db.models.signals import pre_save
from django.dispatch import receiver
from common import wechat_client
from remind.schedule import ScheduleRule
from remind.utils import nature_time, miniapp_link, MINIAPP_SETTINGS_PAGE, WEB_SETTINGS_URL
from remind.signals import participant_modified
from wechatpy import WeChatException

logger = logging.getLogger(__name__)
notify_executor = ThreadPoolExecutor(10)

REPEAT_KEY_YEAR = 'year'
REPEAT_KEY_MONTH = 'month'
REPEAT_KEY_DAY = 'day'
REPEAT_KEY_WEEK = 'week'
REPEAT_KEY_HOUR = 'hour'

# Reminders set for the same round minute wake up together; spread them over this many seconds
JITTER_SECONDS = 60


def notify_jitter(time, pk):
    # Spread reminders set on whole minutes, second-precision countdowns stay exact
    if time.second or time.microsecond:
        return timedelta(0)
    return timedelta(seconds=uuid.UUID(str(pk)).int % JITTER_SECONDS)


class Remind(models.Model):
    id = models.UUIDField(primary_key=True, default=uuid.uuid4)

    time = models.DateTimeField('时间', db_index=True)
    notify_time = models.DateTimeField('提醒时间', db_index=True, null=True)
    defer = models.IntegerField('提前提醒分钟', blank=True, default=0)

    create_time = models.DateTimeField('设置时间', default=now)
    desc = models.TextField('原始描述', default='', blank=True, null=True)
    remark = models.TextField('备注', default='', blank=True, null=True)
    event = models.TextField('提醒事件', default='', blank=True, null=True)
    media_id = models.URLField('语音消息媒体id', max_length=120, blank=True, null=True)
    external_url = models.URLField('外部链接地址', max_length=120, blank=True, null=True)
    rule = models.JSONField(verbose_name='重复规则', default=dict)
    owner = models.ForeignKey(settings.AUTH_USER_MODEL, verbose_name='创建者',
                              related_name='time_reminds_created', on_delete=models.DO_NOTHING)
    # participants = models.ManyToManyField('wechat_user.WechatUser', verbose_name='订阅者',
    #                                       related_name='time_reminds_participate')
    participants = ArrayField(models.CharField(max_length=40), verbose_name='订阅者', default=list)
    done = models.BooleanField('状态', null=True, default=False,
                               choices=((False, '未发送'), (True, '已发送'),))

    default_title = u'闹钟'

    class Meta:
        ordering = ["-time"]
        db_table = 'time_remind'

    def time_until(self):
        """Returns 11小时28分后"""
        return nature_time(self.time)

    def nature_time_defer(self):
        if not self.defer:
            return '准时'
        units = [('周', 10080), ('天', 1440), ('小时', 60), ('分钟', 1)]
        for unit, minutes in units:
            if self.defer % minutes == 0:
                return '%s %s %s' % ('提前' if self.defer < 0 else '延后',
                                     abs(self.defer) // minutes, unit)

    def local_time_string(self, fmt=None):
        """
        Take format from django
        https://docs.djangoproject.com/en/dev/ref/templates/builtins/#date
        """
        dt = localtime(self.time)
        if not fmt:
            fmt = 'Y/n/j(D) G:i'  # '2016/11/21(周一) 12:20'
            if dt.year == localtime(now()).year:
                fmt = u'n月j日(D) G:i'  # '11月21日(周一) 12:20'
        return date_format(dt, format=fmt, use_l10n=True)

    def title(self):
        if self.event:
            return self.event
        return self.default_title

    def notify_users(self):
        for uid in frozenset([self.owner_id] + self.participants):
            self.notify_user_by_id(uid)

    # TODO: not suitable using async here, for reschedule may already have modified self.time
    # @threads(10, timeout=60)
    def notify_user_by_id(self, uid):
        # TODO: wechatpy is not thread-safe
        UserModel = get_user_model()
        try:
            user = UserModel.objects.get(pk=uid)
        except UserModel.DoesNotExist:
            logger.info('User %s is not found, skip sending notification' % uid)
            return
        name = user.get_full_name()
        if not user.subscribe:
            logger.info('User %s has unsubscribed, skip sending notification' % name)
            return
        # Keep the user's timezone only while formatting, the scheduler thread must not inherit it
        with override(user.get_timezone()):
            mini_program = None
            if not self.external_url and settings.WX_MINIAPP_APPID:
                mini_program = {'appid': settings.WX_MINIAPP_APPID, 'pagepath': self.get_miniapp_page()}
            # Prepare all parameters, in case they get modified when sending message asyncly
            # TODO: test those parameters
            repeat_text = self.get_repeat_text() if self.has_repeat() else None
            message_params = {
                'user_id': uid,
                'template_id': '4Az0yqszw8TBJE9hLhjghZ4aA8HwYXM_VVr62wLnTUo',
                'url': self.get_absolute_url(full=True),
                'mini_program': mini_program,
                'data': {
                    "first": {
                        "value": '\U0001F552 %s' % self.title(),
                        "color": "#459ae9"
                    },
                    "keyword1": {
                        "value": self.desc,
                    },
                    "keyword2": {
                        "value": self.local_time_string('Y/n/d(D) G:i'),
                    },
                    "remark": {
                        "value": "提醒时间：" + self.nature_time_defer()
                                 + (('\n重复周期：' + repeat_text) if repeat_text else '')
                                 + '\n\n点击详情可编辑本提醒',
                    }
                },

            }
            if user.last_message_time and now() - user.last_message_time < timedelta(hours=48):
                raw_text = '\U0001F552 %s\n\n备注：%s\n时间：%s\n提醒：%s\n%s\n%s' % (
                    self.title(),
                    self.desc,
                    self.local_time_string('Y/n/d(D) G:i'),
                    self.nature_time_defer(),
                    ('重复：' + repeat_text + '\n') if repeat_text else '',
                    self.link('详情'))
                message_params['raw_text'] = raw_text
            # Send only after the scheduler commits, a rolled back batch would otherwise be sent again on retry
            transaction.on_commit(lambda: notify_executor.submit(self.send_template_message, message_params, self.desc, user),
                                  robust=True)

    def send_template_message(self, message_params, desc, user):
        uname = user.get_full_name()
        if 'raw_text' in message_params:
            try:
                res = wechat_client.message.send_text(message_params['user_id'], message_params['raw_text'])
                logger.info('Successfully send notification(%s) to user %s in text mode', desc, uname)
                return res
            except WeChatException as e:
                if e.errcode == 45015:
                    user.last_message_time = now() - timedelta(hours=49)
                    user.save(update_fields=['last_message_time'])
            except:
                logger.exception('Failed to send text notification(%s) to user %s', desc, uname)
        try:
            message_params.pop('raw_text', None)
            res = wechat_client.message.send_template(**message_params)
            logger.info('Successfully send notification(%s) to user %s in template mode', desc, uname)
            return res
        # Anything, e.g. a timeout, would vanish in the executor without being logged
        except Exception as e:
            logger.exception('Failed to send template notification(%s) to user %s', desc, uname)
            if getattr(e, 'errcode', None) in (43004, 43101):  # unsubscribed, or refused to receive
                user.unsubscribe()

    # Changed in a single UPDATE, so concurrent subscriptions and quits can't overwrite each other
    def update_participants(self, queryset, function, uid):
        updated = queryset.filter(pk=self.pk).update(participants=Func(
            F('participants'), Value(uid), function=function, output_field=self._meta.get_field('participants')))
        self.refresh_from_db(fields=['participants'])
        return bool(updated)

    def add_participant(self, uid):
        candidates = Remind.objects.exclude(owner_id=uid).exclude(participants__contains=[uid])
        if not self.update_participants(candidates, 'array_append', uid):
            return False
        participant_modified.send(sender=self, participant=get_user_model().objects.get(pk=uid), add=True)
        return True

    def remove_participant(self, uid):
        return self.update_participants(Remind.objects.filter(participants__contains=[uid]), 'array_remove', uid)

    def has_repeat(self):
        return isinstance(self.rule, dict) and bool(self.rule)

    def get_repeat_text(self):
        if not isinstance(self.rule, dict) or not self.rule:
            return None
        try:
            return ScheduleRule.from_dict(self.rule).repeat_text()
        except ValueError:
            logger.warning('Invalid repeat rule for remind %s: %r', self.pk, self.rule)
            return None

    def _timezone(self):
        if self.owner_id:
            return self.owner.get_timezone()
        return get_current_timezone()

    def reschedule(self, _now=None):
        # This method is idempotent
        if not self.has_repeat():
            return False
        if _now is None:
            _now = now()
        self.update_notify_time()
        # A sent occurrence is consumed even if its recomputed notify time is still ahead (legacy rows, jitter)
        sent = self.done
        if not sent and _now < self.notify_time:
            return False
        try:
            rule = ScheduleRule.from_dict(self.rule)
        except ValueError:
            logger.warning('Invalid repeat rule for remind %s: %r', self.pk, self.rule)
            return False
        tz = self._timezone()
        last_notify_time = self.notify_time
        while sent or self.notify_time <= _now:
            sent = False
            next_time = rule.next_after(self.time, tz)
            if next_time is None:
                self.done = True
                logger.warning('Stopped remind %s: no next occurrence for %s', self.pk, self.rule)
                return False
            self.time = next_time
            self.update_notify_time()
            if self.notify_time <= last_notify_time:
                logger.warning('Dead loop when rescheduling %s', self)
                return False
            last_notify_time = self.notify_time
        self.done = False
        return True

    def update_notify_time(self):
        # This method is idempotent; add from UTC so DST gaps cannot shift the offset
        utc_time = self.time.astimezone(dt_timezone.utc)
        self.notify_time = utc_time + timedelta(minutes=self.defer) + notify_jitter(self.time, self.pk)

    def subscribed_by(self, user):
        return self.owner_id == user.pk or user.pk in self.participants

    def get_absolute_url(self, full=False):
        if self.external_url:
            return self.external_url
        # url = reverse('remind-detail', kwargs={'pk': self.pk.hex})
        url = '/reminds/#/' + self.pk.hex
        if full:
            return urljoin(settings.HOST_NAME, url)
        return url

    def get_miniapp_page(self):
        return 'pages/detail/detail?id=' + self.pk.hex

    def link(self, text):
        """A link to the remind in text messages, reminds created through the API keep their own URL"""
        if self.external_url:
            return '<a href="%s">%s</a>' % (escape(self.external_url), escape(text))
        return miniapp_link(text, self.get_miniapp_page(), self.get_absolute_url(True))

    # TODO: remove with the legacy miniapp API (remind-detail is the v1 route).
    def get_api_endpoint(self):
        return reverse('remind-detail', kwargs={'pk': self.pk.hex})

    def __str__(self):
        return '%s: %s (%s)' % (self.owner.get_full_name(), self.desc or self.event,
                                self.local_time_string('Y/n/j G:i:s'))


@receiver(pre_save, sender=Remind, dispatch_uid='update-notify-time')
def update_notify_time(instance, **kwargs):
    # Editing text must not move a due remind past its notification, only schedule changes may
    update_fields = kwargs.get('update_fields')
    if update_fields is not None:
        changed = any(field in update_fields for field in ('time', 'rule', 'defer', 'done'))
    elif instance._state.adding:
        changed = True
    else:
        old = Remind.objects.filter(pk=instance.pk).values('time', 'rule', 'defer', 'done').first()
        changed = old is not None and any(old[field] != getattr(instance, field)
                                          for field in old)
    if changed:
        instance.reschedule()
    instance.update_notify_time()


@receiver(participant_modified, dispatch_uid='notify-participant-modified')
def notify_participant_modified(sender, participant, add, **kwargs):
    if not sender.owner.notify_subscription:
        return
    settings_link = '\n' + miniapp_link('通知设置', MINIAPP_SETTINGS_PAGE, WEB_SETTINGS_URL)
    if add:
        notification = '\U0001F389 %s订阅了你的提醒：%s\n%s' % (
            participant.get_full_name(), sender.link(sender.title()), settings_link)
    else:
        notification = '\U0001F494 %s退出了你的提醒：%s\n%s' % (
            participant.get_full_name(), sender.link(sender.title()), settings_link)
    logger.info('Trying to notify user %s for participant modification on %s', sender.owner.get_full_name(), sender.desc)
    if sender.owner.last_message_time and now() - sender.owner.last_message_time < timedelta(hours=48):
        try:
            wechat_client.message.send_text(sender.owner_id, notification)
        except Exception as e:
            logger.info('Failed to notify user %s for participant modification, %s', participant.get_full_name(), e)
    else:
        logger.info('Ignore sending participant modification to %s, for inactivity for a long time', sender.owner.get_full_name())
