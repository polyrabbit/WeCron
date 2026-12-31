#coding: utf-8
import logging
from collections.abc import Mapping
from datetime import datetime, timedelta, timezone as dt_timezone

from django.db import transaction
from django.utils.dateformat import format
from django.contrib.auth import get_user_model
from django.utils import timezone
from django.urls import reverse
from rest_framework import serializers
from rest_framework.exceptions import ValidationError, PermissionDenied
from remind import lunar
from remind.schedule import ScheduleRule, RuleKind, SOLAR_UNITS
from remind.utils import get_qrcode_url
from remind.models import Remind
from remind.models.remind import REPEAT_KEY_YEAR, REPEAT_KEY_HOUR


logger = logging.getLogger(__name__)
UserModel = get_user_model()


# class AuthorizationMixin(object):
#
#     def run_validation(self, *args, **kwargs):
#         ctx = self.context
#         if self.parent.instance.owner_id != ctx['request'].user.pk:
#             return ctx['view'].permission_denied(ctx['request'], message=u'Unauthorized!')
#         return super(AuthorizationMixin, self).run_validation(*args, **kwargs)


class TimestampField(serializers.DateTimeField):

    def to_representation(self, value):
        """ Return epoch time for a datetime object or ``None``"""
        try:
            return int(format(value, 'U'))*1000
        except (AttributeError, TypeError):
            return None

    def to_internal_value(self, value):
        try:
            return datetime.fromtimestamp(int(value)/1000.0, dt_timezone.utc).replace(microsecond=0)
        except (TypeError, ValueError, OverflowError, OSError):
            raise ValidationError('Invalid format')


class TitleField(serializers.CharField):

    def to_representation(self, value):
        return super(TitleField, self).to_representation(value) or Remind.default_title


class UserSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source='openid', read_only=True)

    class Meta:
        model = UserModel
        fields = ('nickname', 'headimgurl', 'id')


class ParticipantSerializer(serializers.Field):

    def to_representation(self, participant_id_list):
        active_participants = []
        for uid in participant_id_list:
            user = UserModel.objects.filter(pk=uid, subscribe=True).first()
            if user:
                active_participants.append(user)
        serializer = UserSerializer(instance=active_participants, many=True)
        return serializer.data


# TODO: remove with LegacyRemindSerializer when the legacy miniapp API is retired.
LEGACY_REPEAT_KEYS = ('year', 'month', 'day', 'week', 'hour', 'minute')

COMMON_FIELDS = ('title', 'time', 'owner', 'id', 'defer', 'desc', 'repeat_text',
                 'participants', 'participate_qrcode', 'media_id', 'post_url', 'external_url')


class BaseRemindSerializer(serializers.ModelSerializer):
    # apiEndpoint = serializers.CharField(source='get_api_endpoint', read_only=True)
    id = serializers.UUIDField(read_only=True, format='hex')
    owner = UserSerializer(read_only=True)
    time = TimestampField()
    title = TitleField(source='event')
    participants = ParticipantSerializer(read_only=True)
    participate_qrcode = serializers.SerializerMethodField()
    post_url = serializers.SerializerMethodField()
    repeat_text = serializers.SerializerMethodField()

    class Meta:
        model = Remind
        fields = COMMON_FIELDS + ('rule',)
        read_only_fields = ('owner', 'id', 'media_id')

    _created = False

    def _new_rule(self, *args):
        try:
            return ScheduleRule(*args)
        except ValueError as e:
            raise ValidationError(str(e))

    def _is_full_repeat(self, repeat):
        return False

    def _check_rule_time(self, rule, time, tz, strict=False):
        if rule is not None and time is not None and not rule.matches(time, tz):
            raise ValidationError('提醒时间和农历日期不一致')

    def _solar_rule_at(self, every, unit, time, tz):
        local = time.astimezone(tz).replace(microsecond=0)
        date_rule = None
        if unit == 'year':
            date_rule = {'month': local.month, 'day': local.day}
        elif unit == 'month':
            date_rule = {'day': local.day}
        return self._new_rule(RuleKind.SOLAR, every, unit, date_rule,
                              local.time().isoformat(), 0, local.date())

    @staticmethod
    def _rule_signature(rule):
        date_rule = rule.date.to_dict() if isinstance(rule.date, lunar.LunarRule) else rule.date
        return rule.kind, rule.every, rule.unit, date_rule, rule.day_offset, rule.anchor

    def _rule_at_time(self, rule, time, old_time, tz):
        if rule.kind == RuleKind.INTERVAL:
            return rule
        local = time.astimezone(tz).replace(microsecond=0)
        if local.date() == old_time.astimezone(tz).date():
            return self._new_rule(rule.kind, rule.every, rule.unit, rule.date,
                                  local.time().isoformat(), rule.day_offset, rule.anchor)
        if rule.kind == RuleKind.LUNAR:
            raise ValidationError('农历提醒暂不支持修改日期，只能修改时间')
        return self._solar_rule_at(rule.every, rule.unit, time, tz)

    def get_participate_qrcode(self, remind):
        user = self.context['request'].user
        # If current user is subscribed and uses session authentication,
        # for token authentication is used for API, when doing an API request, the QR code should be returned.
        if user.subscribe and not self._created:
            return None
        logger.info('%s requests QR code for %s', user.get_full_name(), remind)
        return get_qrcode_url(remind.id.hex)

    def get_repeat_text(self, remind):
        return remind.get_repeat_text()

    def create(self, validated_data):
        try:
            self._created = True
            owner = self.context['request'].user
            validated_data['owner'] = owner
            time = validated_data.get('time')
            if time:
                if time <= timezone.now():
                    raise ValidationError('不能设一个过去的提醒: %s' % time.strftime('%Y-%m-%d %H:%M'))
                try:
                    notify_time = time + timedelta(minutes=validated_data.get('defer', 0))
                except OverflowError:
                    raise ValidationError('提醒时间超出范围')
                if notify_time <= timezone.now():
                    raise ValidationError('提前提醒的时间已经过了，请缩短提前量或延后提醒时间')
            tz = owner.get_timezone()
            repeat = validated_data.get('rule', {})
            rule = self._repeat_to_rule(repeat, None, time, tz) if time else None
            validated_data['rule'] = rule.to_dict() if rule else {}
            self._check_rule_time(rule, time, tz, strict=True)
            return super(BaseRemindSerializer, self).create(validated_data)
        except OverflowError:
            raise ValidationError('提醒时间超出范围')

    def update(self, instance, validated_data):
        try:
            # Schedule edits must read the latest row, the scheduler may have advanced it concurrently
            if validated_data.keys() & {'time', 'rule', 'defer'}:
                with transaction.atomic():
                    fresh = Remind.objects.select_for_update().get(pk=instance.pk)
                    for field in ('time', 'rule', 'defer', 'done', 'notify_time'):
                        setattr(instance, field, getattr(fresh, field))
                    return self._apply_update(instance, validated_data)
            return self._apply_update(instance, validated_data)
        except OverflowError:
            raise ValidationError('提醒时间超出范围')

    def _apply_update(self, instance, validated_data):
        tz = instance.owner.get_timezone()
        old_rule = None
        if isinstance(instance.rule, dict) and instance.rule:
            try:
                old_rule = ScheduleRule.from_dict(instance.rule)
            except ValueError:
                old_rule = None
        if 'time' in validated_data:
            # Web clients send back times truncated to whole seconds
            if validated_data['time'] == instance.time.replace(microsecond=0):
                validated_data.pop('time')
        schedule_changed = 'rule' in validated_data or 'time' in validated_data
        time = validated_data.get('time', instance.time)
        new_rule = old_rule
        full_repeat = False
        if 'rule' in validated_data:
            full_repeat = self._is_full_repeat(validated_data['rule'])
            new_rule = self._repeat_to_rule(validated_data['rule'], old_rule, time, tz)
            validated_data['rule'] = new_rule.to_dict() if new_rule else {}
        if 'time' in validated_data and new_rule and not full_repeat:
            new_rule = self._rule_at_time(new_rule, validated_data['time'], instance.time, tz)
            validated_data['rule'] = new_rule.to_dict()
        if old_rule and old_rule.kind == RuleKind.LUNAR:
            if new_rule is None or self._rule_signature(new_rule) != self._rule_signature(old_rule):
                raise ValidationError('农历提醒暂不支持修改重复周期')
            if 'time' in validated_data \
                    and validated_data['time'].astimezone(tz).date() != instance.time.astimezone(tz).date():
                raise ValidationError('农历提醒暂不支持修改日期，只能修改时间')
        final_time = validated_data.get('time', instance.time)
        if schedule_changed and new_rule:
            # Historical one-off reminds may still have microseconds in time
            final_time = final_time.replace(microsecond=0)
            validated_data['time'] = final_time
        self._check_rule_time(new_rule, final_time, tz, strict=schedule_changed)
        # Only write what actually changed, a stale full save could undo a concurrent reschedule
        changed = {attr: value for attr, value in validated_data.items()
                   if getattr(instance, attr) != value}
        if changed.keys() & {'time', 'defer'}:
            time = changed.get('time', instance.time)
            defer = changed.get('defer', instance.defer)
            try:
                notify_time = time + timedelta(minutes=defer)
            except OverflowError:
                raise ValidationError('提醒时间超出范围')
            if time > timezone.now() and notify_time <= timezone.now():
                raise ValidationError('提前提醒的时间已经过了，请缩短提前量或延后提醒时间')
        for attr, value in changed.items():
            setattr(instance, attr, value)
        fields = set(changed)
        if fields & {'time', 'rule', 'defer'}:
            instance.update_notify_time()
            # Re-arm only when the event is still ahead, jitter must not revive a sent one-off remind
            if instance.time + timedelta(minutes=instance.defer) > timezone.now():
                instance.done = False
            # pre_save may reschedule, persist everything it can touch
            fields.update(('time', 'rule', 'defer', 'notify_time', 'done'))
        if fields:
            instance.save(update_fields=sorted(fields))
        return instance

    def get_post_url(self, remind):
        return self.context['request'].build_absolute_uri(
            reverse('remind_share_post', kwargs={'remind_id': remind.pk.hex}))


class RemindSerializer(BaseRemindSerializer):
    """Current API: rule is the ScheduleRule JSON."""

    def to_internal_value(self, data):
        if isinstance(data, Mapping) and 'repeat' in data:
            raise ValidationError({'repeat': '请使用 rule 字段'})
        return super().to_internal_value(data)

    def validate_rule(self, value):
        if not isinstance(value, dict):
            raise ValidationError('重复周期格式不正确')
        return value

    def _is_full_repeat(self, repeat):
        return bool(repeat) and bool(set(repeat) - {'kind', 'unit', 'every'})

    def _check_rule_time(self, rule, time, tz, strict=False):
        super()._check_rule_time(rule, time, tz, strict)
        if strict and rule is not None and time is not None \
                and rule.kind != RuleKind.INTERVAL and not rule.is_occurrence(time, tz):
            raise ValidationError('提醒时间和重复规则不一致')

    def _repeat_to_rule(self, repeat, old_rule, time, tz):
        if not repeat:
            return None
        if not isinstance(repeat, dict):
            raise ValidationError('重复周期格式不正确')
        if self._is_full_repeat(repeat):
            try:
                return ScheduleRule.from_dict(repeat)
            except ValueError as e:
                raise ValidationError(str(e))
        kind = repeat.get('kind')
        unit = repeat.get('unit')
        every = repeat.get('every')
        if kind == RuleKind.INTERVAL:
            return self._new_rule(RuleKind.INTERVAL, every, unit)
        if kind not in (RuleKind.SOLAR, RuleKind.LUNAR):
            raise ValidationError('重复周期格式不正确')
        if old_rule and old_rule.kind == kind and old_rule.unit == unit:
            anchor = old_rule.anchor
            if old_rule.every != every:
                anchor = time.astimezone(tz).date() - timedelta(days=old_rule.day_offset)
            return self._new_rule(kind, every, unit, old_rule.date, old_rule.clock,
                                  old_rule.day_offset, anchor)
        if kind == RuleKind.LUNAR:
            raise ValidationError('农历重复提醒需要提供完整规则')
        if unit not in SOLAR_UNITS:
            raise ValidationError('重复周期格式不正确')
        return self._solar_rule_at(every, unit, time, tz)


# TODO: remove this compatibility API after the new miniapp is released.
class LegacyRemindSerializer(BaseRemindSerializer):
    """Compatibility API for the miniapp versions released before the rule schema change."""

    repeat = serializers.JSONField(source='rule', required=False)

    class Meta(BaseRemindSerializer.Meta):
        fields = COMMON_FIELDS + ('repeat',)

    def to_internal_value(self, data):
        if isinstance(data, Mapping) and 'rule' in data:
            raise ValidationError({'rule': '请使用 repeat 字段'})
        return super().to_internal_value(data)

    def validate_repeat(self, value):
        if not isinstance(value, dict):
            raise ValidationError('重复周期格式不正确')
        if 'lunar' in value:
            if set(value) - {REPEAT_KEY_YEAR, 'lunar'}:
                raise ValidationError('农历重复提醒只支持按年重复')
            count = value.get(REPEAT_KEY_YEAR)
            if type(count) is not int or not 0 < count <= 100:
                raise ValidationError('农历重复提醒的间隔只能是 1 到 100 年')
            try:
                lunar.LunarRule.from_dict(value['lunar'])
            except ValueError as e:
                raise ValidationError(str(e))
            return value
        repeat = {}
        original_day = None
        for key, count in value.items():
            if key == 'original_day':
                if type(count) is not int or not 1 <= count <= 31:
                    raise ValidationError('日期只能是 1 到 31 的整数')
                original_day = count
            elif key in LEGACY_REPEAT_KEYS:
                if key == 'minute':
                    raise ValidationError('暂不支持按分钟重复')
                limit = 100000 if key == REPEAT_KEY_HOUR else 100
                if type(count) is not int or not 0 <= count <= limit:
                    raise ValidationError('重复周期只能是 0 到 %s 的整数' % limit)
                if count:
                    repeat[key] = count
            else:
                raise ValidationError('不支持的重复周期: %s' % key)
        if len(repeat) > 1:
            raise ValidationError('重复周期只能设置一个单位')
        if not repeat:
            return {}
        if original_day is not None:
            if 'month' not in repeat:
                raise ValidationError('日期只能和按月重复一起使用')
            repeat['original_day'] = original_day
        return repeat

    def _legacy_repeat(self, rule):
        if rule.kind == RuleKind.LUNAR:
            return {'year': rule.every, 'lunar': rule.date.to_dict()}
        if rule.unit == 'month':
            return {'month': rule.every, 'original_day': rule.date['day']}
        return {rule.unit: rule.every}

    def _repeat_to_rule(self, repeat, old_rule, time, tz):
        if not repeat:
            return None
        if 'lunar' in repeat:
            date_rule = lunar.LunarRule.from_dict(repeat['lunar'])
            every = repeat[REPEAT_KEY_YEAR]
            if old_rule and old_rule.kind == RuleKind.LUNAR \
                    and old_rule.every == every and old_rule.date.to_dict() == date_rule.to_dict():
                return old_rule
            local = time.astimezone(tz).replace(microsecond=0)
            day_offset = old_rule.day_offset if old_rule and old_rule.kind == RuleKind.LUNAR else 0
            return self._new_rule(RuleKind.LUNAR, every, 'year', date_rule,
                                  local.time().isoformat(), day_offset,
                                  local.date() - timedelta(days=day_offset))
        unit = next(key for key in repeat if key in LEGACY_REPEAT_KEYS)
        every = repeat[unit]
        if unit == 'hour':
            return self._new_rule(RuleKind.INTERVAL, every, 'hour')
        if old_rule and old_rule.kind == RuleKind.SOLAR and old_rule.unit == unit:
            date_rule = old_rule.date
            if unit == 'month' and repeat.get('original_day', date_rule['day']) != date_rule['day']:
                date_rule = {'day': repeat['original_day']}
            anchor = old_rule.anchor
            if old_rule.every != every:
                anchor = time.astimezone(tz).date() - timedelta(days=old_rule.day_offset)
            return self._new_rule(RuleKind.SOLAR, every, unit, date_rule, old_rule.clock,
                                  old_rule.day_offset, anchor)
        return self._solar_rule_at(every, unit, time, tz)

    def to_representation(self, instance):
        data = super(LegacyRemindSerializer, self).to_representation(instance)
        if data.get('repeat'):
            try:
                data['repeat'] = self._legacy_repeat(ScheduleRule.from_dict(instance.rule))
            except ValueError:
                data['repeat'] = {}
        return data
