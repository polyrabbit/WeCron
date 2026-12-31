# coding: utf-8
import calendar
from datetime import date, datetime, time, timedelta, timezone as dt_timezone
from enum import StrEnum

from remind import lunar

class RuleKind(StrEnum):
    SOLAR = 'solar'
    LUNAR = 'lunar'
    INTERVAL = 'interval'


SOLAR_UNITS = ('year', 'month', 'week', 'day')
UNIT_NAMES = {'year': '年', 'month': '月', 'week': '周', 'day': '天', 'hour': '小时'}


def _clamp_day(year, month, day):
    return min(day, calendar.monthrange(year, month)[1])


class ScheduleRule(object):
    """The recurrence rule stored in Remind.rule; Remind.time is only the current occurrence."""

    def __init__(self, kind, every, unit, date_rule=None, clock=None, day_offset=0, anchor=None):
        self.kind = RuleKind(kind)
        self.every = every
        self.unit = unit
        self.date = date_rule
        self.clock = clock  # wall clock time
        self.day_offset = day_offset
        self.anchor = anchor
        self._validate()

    def _validate(self):
        self._check_every(self.every, 100000 if self.kind == RuleKind.INTERVAL else 100)
        if self.kind == RuleKind.INTERVAL:
            if self.unit != 'hour' or self.date is not None or self.clock is not None \
                    or self.day_offset or self.anchor is not None:
                raise ValueError('重复规则格式不正确')
            return
        if self.kind == RuleKind.LUNAR and self.unit != 'year':
            raise ValueError('农历重复提醒只支持按年重复')
        if self.kind == RuleKind.SOLAR and self.unit not in SOLAR_UNITS:
            raise ValueError('重复规则格式不正确')
        if not isinstance(self.clock, str):
            raise ValueError('提醒时间格式不正确')
        try:
            parsed_clock = time.fromisoformat(self.clock)
        except ValueError:
            raise ValueError('提醒时间格式不正确')
        if parsed_clock.tzinfo is not None or parsed_clock.isoformat() != self.clock:
            raise ValueError('提醒时间格式不正确')
        if type(self.day_offset) is not int or self.day_offset not in (0, 1):
            raise ValueError('跨日标记格式不正确')
        if not isinstance(self.anchor, date) or isinstance(self.anchor, datetime):
            raise ValueError('重复规则格式不正确')
        if self.kind == RuleKind.LUNAR:
            if not isinstance(self.date, lunar.LunarRule):
                raise ValueError('农历日期格式不正确')
            anchor_year = lunar.lunar_year_of(self.anchor)
            if anchor_year is None or not lunar.LUNAR_YEAR_MIN <= anchor_year <= lunar.LUNAR_YEAR_MAX:
                raise ValueError('重复规则格式不正确')
            return
        if self.unit == 'year':
            if not isinstance(self.date, dict) or set(self.date) != {'month', 'day'}:
                raise ValueError('公历日期格式不正确')
            month, day = self.date['month'], self.date['day']
            if type(month) is not int or not 1 <= month <= 12:
                raise ValueError('公历月份只能是 1 到 12')
            if type(day) is not int or not 1 <= day <= calendar.monthrange(2000, month)[1]:
                raise ValueError('公历日期格式不正确')
        elif self.unit == 'month':
            if not isinstance(self.date, dict) or set(self.date) != {'day'}:
                raise ValueError('公历日期格式不正确')
            day = self.date['day']
            if type(day) is not int or not 1 <= day <= 31:
                raise ValueError('公历日期只能是 1 到 31')
        elif self.date is not None:
            raise ValueError('公历日期格式不正确')

    @classmethod
    def from_dict(cls, rule):
        if not isinstance(rule, dict):
            raise ValueError('重复规则格式不正确')
        try:
            kind = RuleKind(rule.get('kind'))
        except ValueError:
            raise ValueError('重复规则格式不正确')
        if kind == RuleKind.INTERVAL:
            if set(rule) != {'kind', 'unit', 'every'}:
                raise ValueError('重复规则格式不正确')
            return cls(kind, rule.get('every'), rule.get('unit'))
        allowed = {'kind', 'unit', 'every', 'date', 'clock', 'day_offset', 'anchor'}
        if set(rule) - allowed or not {'clock', 'anchor'} <= set(rule):
            raise ValueError('重复规则格式不正确')
        try:
            anchor = date.fromisoformat(rule['anchor'])
        except (TypeError, ValueError):
            raise ValueError('重复规则格式不正确')
        date_rule = rule.get('date')
        if date_rule == {}:
            date_rule = None
        if kind == RuleKind.LUNAR:
            date_rule = lunar.LunarRule.from_dict(date_rule)
        return cls(kind, rule.get('every'), rule.get('unit'), date_rule,
                   rule['clock'], rule.get('day_offset', 0), anchor)

    @staticmethod
    def _check_every(every, max_value=100):
        if type(every) is not int or not 1 <= every <= max_value:
            raise ValueError('重复周期只能是 1 到 %s 的整数' % max_value)

    def to_dict(self):
        data = {'kind': self.kind.value, 'unit': self.unit, 'every': self.every}
        if self.kind == RuleKind.INTERVAL:
            return data
        if self.date is not None:
            data['date'] = self.date.to_dict() if isinstance(self.date, lunar.LunarRule) else dict(self.date)
        data['clock'] = self.clock
        data['day_offset'] = self.day_offset
        data['anchor'] = self.anchor.isoformat()
        return data

    def repeat_text(self):
        count = '' if self.every == 1 else self.every
        if self.kind == RuleKind.LUNAR:
            return '每%s年%s' % (count, self.date.name())
        return '每%s%s' % (count, UNIT_NAMES[self.unit])

    def next_after(self, reference, tz):
        """The first occurrence strictly after reference; None when the lunar range ends"""
        if self.kind == RuleKind.INTERVAL:
            return reference.astimezone(dt_timezone.utc) + timedelta(hours=self.every)
        local_ref = reference.astimezone(tz)
        base_ref = local_ref.date() - timedelta(days=self.day_offset)
        if self.unit in ('day', 'week'):
            step = self.every * (7 if self.unit == 'week' else 1)
            k = max(0, (base_ref - self.anchor).days // step)
            while True:
                occurrence = self.occurrence(self.anchor + timedelta(days=k * step), tz)
                if self._is_after(occurrence, reference):
                    return occurrence
                k += 1
        if self.unit == 'month':
            day = self.date['day']
            month_diff = (base_ref.year - self.anchor.year) * 12 + base_ref.month - self.anchor.month
            k = max(0, month_diff // self.every)
            while True:
                months = self.anchor.year * 12 + self.anchor.month - 1 + k * self.every
                year, month = divmod(months, 12)
                month += 1
                base = date(year, month, _clamp_day(year, month, day))
                occurrence = self.occurrence(base, tz)
                if self._is_after(occurrence, reference):
                    return occurrence
                k += 1
        if self.kind == RuleKind.LUNAR:
            start = lunar.lunar_year_of(self.anchor)
            ref_year = lunar.lunar_year_of(base_ref)
            k = 0 if ref_year is None else max(0, (ref_year - start) // self.every)
            while True:
                year = start + k * self.every
                if year > lunar.LUNAR_YEAR_MAX:
                    return None
                base = self.date.solar_date(year)
                if base is not None:
                    occurrence = self.occurrence(base, tz)
                    if self._is_after(occurrence, reference):
                        return occurrence
                k += 1
        month, day = self.date['month'], self.date['day']
        k = max(0, (base_ref.year - self.anchor.year) // self.every)
        while True:
            year = self.anchor.year + k * self.every
            base = date(year, month, _clamp_day(year, month, day))
            occurrence = self.occurrence(base, tz)
            if self._is_after(occurrence, reference):
                return occurrence
            k += 1

    @staticmethod
    def _is_after(occurrence, reference):
        return occurrence.astimezone(dt_timezone.utc) > reference.astimezone(dt_timezone.utc)

    def occurrence(self, base, tz):
        naive = datetime.combine(base + timedelta(days=self.day_offset), time.fromisoformat(self.clock))
        local = naive.replace(tzinfo=tz)
        normalized = local.astimezone(dt_timezone.utc).astimezone(tz)
        # A nonexistent local time in a DST gap moves forward to the normalized instant
        return normalized if normalized.replace(tzinfo=None) != naive else local

    def is_occurrence(self, occurrence, tz):
        if self.kind == RuleKind.INTERVAL:
            return True
        local = occurrence.astimezone(tz)
        base = local.date() - timedelta(days=self.day_offset)
        # Compare wall time so both folds of a DST fall-back occurrence are accepted.
        if self.occurrence(base, tz).replace(tzinfo=None) != local.replace(tzinfo=None):
            return False
        if base < self.anchor:
            return False
        if self.unit in ('day', 'week'):
            step = self.every * (7 if self.unit == 'week' else 1)
            return (base - self.anchor).days % step == 0
        if self.unit == 'month':
            month_diff = (base.year - self.anchor.year) * 12 + base.month - self.anchor.month
            if month_diff % self.every:
                return False
            return base.day == _clamp_day(base.year, base.month, self.date['day'])
        if self.kind == RuleKind.LUNAR:
            year = lunar.lunar_year_of(base)
            anchor_year = lunar.lunar_year_of(self.anchor)
            if year is None or anchor_year is None or (year - anchor_year) % self.every:
                return False
            return self.date.solar_date(year) == base
        if (base.year - self.anchor.year) % self.every:
            return False
        return base.month == self.date['month'] and base.day == _clamp_day(
            base.year, base.month, self.date['day'])

    def matches(self, occurrence, tz):
        if self.kind != RuleKind.LUNAR:
            return True
        base = occurrence.astimezone(tz).date() - timedelta(days=self.day_offset)
        year = lunar.lunar_year_of(base)
        return year is not None and self.date.solar_date(year) == base
