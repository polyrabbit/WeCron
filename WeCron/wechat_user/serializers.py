#coding: utf-8
import logging
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from rest_framework import serializers

from wechat_user.models import ALL_TIMEZONES

logger = logging.getLogger(__name__)
UserModel = get_user_model()

meta_fields = ('nickname', 'headimgurl', 'id')


class UserSerializer(serializers.ModelSerializer):
    id = serializers.CharField(source='openid', read_only=True)
    # WeChat no longer tells nicknames, users set their own
    nickname = serializers.CharField(max_length=40, required=False)
    # Only IANA names, get_timezone() falls back to the default for anything else
    timezone = serializers.ChoiceField(sorted(ALL_TIMEZONES), required=False)

    class Meta:
        model = UserModel
        fields = meta_fields + ('morning_greeting', 'notify_subscription', 'timezone')
        read_only_fields = ('headimgurl', 'id')

    def validate_nickname(self, value):
        # Nicknames go into text messages that carry <a> links
        if '<' in value or '>' in value:
            raise serializers.ValidationError('昵称不能包含 < 或 >')
        return value

    def update(self, instance, validated_data):
        old_timezone = instance.timezone
        old_tz = instance.get_timezone()
        with transaction.atomic():
            user = super(UserSerializer, self).update(instance, validated_data)
            if user.timezone != old_timezone:
                self._reschedule_user_reminds(user, old_tz)
        return user

    def _reschedule_user_reminds(self, user, old_tz):
        from remind.models import Remind
        from remind.schedule import ScheduleRule, RuleKind
        new_tz = user.get_timezone()
        reminds = Remind.objects.select_for_update().filter(owner=user, done=False).exclude(rule={})
        for remind in reminds.order_by('notify_time').iterator():
            remind.owner = user
            try:
                rule = ScheduleRule.from_dict(remind.rule)
            except ValueError:
                continue
            if rule.kind == RuleKind.INTERVAL:
                continue
            # Keep the current local occurrence and reinterpret it in the new timezone.
            old_local = remind.time.astimezone(old_tz)
            base = old_local.date() - timedelta(days=rule.day_offset)
            remind.time = rule.occurrence(base, new_tz)
            # pre_save reschedules a past occurrence and recomputes notify_time
            remind.save(update_fields=['time', 'notify_time', 'done'])
