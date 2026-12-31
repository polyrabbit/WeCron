# coding: utf-8
import calendar
import os
import re
from datetime import timedelta, timezone as dt_timezone
from dateutil.relativedelta import relativedelta
from django.utils import timezone
from remind import lunar
from remind.schedule import ScheduleRule, RuleKind
from remind.models import Remind, remind as remind_models
from remind.models.remind import REPEAT_KEY_YEAR, REPEAT_KEY_MONTH, \
    REPEAT_KEY_DAY, REPEAT_KEY_WEEK, REPEAT_KEY_HOUR
from .exceptions import ParseError


CN_NUM = {
        u'〇': 0,
        u'一': 1,
        u'二': 2,
        u'三': 3,
        u'四': 4,
        u'五': 5,
        u'六': 6,
        u'七': 7,
        u'八': 8,
        u'九': 9,
         
        u'零': 0,
        u'壹': 1,
        u'贰': 2,
        u'叁': 3,
        u'肆': 4,
        u'伍': 5,
        u'陆': 6,
        u'柒': 7,
        u'捌': 8,
        u'玖': 9,
         
        u'貮': 2,
        u'两': 2,
    }
CN_UNIT = {
        u'十': 10,
        u'拾': 10,
        u'百': 100,
        u'佰': 100,
        u'千': 1000,
        u'仟': 1000,
        u'万': 10000,
        u'萬': 10000,
        u'亿': 100000000,
        u'億': 100000000,
        u'兆': 1000000000000,
}

# Structured calendar phrases are kept whole before jieba and parse_cn_number run
LUNAR_TAG = 'lunar'
WEEKDAY_TAG = 'weekday'
WEEKDAY_PHRASE = re.compile(
    r'(?:下\s*个?\s*)?(?:周|星期|礼拜)\s*(?P<day>[一二三四五六七八九十日天]|\d+)')
LUNAR_PHRASE = re.compile(
    r'(?P<prefix>农历|阴历)?'
    r'(?:'
    r'(?P<new_year_day>大年初[一二三四五六七八九十])'
    r'|(?P<leap>闰)?'
    r'(?P<month>正|冬|腊|[一二三四五六七八九十]+|\d{1,2})月'
    r'(?P<day>初[一二三四五六七八九十]|廿[一二三四五六七八九]?|卅[一二三四五六七八九]?'
    r'|三十[一二三四五六七八九]?|二十[一二三四五六七八九]?|十[一二三四五六七八九]?'
    r'|[一二三四五六七八九]|\d{1,2})(?:(?:日|号)'
    r'|(?=$|(?![\d一二三四五六七八九十廿卅点时])'
    r'|(?=\s*(?:\d{1,2}|[一二三四五六七八九十]{1,3})\s*(?:点|时|[:：]\s*\d{1,2}))'
    r'|(?=(?:第)?\d+(?:个)?[天日周月年])))'
    r'|(?P<new_year_eve>除夕)'
    r')'
)

def init_jieba():
    # jieba and jieba.posseg load a lot of data on init, import them here to load on demand
    import jieba
    import jieba.posseg as pseg
    if jieba.dt.initialized:
        return
    jieba.initialize()
    with open(os.path.join(os.path.dirname(__file__), 'ignore_words.txt'), encoding='utf-8') as f:
        for word in f:
            if word.strip():
                # Wait until #350 of jieba is fixed
                jieba.add_word(word.strip(), 1e-9)
    jieba.add_word(u'下月', 9999)
    jieba.add_word(u'后年', 9999)


# 三百八十二 => 382
def parse_cn_number(cn_sentence):
    # First, convert different parts
    words_with_digit1 = [None]
    for word in cn_sentence:
        if word in CN_UNIT:
            unit = CN_UNIT[word]
            if isinstance(words_with_digit1[-1], int):
                words_with_digit1[-1] = words_with_digit1[-1] * unit
            elif unit == 10:
                words_with_digit1.append(10)
            else:
                words_with_digit1.append(word)
        elif word in CN_NUM:
            words_with_digit1.append(CN_NUM[word])
        else:
            words_with_digit1.append(word)

    # Second, merge
    words_with_digit2 = [None]
    for word in words_with_digit1[1:]:
        if isinstance(word, int) and isinstance(words_with_digit2[-1], int):
            words_with_digit2[-1] += word
        else:
            words_with_digit2.append(word)
    return ''.join(map(str, words_with_digit2[1:]))


def parse_lunar_phrase(match):
    if match.group('new_year_eve'):
        return lunar.LunarRule(kind=lunar.KIND_NEW_YEAR_EVE)
    if match.group('new_year_day'):
        day = int(parse_cn_number(match.group('new_year_day')[-1]))
        return lunar.LunarRule(month=1, day=day, leap=False)
    month = match.group('month')
    month = {'正': 1, '冬': 11, '腊': 12}.get(month) or int(parse_cn_number(month))
    day = match.group('day')
    if day.startswith(u'初'):
        day = day[1:]
    day = day.replace(u'廿', u'二十').replace(u'卅', u'三十')
    day = int(parse_cn_number(day))
    if not 0 < month <= 12:
        raise ParseError(u'/:no亲，一年哪有%s个农历月！' % month)
    if not 0 < day <= 30:
        raise ParseError(u'/:no亲，农历的一个月哪有%s天！' % day)
    return lunar.LunarRule(month=month, day=day, leap=bool(match.group('leap')))


def is_lunar_phrase(match):
    return bool(match.group('prefix') or match.group('leap') or match.group('new_year_eve')
                or match.group('new_year_day')
                or match.group('month') in (u'正', u'冬', u'腊')
                or match.group('day').startswith((u'初', u'廿', u'卅')))


DEFAULT_HOUR = 8
DEFAULT_MINUTE = 0
LATE_NIGHT_WORDS = (u'夜里', u'深夜')
NIGHT_WORDS = (u'晚上', u'夜晚', u'今晚', u'当晚', u'那晚', u'晚间', u'夜', u'晚') + LATE_NIGHT_WORDS
EARLY_WORDS = (u'凌晨', u'半夜', u'午夜') + LATE_NIGHT_WORDS
NIGHT_EARLY = 'early'
NIGHT_EVENING = 'evening'
NIGHT_LATE = 'late'
NIGHT_MIDNIGHT = 'midnight'
TIME_PERIOD_WORDS = (u'凌晨', u'半夜', u'午夜', u'早', u'早上', u'早晨', u'清早', u'清晨', u'上午', u'中午',
                     u'正午', u'下午', u'傍晚') + NIGHT_WORDS
DAY_REF_WORDS = (u'当天', u'当日', u'那天', u'这天')
IGNORED_WORDS = (u'的', u'。', u'，', u'’', u'‘', u'！', u'？')
EVENT_PREFIX = re.compile(r'提醒\s*我[\s，。！？]*')
OFFSET_UNITS = r'(?:半小时|天|日|周|星期|礼拜|月|年|小时|分钟|分|晚|夜)'
OFFSET_DIRECTION = r'(?:后|前|以后|以前|之后|之前)'
# e.g. 提前, 前一周, 后的第三天, 三小时后, 半个小时后, 一个半小时前
OFFSET_RE = re.compile(
    r'^(?:之前|之后|以前|以后|次日|翌日|前日|后日|隔天|隔日|提前|提早|推迟|延后'
    r'|(?:前|后|头|第|早|晚)(?:第)?(?:半|\d+)?(?:个)?' + OFFSET_UNITS +
    r'|(?:半|\d+)?(?:个)?' + OFFSET_UNITS + OFFSET_DIRECTION + r')'
)
# Offset expressions anywhere in a lunar sentence, e.g. 提前一天 / 一周前
OFFSET_NUMBERED_RE = re.compile(
    r'(?:提前|提早|推迟|延后|前|后|头|第)\s*的?\s*(?:第)?\s*(?:半|\d+)\s*(?:个)?\s*' + OFFSET_UNITS +
    r'|(?:半|\d+)\s*(?:个)?\s*' + OFFSET_UNITS + OFFSET_DIRECTION
)
CLOCK_RE = re.compile(
    r'(?:(?:和|与|及|、|以及)\s*)?(?:(?:' + '|'.join(TIME_PERIOD_WORDS) + r')\s*)?'
    r'\d{1,2}\s*(?:点|时|[:：]\s*\d{1,2})'
)


class TimeSpec(object):
    """The calendar rule and local clock collected from a message."""

    def __init__(self):
        self.date = {}       # explicit Gregorian date: year, month, day
        self.clock = {}      # explicit local time: hour, minute, second
        self.delta = {}      # relative Gregorian deltas, and the lunar year offset
        self.repeat = {}
        self.lunar = None    # lunar date rule, mutually exclusive with date
        self.afternoon = None   # whether the time is in the afternoon or evening
        self.night = None       # early, evening, late or midnight
        self.rollover = False   # the clock belongs to the next calendar day


class LocalParser(object):

    def __init__(self):
        self.idx = 0
        self.now = timezone.localtime(timezone.now())
        self.spec = TimeSpec()
        self.parse_beginning = 0

    def tokenize(self, text):
        import jieba.posseg as pseg # already imported in `init_jieba`
        phrases = []

        # Scan lunar phrases inside the gaps between weekdays; otherwise in 每周一八月初一 the
        # lunar match 一八月初一 overlaps 周一 and would be lost.
        def add_lunar(start, end):
            for match in LUNAR_PHRASE.finditer(text, start, end):
                if is_lunar_phrase(match):
                    phrases.append((match.start(), match.end(), match.group(0), LUNAR_TAG))

        pos = 0
        for match in WEEKDAY_PHRASE.finditer(text):
            add_lunar(pos, match.start())
            phrases.append((match.start(), match.end(), match.group(0), WEEKDAY_TAG))
            pos = match.end()
        add_lunar(pos, len(text))

        # Protect the original event text from numeral conversion and calendar parsing.
        lunar_end = next((end for _, end, _, tag in phrases if tag == LUNAR_TAG), None)
        if lunar_end is not None:
            marker = EVENT_PREFIX.search(text, lunar_end)
            if marker and marker.end() < len(text):
                start = marker.end()
                phrases = [p for p in phrases if p[0] < start]
                phrases.append((start, len(text), text[start:], 'event'))

        self.words = []
        pos = 0
        for start, end, word, tag in phrases:
            self.words.extend(pseg.lcut(parse_cn_number(text[pos:start]), HMM=False))
            self.words.append(pseg.pair(word, tag))
            pos = end
        self.words.extend(pseg.lcut(parse_cn_number(text[pos:]), HMM=False))

    def parse_by_rules(self, text):
        self.tokenize(text)
        while self.has_next():
            self.parse_beginning = self.get_index()

            self.consume_repeat()

            self.consume_year_period() \
                or self.consume_month_period() \
                or self.consume_day_period()

            self.consume_weekday_period() \
                or self.consume_hour_period() \
                or self.consume_minute_period() \
                or self.consume_second_period()

            if not self.spec.lunar:
                self.consume_year() \
                    or self.consume_month() \
                    or self.consume_day()

            self.consume_hour()

            if self.get_index() != self.parse_beginning:
                return self.finish(text)
            self.advance()
        return None

    def finish(self, text):
        spec = self.spec
        if spec.lunar:
            if self.lunar_offset_ahead():
                raise ParseError(u'/:no亲，暂不支持农历日期的前后偏移哦~')
            self.exclude_time_range(self.lunar_range_ahead)
            # Only look for a misplaced clock before the event starts.
            tail = ''.join(p.word for p in self.words[self.idx:])
            prefix, marker, _ = tail.partition('提醒')
            misplaced = CLOCK_RE.search(prefix) if marker else CLOCK_RE.match(prefix)
            if misplaced:
                raise ParseError(u'/:no亲，时间请写在农历日期后面哦~')
        self.consume_word(u'准时')
        self.consume_word(u'是')
        if self.consume_word(u'提醒'):
            self.consume_word(u'我')
        if self.current_tag() == 'v' and self.peek_next_word() == u'我':
            self.advance()
            self.consume_word(u'我')
        if spec.lunar and any(p.flag == LUNAR_TAG for p in self.words[self.idx:]):
            raise ParseError(u'/:no亲，暂不支持设置多个农历日期哦~')
        if any(p.flag == LUNAR_TAG for p in self.words[:self.idx]) \
                and OFFSET_NUMBERED_RE.search(''.join(p.word for p in self.words[:self.idx])):
            raise ParseError(u'/:no亲，暂不支持农历日期的前后偏移哦~')
        if not spec.lunar and self.current_tag() == LUNAR_TAG:
            raise ParseError(u'/:no亲，农历日期不能和公历日期一起使用哦~')
        self.do_what = ''.join(p.word for p in self.words[self.idx:])
        if spec.lunar and 'year' in spec.date:
            raise ParseError(u'/:no亲，暂不支持指定农历年份哦~')
        if spec.lunar and (set(spec.delta) - {'years'} or spec.date):
            raise ParseError(u'/:no亲，农历日期不能和公历日期一起使用哦~')
        try:
            time = self.resolve_time().replace(microsecond=0)
        except ParseError:
            raise
        except ValueError:
            raise ParseError(u'/:no亲，时间或者日期超范围了')
        try:
            rule = self.build_rule(time)
        except ValueError as e:
            raise ParseError(str(e))
        remind = Remind(time=time, rule=rule.to_dict() if rule else {}, desc=text, event=self.do_what)
        remind.reschedule()
        if not spec.lunar and remind.time <= remind_models.now():
            # The first occurrence landed inside its jitter window, it is still past
            remind.reschedule(remind.notify_time)
        return remind

    def build_rule(self, first_time):
        spec = self.spec
        if not spec.repeat:
            return None
        local = first_time.astimezone(timezone.get_current_timezone())
        day_offset = 1 if spec.rollover else 0
        base = local.date() - timedelta(days=day_offset)
        clock = local.time().isoformat()
        if spec.lunar:
            if set(spec.repeat) != {REPEAT_KEY_YEAR} or not spec.repeat[REPEAT_KEY_YEAR]:
                raise ParseError(u'/:no亲，农历提醒只支持每年重复哦~')
            return ScheduleRule(RuleKind.LUNAR, spec.repeat[REPEAT_KEY_YEAR], 'year',
                                spec.lunar, clock, day_offset, base)
        if set(spec.repeat) == {REPEAT_KEY_HOUR}:
            return ScheduleRule(RuleKind.INTERVAL, spec.repeat[REPEAT_KEY_HOUR], 'hour')
        if len(spec.repeat) != 1:
            raise ParseError(u'/:no亲，暂不支持这种重复方式哦~')
        unit, every = next(iter(spec.repeat.items()))
        date_rule = None
        if unit == REPEAT_KEY_YEAR:
            date_rule = {'month': spec.date.get('month', base.month),
                         'day': spec.date.get('day', base.day)}
        elif unit == REPEAT_KEY_MONTH:
            date_rule = {'day': spec.date.get('day', base.day)}
        elif unit not in (REPEAT_KEY_DAY, REPEAT_KEY_WEEK):
            raise ParseError(u'/:no亲，暂不支持这种重复方式哦~')
        return ScheduleRule(RuleKind.SOLAR, every, unit, date_rule, clock, day_offset, base)

    def lunar_date_at(self, idx):
        if idx >= len(self.words):
            return False
        word = self.words[idx].word
        if self.words[idx].flag == LUNAR_TAG or word.startswith((u'初', u'廿', u'卅')):
            return True
        if word == u'大' and idx + 1 < len(self.words) and self.words[idx + 1].word == u'年初':
            return True
        if not word.isdigit():
            return False
        after = self.next_index(idx)
        if after >= len(self.words):
            return True
        after_word = self.words[after].word
        if after_word in (u'日', u'号', u'月', u'年', u'周', u'天', u'点', u'时', u'分', u'秒') \
                or after_word in TIME_PERIOD_WORDS:
            return True
        return not self.words[after].flag.startswith((u'n', u'j', u'q'))

    def lunar_range_ahead(self):
        word = self.current_word()
        if self.current_tag() == LUNAR_TAG or word in (u'廿', u'卅'):
            return True
        if word == u'大' and self.peek_next_word() == u'年初':
            return True
        if word in (u'初', u'年初'):
            return self.peek_next_word()[:1].isdigit()
        if word in TIME_PERIOD_WORDS or word in (u'次日', u'翌日'):
            return True
        if word in DAY_REF_WORDS:
            next_word = self.peek_next_word()
            return next_word[:1].isdigit() or next_word in TIME_PERIOD_WORDS
        if word == u'第':
            return bool(re.match(r'^(?:\d+)?[天日]', self.peek_next_word(3)))
        if word.isdigit():
            next_word = self.peek_next_word()
            if not next_word or next_word in (u'日', u'号', u'月', u'年', u'周', u'天', u'点', u'时',
                                               u'分', u'秒', u':', u'：', u'每') \
                    or next_word in TIME_PERIOD_WORDS:
                return True
            return not self.peek_next_tag().startswith((u'n', u'j'))
        return False

    def lunar_offset_ahead(self):
        return bool(OFFSET_RE.match(self.current_word() + self.peek_next_word(4)))

    def resolve_time(self):
        if self.spec.lunar:
            return self.resolve_lunar()
        return self.resolve_solar()

    def normalize_night_hour(self, hour):
        spec = self.spec
        if hour in (0, 12) and spec.night in (NIGHT_EVENING, NIGHT_LATE, NIGHT_MIDNIGHT):
            spec.rollover = True
            return 0
        if hour == 12 and spec.night == NIGHT_EARLY:
            return 0
        return hour

    def resolve_lunar(self):
        spec = self.spec
        now = self.now
        hour = self.normalize_night_hour(
            spec.clock.get('hour', 20 if spec.afternoon else DEFAULT_HOUR))
        minute = spec.clock.get('minute', DEFAULT_MINUTE)
        second = spec.clock.get('second', 0)
        lunar_year = lunar.lunar_year_of(now.date())
        if lunar_year is None:
            raise ParseError(u'/:no亲，这个农历日期超出了支持的范围哦~')
        years = spec.delta.get('years')
        if years is not None:
            candidates = [lunar_year + years]
        else:
            start = lunar_year - 1 if spec.rollover else lunar_year
            candidates = range(start, lunar.LUNAR_YEAR_MAX + 1)
        for year in candidates:
            day = spec.lunar.solar_date(year)
            if day is None:
                if years is not None:
                    raise ParseError(u'/:no亲，这一年没有这个农历日期哦~')
                continue
            if spec.rollover:
                day += timedelta(days=1)
            candidate = now.replace(year=day.year, month=day.month, day=day.day,
                                    hour=hour, minute=minute, second=second, microsecond=0)
            if years is not None or candidate > now:
                return candidate
        raise ParseError(u'/:no亲，找不到下一次这个农历日期了哦~')

    def resolve_solar(self):
        spec = self.spec
        now = self.now
        # Every N hours starts one interval later, unless a concrete time was given
        if spec.repeat.get(REPEAT_KEY_HOUR) and not spec.clock and not spec.delta:
            now = (now.astimezone(dt_timezone.utc)
                   + timedelta(hours=spec.repeat[REPEAT_KEY_HOUR])).astimezone(now.tzinfo)
        if spec.night == NIGHT_EARLY:
            # 凌晨 without an explicit future day still means the next early morning
            spec.delta['days'] = max(spec.delta.get('days', 0), 1)
        now += relativedelta(**spec.delta)
        clock = dict(spec.clock)
        if 'hour' in clock or 'minute' in clock:
            # Seconds are not part of a parsed clock time, the jitter must not push it past the minute
            clock.setdefault('second', 0)
            clock.setdefault('microsecond', 0)
        if 'hour' in clock:
            clock['hour'] = self.normalize_night_hour(clock['hour'])
        fields = dict(spec.date)
        fields.update(clock)
        if spec.repeat and ('month' in spec.repeat or 'year' in spec.repeat) and 'day' in fields:
            year = fields.get('year', now.year)
            month = fields.get('month', now.month)
            fields['day'] = min(fields['day'], calendar.monthrange(year, month)[1])
        now = now.replace(**fields)
        if spec.rollover:
            now += relativedelta(days=1)
        return now

    def consume_repeat(self):
        beginning = self.get_index()
        if self.consume_word(u'每', u'每隔'):
            self.consume_word(u'间隔')
            repeat_count = self.consume_digit()
            if repeat_count is None:
                repeat_count = 1
            if repeat_count > 100:
                raise ParseError(u'/:no亲，时间跨度太大哦~')
            self.consume_word(u'个')
            if self.consume_word(u'年'):
                while self.consume_word(u'在', u'都', u'要', u'是', u'请', u'提醒', u'我'):
                    pass
                if self.consume_month():
                    self.spec.repeat[REPEAT_KEY_YEAR] = repeat_count
                    return self.get_index() - beginning
            elif self.consume_word(u'月'):
                if self.current_tag() == LUNAR_TAG:
                    raise ParseError(u'/:no亲，暂不支持按月重复的农历提醒哦~')
                if self.consume_day():
                    self.spec.repeat[REPEAT_KEY_MONTH] = repeat_count
                    return self.get_index() - beginning
            elif self.consume_word(u'天'):
                # Set repeat first so it can be used in consume_hour()
                self.spec.repeat[REPEAT_KEY_DAY] = repeat_count
                if not self.consume_hour():
                    self.spec.clock['hour'] = DEFAULT_HOUR
                    self.spec.clock['minute'] = DEFAULT_MINUTE
                return self.get_index() - beginning
            elif self.current_word() in (u'周', u'星期') or self.current_tag() == WEEKDAY_TAG:
                # 每两周周一: a standalone 周 unit before the weekday token; 每周一: a single weekday token
                if self.current_word() in (u'周', u'星期') and (
                        self.peek_next_word() in (u'周', u'星期')
                        or self.peek_next_tag() == WEEKDAY_TAG):
                    self.consume_word(u'周', u'星期')
                if self.peek_next_tag() == LUNAR_TAG:
                    raise ParseError(u'/:no亲，暂不支持按周重复的农历提醒哦~')
                if self.consume_weekday_period():
                    self.spec.repeat[REPEAT_KEY_WEEK] = repeat_count
                    return self.get_index() - beginning
            elif self.consume_word(u'小时'):
                self.consume_minute()
                if repeat_count < 12:
                    raise ParseError(u'/:no亲，每%s小时的提醒太频繁了，现在还只支持间隔12个小时以上的重复提醒哦~' % repeat_count)
                else:
                    self.spec.repeat[REPEAT_KEY_HOUR] = repeat_count
                    return self.get_index() - beginning
            elif self.consume_word(u'分', u'分钟'):
                # self.consume_minute()
                raise ParseError(u'/:no亲，暂不支持分钟级别的重复提醒哦~')
            elif self.consume_word(u'工作日'):
                raise ParseError(u'/:no亲，暂不支持工作日提醒哦，请换成每天试试~')
        self.set_index(beginning)
        return 0

    def consume_year(self):
        beginning = self.get_index()
        year = self.consume_digit()
        if year is None or not self.consume_word(u'年', '-', '/', '.'):
            self.set_index(beginning)
            return 0
        if self.consume_month():
            if year > 3000:
                raise ParseError(u'/:no亲，恕不能保证%s年的服务' % year)
            if year < self.now.year:
                raise ParseError(u'/:no亲，起码设个今年的提醒吧，公元%s年几个意思？' % year)
            self.spec.date['year'] = year
            return self.get_index() - beginning
        return 0

    def consume_month(self):
        beginning = self.get_index()
        if self.current_tag() == LUNAR_TAG:
            if self.spec.lunar:
                raise ParseError(u'/:no亲，暂不支持设置多个农历日期哦~')
            self.spec.lunar = parse_lunar_phrase(LUNAR_PHRASE.fullmatch(self.current_word()))
            self.advance()
            while True:
                word = self.current_word()
                if word in DAY_REF_WORDS:
                    self.advance()
                elif word in (u':', u'：'):
                    next_word = self.peek_next_word()
                    if next_word[:1].isdigit() or next_word in TIME_PERIOD_WORDS or next_word in DAY_REF_WORDS \
                            or OFFSET_RE.match(self.peek_next_word(4)):
                        self.advance()
                    else:
                        break
                elif word in (u'请', u'在') and (
                        self.peek_next_word()[:1].isdigit() or self.peek_next_word() in TIME_PERIOD_WORDS
                        or self.peek_next_word() in DAY_REF_WORDS or self.peek_next_word() in (u'请', u'在')):
                    self.advance()
                elif word in (u'和', u'与', u'及', u'、', u'以及'):
                    next_idx = self.next_index(self.idx)
                    if self.lunar_date_at(next_idx):
                        raise ParseError(u'/:no亲，暂不支持设置多个农历日期哦~')
                    break
                elif word == u'每' and self.peek_next_word() in (u'年', u'隔'):
                    raise ParseError(u'/:no亲，请把重复周期写在农历日期前面哦~')
                elif self.lunar_offset_ahead():
                    raise ParseError(u'/:no亲，暂不支持农历日期的前后偏移哦~')
                elif word in NIGHT_WORDS:
                    self.spec.afternoon = True
                    self.spec.night = NIGHT_LATE if word in LATE_NIGHT_WORDS else NIGHT_EVENING
                    self.advance()
                else:
                    break
            self.exclude_time_range(self.lunar_range_ahead)
            return self.get_index() - beginning
        if self.consume_word(u'农历', u'阴历'):
            raise ParseError(u'/:no亲，没看懂这个农历日期哦~')
        if self.consume_word(u'工作日'):
            raise ParseError(u'/:no亲，暂不支持工作日提醒哦~')
        month = self.consume_digit()
        if month is None or not self.consume_word(u'月', '-', '/', '.'):
            self.set_index(beginning)
            return 0
        if month > 12:
            raise ParseError(u'/:no亲，一年哪有%s个月！' % month)
        if self.consume_day():
            self.spec.date['month'] = month
            return self.get_index() - beginning
        self.set_index(beginning)
        return 0

    def consume_day(self):
        beginning = self.get_index()
        if self.current_word().endswith(u'节'):
            raise ParseError(u'/:no亲，暂不支持各种节假日提醒哦~')
        day = self.consume_digit()
        if day is None or (not self.consume_word(u'日', u'号') and beginning == self.parse_beginning):
            # If not in a sub-parse and not ends with ('日', '号')
            self.set_index(beginning)
            return 0
        if day > 31:
            raise ParseError(u'/:no亲，一个月哪有%s天！' % day)
        self.spec.date['day'] = day
        # 2016年12月14日周三在上海举办的2016 Google 开发者大会
        # 2016年12月14日(周三)在上海举办的2016 Google 开发者大会
        self.consume_weekday_annotation()
        # set default time
        if not self.consume_hour():
            self.spec.clock['hour'] = DEFAULT_HOUR
            self.spec.clock['minute'] = DEFAULT_MINUTE
        self.exclude_time_range(self.consume_day)
        return self.get_index() - beginning

    def consume_hour(self):
        beginning1 = self.get_index()
        noon = False
        night_word = self.current_word()
        if night_word in EARLY_WORDS:
            self.advance()
            if night_word == u'午夜':
                self.spec.night = NIGHT_MIDNIGHT
            else:
                self.spec.night = NIGHT_EARLY
            self.spec.afternoon = False
            self.spec.clock['hour'] = 0
            self.spec.clock['minute'] = DEFAULT_MINUTE
        elif self.consume_word(u'早', u'早上', u'早晨', u'今早', u'清晨', u'清早', u'上午'):
            self.spec.afternoon = False
            self.spec.clock['hour'] = DEFAULT_HOUR
            self.spec.clock['minute'] = DEFAULT_MINUTE
        elif self.consume_word(u'中午', u'正午'):
            self.spec.afternoon = False
            noon = True
            self.spec.clock['hour'] = 12
            self.spec.clock['minute'] = DEFAULT_MINUTE
        elif self.consume_word(u'下午'):
            self.spec.afternoon = True
            self.spec.clock['hour'] = 13
            self.spec.clock['minute'] = DEFAULT_MINUTE
        elif self.consume_word(u'傍晚'):
            self.spec.afternoon = True
            self.spec.clock['hour'] = 18
            self.spec.clock['minute'] = DEFAULT_MINUTE
        elif self.consume_word(u'晚上', u'今晚'):
            self.spec.afternoon = True
            self.spec.night = NIGHT_EVENING
            self.spec.clock['hour'] = 20
            self.spec.clock['minute'] = DEFAULT_MINUTE
        # A colon after a period word still separates it from the clock
        if self.get_index() != beginning1 and self.current_word() in (u':', u'：') \
                and self.peek_next_word()[:1].isdigit():
            self.advance()

        beginning2 = self.get_index()
        hour = self.consume_digit()
        if hour is None or not self.consume_word(u'点', u'点钟', u'点整',':', u'：', u'.', u'時', u'时'):
            self.set_index(beginning2)
            return self.get_index() - beginning1
        if self.spec.night == NIGHT_LATE and 0 < hour < 6:
            self.spec.afternoon = False
        if hour < 12:
            if self.spec.afternoon or (noon and hour < 6) or (
                    self.now.hour >= 12 and not self.spec.date and not self.spec.clock
                    and not self.spec.delta and not self.spec.repeat and not self.spec.lunar):
                hour += 12
        if not (0 <= hour <= 24):
            raise ParseError(u'/:no亲，一天哪有%s小时！' % hour)
        self.spec.clock['hour'] = hour
        minute_offset = self.spec.lunar and bool(
            OFFSET_RE.match(self.current_word() + self.peek_next_word(4)))
        if minute_offset:
            # Leave it for the lunar offset check, do not read it as minutes
            self.spec.clock['minute'] = DEFAULT_MINUTE
        elif not self.consume_minute():
            self.spec.clock['minute'] = DEFAULT_MINUTE
        self.exclude_time_range(self.consume_hour)
        return self.get_index() - beginning1

    # consume_minute should not be called by parser directly
    def consume_minute(self):
        beginning = self.get_index()
        quarter = self.current_word()
        if quarter in (u'1', u'3') and self.peek_next_word() == u'刻':
            self.advance()
            self.consume_word(u'刻')
            self.spec.clock['minute'] = 15 if quarter == u'1' else 45
            return self.get_index() - beginning
        minute = self.consume_digit()
        if minute is not None:
            if not (0 <= minute <= 60):
                raise ParseError(u'/:no亲，一小时哪有%s分钟！' % minute)
            self.spec.clock['minute'] = minute
            self.consume_word(u'分', u'分钟', ':')
            self.consume_second()
        elif self.consume_word('半'):
            self.spec.clock['minute'] = 30
        return self.get_index() - beginning

    def consume_second(self):
        beginning = self.get_index()
        second = self.consume_digit()
        if second is not None:
            if self.consume_word(u'秒', u'秒钟'):
                if not (0 <= second <= 60):
                    raise ParseError(u'/:no亲，一分钟哪有%s秒！' % second)
                self.spec.clock['second'] = second
                return self.get_index() - beginning
        self.set_index(beginning)
        return 0

    def exclude_time_range(self, next_expectation):
        range_index = self.get_index()
        if self.consume_word(u'到', u'至', u'-', u'~', u'～'):
            if next_expectation():
                raise ParseError(u'/:no亲，暂不支持设置连续时间段的提醒(如:周一至周五、下午3点到5点)，请分开设置试试~')
        self.set_index(range_index)

    def consume_year_period(self):
        beginning = self.get_index()
        if self.consume_word(u'今年'):
            self.spec.delta['years'] = 0
        elif self.consume_word(u'明年'):
            self.spec.delta['years'] = 1
        elif self.consume_word(u'后年'):
            self.spec.delta['years'] = 2
        else:
            tmp = self.consume_digit()
            if tmp is not None and self.current_word() == u'年' and self.peek_next_word() in (u'后', u'以后'):
                self.spec.delta['years'] = tmp
                self.advance()
                self.consume_word(u'后', u'以后')
        if 'years' not in self.spec.delta:
            self.set_index(beginning)
            return 0
        self.consume_word(u'的')
        if self.spec.delta['years'] >= 100:
            raise ParseError(u'/:no亲，恕不能保证%s年后的服务啊！' % self.spec.delta['years'])
        self.consume_month()
        return self.get_index() - beginning

    def consume_month_period(self):
        beginning = self.get_index()
        if self.consume_word(u'下个月', u'下月'):
            self.spec.delta['months'] = 1
        elif self.current_word().isdigit():
            tmp = self.consume_digit()
            self.consume_word(u'个')
            if self.current_word() == u'月' and self.peek_next_word() in (u'后', u'以后'):
                self.spec.delta['months'] = tmp
                self.advance()
                self.consume_word(u'后', u'以后')
        if 'months' not in self.spec.delta:
            self.set_index(beginning)
            return 0
        self.consume_word(u'的')
        if self.spec.delta['months'] > 100:
            raise ParseError(u'/:no亲，%s个月跨度太大哦~' % self.spec.delta['months'])
        self.consume_day()  # 下个月五号
        return self.get_index() - beginning

    def consume_day_period(self):
        beginning = self.get_index()
        has_hour = False
        hour = DEFAULT_HOUR
        days = None
        if self.consume_word(u'今天'):
            days = 0
        elif self.consume_word(u'今早'):
            days = 0
            self.spec.afternoon = False
        elif self.consume_word(u'今晚'):
            days = 0
            self.spec.afternoon = True
            self.spec.night = NIGHT_EVENING
            hour = 20
        elif self.consume_word(u'明天', u'明日', u'明儿'):
            days = 1
        elif self.consume_word(u'明早'):
            days = 1
            self.spec.afternoon = False
        elif self.consume_word(u'明晚'):
            days = 1
            self.spec.afternoon = True
            self.spec.night = NIGHT_EVENING
            hour = 20
        elif self.consume_word(u'后天'):
            days = 2
        elif self.consume_word(u'大后天'):
            days = 3
        else:
            tmp = self.consume_digit()
            if tmp is not None and self.consume_word(u'天'):
                if self.consume_word(u'后', u'以后'):
                    days = tmp
                elif self.consume_hour_period():
                    days = tmp
                    has_hour = True
        if days is None:
            self.set_index(beginning)
            return 0
        if days > 1000:
            raise ParseError(u'/:no亲，%s天跨度太大哦~' % days)
        self.spec.delta['days'] = days
        # 明天(周四)晚上19点
        self.consume_weekday_annotation()
        # 两天后下午三点
        if not has_hour and not self.consume_hour():
            self.spec.clock['hour'] = hour
            self.spec.clock['minute'] = DEFAULT_MINUTE
        return self.get_index() - beginning

    def consume_weekday_annotation(self):
        self.consume_word(u'(', u'（')
        if self.current_tag() == WEEKDAY_TAG:
            self.advance()
            self.consume_word(u')', u'）')
        elif self.consume_word(u'周', u'星期'):
            self.consume_word(u'日', u'天') or self.consume_digit()
            self.consume_word(u')', u'）')

    def consume_weekday_period(self):
        beginning = self.get_index()
        weekday = None
        week_delta = 0

        if self.current_tag() == WEEKDAY_TAG:
            match = WEEKDAY_PHRASE.fullmatch(self.current_word())
            self.advance()
            day = match.group('day')
            if day in (u'日', u'天'):
                weekday = 6
            else:
                if day.isdigit() and self.current_word() in (u'点', u'时', u'分', u':', u'：'):
                    raise ParseError(u'/:no亲，一周哪有%s天！' % day)
                weekday = int(parse_cn_number(day)) - 1
                if not (0 <= weekday <= 5):
                    raise ParseError(u'/:no亲，一周哪有%s天！' % (weekday + 1))
        elif self.current_word().isdigit():
            tmp = self.consume_digit()
            self.consume_word(u'个')
            if self.current_word() in (u'周', u'星期', u'礼拜') and self.peek_next_word() in (u'后', u'以后'):
                week_delta = tmp
                self.advance()
                self.consume_word(u'后', u'以后')

        if weekday is not None:
            self.spec.delta['weekday'] = weekday
            self.spec.delta['days'] = 1
        elif week_delta != 0:
            if week_delta > 100:
                raise ParseError(u'/:no亲，%s星期跨度太大哦~' % week_delta)
            self.spec.delta['weeks'] = week_delta
        else:
            self.set_index(beginning)
            return 0

        if not self.consume_hour():
            self.spec.clock['hour'] = DEFAULT_HOUR
            self.spec.clock['minute'] = DEFAULT_MINUTE
        self.exclude_time_range(self.consume_weekday_period)
        return self.get_index() - beginning

    def consume_hour_period(self):
        beginning = self.get_index()
        if self.current_word().isdigit():
            tmp = self.consume_digit()
            self.consume_word(u'个')
            if (self.consume_word(u'半小时') or (self.consume_word(u'半') and self.consume_word(u'钟头'))) \
                    and self.consume_word(u'后', u'以后'):
                self.spec.delta['hours'] = tmp
                self.spec.delta['minutes'] = 30
            elif self.consume_word(u'小时', u'钟头'):
                if self.consume_word(u'后', u'以后') or self.consume_minute_period():
                    self.spec.delta['hours'] = tmp
        elif self.consume_word(u'半小时') or (self.consume_word(u'半个') and self.consume_word(u'小时', u'钟头')):
            if self.consume_word(u'后', u'以后'):
                self.spec.delta['hours'] = 0
                self.spec.delta['minutes'] = 30
        if 'hours' not in self.spec.delta:
            self.set_index(beginning)
            return 0
        if self.spec.delta['hours'] > 100:
            raise ParseError(u'/:no亲，%s小时跨度太大哦~' % self.spec.delta['hours'])
        return self.get_index() - beginning

    def consume_minute_period(self):
        beginning = self.get_index()
        minute_delta = self.consume_digit()
        if minute_delta is not None:
            if self.consume_word(u'分', u'分钟'):
                self.consume_second_period()
                self.consume_word(u'后', u'以后')
                if minute_delta > 1000:
                    raise ParseError(u'/:no亲，%s分钟跨度太大哦~' % minute_delta)
                self.spec.delta['minutes'] = minute_delta
                return self.get_index() - beginning
        elif self.consume_word(u'等会', u'一会', u'一会儿'):
            self.spec.delta['minutes'] = 10
            return self.get_index() - beginning
        self.set_index(beginning)
        return 0

    def consume_second_period(self):
        beginning = self.get_index()
        second_delta = self.consume_digit()
        if second_delta is not None:
            if self.consume_word(u'秒', u'秒钟'):
                self.consume_word(u'后', u'以后')
                if second_delta > 10000:
                    raise ParseError(u'/:no亲，%s秒跨度太大哦~' % second_delta)
                self.spec.delta['seconds'] = second_delta
                return self.get_index() - beginning
        self.set_index(beginning)
        return 0

    def consume_word(self, *words):
        if self.current_word() in words:
            self.advance()
            return 1
        return 0

    def consume_digit(self, consume=True):
        if self.current_word().isdecimal():  #NOTE: isdigit covers too much
            digit = int(self.current_word())
            if consume:
                self.advance()
            return digit
        return None

    def skip_ignored(self):
        # Do not advance, which will cause a consume
        while self.idx < len(self.words) and (
                self.words[self.idx].word.isspace() or self.words[self.idx].word in IGNORED_WORDS):
            self.words.pop(self.idx)

    def current_word(self):
        self.skip_ignored()
        return self.words[self.idx].word if self.idx < len(self.words) else ''

    def current_tag(self):
        self.skip_ignored()
        return self.words[self.idx].flag if self.idx < len(self.words) else ''

    def next_index(self, idx):
        idx += 1
        while idx < len(self.words) and (
                self.words[idx].word.isspace() or self.words[idx].word in IGNORED_WORDS):
            idx += 1
        return idx

    def peek_next_word(self, step=1):
        idx = self.idx
        word_list = []
        for _ in range(step):
            idx = self.next_index(idx)
            if idx >= len(self.words):
                break
            word_list.append(self.words[idx].word)
        return ''.join(word_list)

    def peek_next_tag(self):
        idx = self.next_index(self.idx)
        return self.words[idx].flag if idx < len(self.words) else ''

    def get_index(self):
        return self.idx

    def set_index(self, idx):
        self.idx = idx

    def has_next(self):
        return self.idx < len(self.words)

    def advance(self):
        self.idx += 1
