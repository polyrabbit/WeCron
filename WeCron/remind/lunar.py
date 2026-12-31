# coding: utf-8
from datetime import date

from lunardate import LunarDate

LUNAR_YEAR_MIN = 1900
LUNAR_YEAR_MAX = 2099
KIND_NEW_YEAR_EVE = 'new_year_eve'  # Lunar New Year's Eve, the last day of the lunar year

MONTH_NAMES = {1: '正月', 2: '二月', 3: '三月', 4: '四月', 5: '五月', 6: '六月',
               7: '七月', 8: '八月', 9: '九月', 10: '十月', 11: '冬月', 12: '腊月'}
DAY_NAMES = {1: '初一', 2: '初二', 3: '初三', 4: '初四', 5: '初五', 6: '初六', 7: '初七', 8: '初八',
             9: '初九', 10: '初十', 11: '十一', 12: '十二', 13: '十三', 14: '十四', 15: '十五', 16: '十六',
             17: '十七', 18: '十八', 19: '十九', 20: '二十', 21: '廿一', 22: '廿二', 23: '廿三', 24: '廿四',
             25: '廿五', 26: '廿六', 27: '廿七', 28: '廿八', 29: '廿九', 30: '三十'}


class LunarRule(object):
    """A lunar date rule used by ScheduleRule."""

    def __init__(self, kind=None, month=None, day=None, leap=False):
        self.kind = kind
        self.month = month
        self.day = day
        self.leap = leap

    @classmethod
    def from_dict(cls, rule):
        if not isinstance(rule, dict):
            raise ValueError('农历日期格式不正确')
        if rule.get('kind') == KIND_NEW_YEAR_EVE:
            if set(rule) != {'kind'}:
                raise ValueError('农历日期格式不正确')
            return cls(kind=KIND_NEW_YEAR_EVE)
        if set(rule) != {'month', 'day', 'leap'}:
            raise ValueError('农历日期格式不正确')
        if type(rule['month']) is not int or not 1 <= rule['month'] <= 12:
            raise ValueError('农历月份只能是 1 到 12')
        if type(rule['day']) is not int or not 1 <= rule['day'] <= 30:
            raise ValueError('农历日期只能是 1 到 30')
        if type(rule['leap']) is not bool:
            raise ValueError('闰月格式不正确')
        return cls(month=rule['month'], day=rule['day'], leap=rule['leap'])

    def to_dict(self):
        if self.kind == KIND_NEW_YEAR_EVE:
            return {'kind': self.kind}
        return {'month': self.month, 'day': self.day, 'leap': self.leap}

    def solar_date(self, lunar_year):
        """The solar date of this rule in the given lunar year, None if the year has no such day"""
        # lunardate silently wraps dates outside this range
        if not LUNAR_YEAR_MIN <= lunar_year <= LUNAR_YEAR_MAX:
            return None
        if self.kind == KIND_NEW_YEAR_EVE:
            # The last day of the lunar year, 29 in a short twelfth month
            day = None
            for d in (30, 29):
                try:
                    day = LunarDate(lunar_year, 12, d).to_solar_date()
                    break
                except ValueError:
                    continue
            return day
        try:
            return LunarDate(lunar_year, self.month, self.day, self.leap).to_solar_date()
        except ValueError:
            return None

    def name(self):
        if self.kind == KIND_NEW_YEAR_EVE:
            return '除夕'
        return '农历%s%s%s' % ('闰' if self.leap else '', MONTH_NAMES[self.month], DAY_NAMES[self.day])


def lunar_year_of(solar_day):
    if not date(1900, 1, 31) <= solar_day <= date(2100, 2, 8):
        return None
    return LunarDate.from_solar_date(solar_day.year, solar_day.month, solar_day.day).year
