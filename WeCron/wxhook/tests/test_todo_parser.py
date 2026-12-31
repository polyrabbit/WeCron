# coding: utf-8
import unittest
from dateutil.relativedelta import relativedelta
from django.utils import timezone
from django.test import TestCase

from ..todo_parser.local_parser import LocalParser, parse_cn_number, DEFAULT_HOUR, ParseError, init_jieba
from remind.models import remind


class LocalParserTestCase(TestCase):

    @classmethod
    def setUpTestData(cls):
        init_jieba()

    def setUp(self):
        self.now = timezone.localtime(timezone.now())
        self.parser = LocalParser()
        self.parse = self.parser.parse_by_rules

    def tearDown(self):
        remind.now = timezone.now

    def test_cn_parser(self):
        test_dig = [u'九',
                    u'十一',
                    u'一百二十三',
                    u'一千二百零三',
                    u'一万一千一百零一',
                    u'99八十一'
                    ]

        result_dig = []
        for cn in test_dig:
            result_dig.append(parse_cn_number(cn))
        self.assertListEqual(result_dig, ['9', '11', '123', '1203', '11101', '9981'])

    def test_parse_failed(self):
        text = '哈哈哈哈哈哈'
        reminder = self.parse(text)
        self.assertIsNone(reminder)

    def test_parse_year(self):
        # Unknown starting should be ignored
        text = '吃吃吃2016年三月十五号下午三点四十提醒我睡觉'
        self.parser.now = self.parser.now.replace(year=2016)
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '睡觉')
        self.assertEqual(reminder.time.year, 2016)
        self.assertEqual(reminder.time.month, 3)
        self.assertEqual(reminder.time.day, 15)
        self.assertEqual(reminder.time.hour, 15)
        self.assertEqual(reminder.time.minute, 40)

    def test_parse_hour_with_implicit_morning(self):
        text = '三点四十五分钟提醒我还二百三十四块钱'
        self.parser.now = self.parser.now.replace(hour=2)
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '还234块钱')
        self.assertEqual(reminder.time.hour, 3)
        self.assertEqual(reminder.time.minute, 45)

    def test_parse_hour_with_implicit_afternoon(self):
        text = '三点四十五分钟提醒我还二百三十四块钱'
        self.parser.now = self.parser.now.replace(hour=12)
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '还234块钱')
        self.assertEqual(reminder.time.hour, 15)
        self.assertEqual(reminder.time.minute, 45)

    def test_parse_hour_with_morning(self):
        text = '早上十点提醒我发送牛轧糖'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '发送牛轧糖')
        self.assertEqual(reminder.time.hour, 10)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_hour_with_night(self):
        text = '今天晚上二十二点提醒我拿快递'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '拿快递')
        self.assertEqual(reminder.time.hour, 22)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_hour_with_night2(self):
        # 也测试分词
        text = '今晚八点半导体制冷片'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '半导体制冷片')
        self.assertEqual(reminder.time.hour, 20)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_hour_with_night_and_no_explicit_time(self):
        text = '今晚提醒我去拿合同'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '去拿合同')
        self.assertEqual(reminder.time.hour, 20)
        self.assertLessEqual(reminder.time.minute, 3)

    def test_parse_half_day(self):
        text = '10日下午八点半提醒我移动公司'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '移动公司')
        self.assertEqual(reminder.time.day, 10)
        self.assertEqual(reminder.time.hour, 20)
        self.assertEqual(reminder.time.minute, 30)

    def test_parse_minute_period(self):
        text = '一分钟后提醒我'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        # None should be returned for the default to take effect
        self.assertEqual(reminder.event, '')
        self.assertEqual(reminder.title(), '闹钟')
        self.assertEqual(reminder.time_until(), '1分钟后')
        self.assertAlmostEqual((reminder.time - self.now).seconds, 60, delta=2)

    def test_parse_second_period(self):
        text = '一分五十九秒后提醒我'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.event, '')
        self.assertEqual(reminder.title(), '闹钟')
        self.assertAlmostEqual((reminder.time - self.now).seconds, 60+59, delta=2)

    def test_parse_hour_period_with_minute(self):
        # 分后 is required here, for when HMM is True, "分后" will become a word
        text = '一小时三十分后提醒我'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '闹钟')
        self.assertAlmostEqual((reminder.time - self.now).seconds, 90 * 60, delta=2)

    def test_parse_hour_period_with_half(self):
        text = '两个半小时后提醒我'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '闹钟')
        self.assertAlmostEqual((reminder.time - self.now).seconds, 150 * 60, delta=2)

    def test_parse_hour_period_with_only_half(self):
        text = '半小时后提醒我同步'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '同步')
        self.assertAlmostEqual((reminder.time - self.now).seconds, 30 * 60, delta=2)
        self.setUp()
        text = '半个钟头后提醒我同步'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '同步')
        self.assertAlmostEqual((reminder.time - self.now).seconds, 30 * 60, delta=2)

    def test_parse_day_period(self):
        text = '明天九点58提醒秒杀流量'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '秒杀流量')
        self.assertEqual((self.now + relativedelta(days=1)).day, reminder.time.day)
        self.assertEqual(reminder.time.hour, 9)
        self.assertEqual(reminder.time.minute, 58)

    def test_parse_day_period_with_half(self):
        text = '明晚八点去看电影'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '去看电影')
        self.assertEqual((self.now + relativedelta(days=1)).day, reminder.time.day)
        self.assertEqual(reminder.time.hour, 20)
        self.assertEqual(reminder.time.minute, 0)
        self.setUp()
        reminder = self.parse(u'今晚八点去看电影')
        self.assertEqual(reminder.time.day - self.now.day, 0)
        self.assertEqual(reminder.time.hour, 20)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_middle_night(self):
        for text in ('晚上零点提醒我 我姐生日', '凌晨零点提醒我 我姐生日'):
            self.setUp()
            reminder = self.parse(text)
            self.assertEqual(reminder.desc, text)
            self.assertEqual(reminder.title(), '我姐生日')
            self.assertEqual((self.now + relativedelta(days=1)).day, reminder.time.day)
            self.assertEqual(reminder.time.hour, 0)
            self.assertEqual(reminder.time.minute, 0)

    def test_parse_with_punctuation_in_time(self):
        for text in ('明天09:30提醒我把门的报告递交上去', '明天09：30提醒我把门的报告递交上去'):
            self.setUp()
            reminder = self.parse(text)
            self.assertEqual(reminder.desc, text)
            self.assertEqual(reminder.title(), '把门的报告递交上去')
            self.assertEqual((self.now + relativedelta(days=1)).day, reminder.time.day)
            self.assertEqual(reminder.time.hour, 9)
            self.assertEqual(reminder.time.minute, 30)

    def test_parse_date_out_of_range(self):
        text = '六月三十一号'
        self.assertRaises(ParseError, self.parse, text)

    def test_parse_time_range(self):
        self.parser.now = self.parser.now.replace(year=2017)
        for text in ('2017年11月12日 11:00-12:00 安美宝一包', '星期一到星期五提醒我早上六点半起床', '三号~五号吃饭'):
            self.setUp()
            with self.assertRaises(ParseError) as cm:
                self.parse(text)
            the_exception = cm.exception
            self.assertIn('连续时间段', str(the_exception))

    def test_should_not_add_additional_12_hours(self):
        text = '12:45报加班'
        self.parser.now = self.parser.now.replace(hour=12, minute=15)
        reminder = self.parse(text)
        self.assertEqual(reminder.time.hour, 12)
        self.assertEqual(reminder.time.minute, 45)

    def test_parse_day_period_without_hour(self):
        text = '九十九天后秒杀流量'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '秒杀流量')
        self.assertAlmostEqual((reminder.time - self.now).days, 99, delta=1)
        self.assertEqual(reminder.time.hour, DEFAULT_HOUR)
        self.assertLessEqual(reminder.time.minute, 3)

    def test_parse_weekday(self):
        text = '周五下午提醒我发信息给花花'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '发信息给花花')
        self.assertEqual(reminder.time.isoweekday(), 5)
        self.assertEqual(reminder.time.hour, 13)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_todays_weekday(self):
        weekday_names = ['一', '二', '三', '四', '五', '六', '日']
        text = '周%s下午提醒我发信息给花花' % weekday_names[self.now.weekday()]
        reminder = self.parse(text)
        self.assertEqual(reminder.time.weekday(), self.now.weekday())
        self.assertAlmostEqual((reminder.time-self.now).days, 7, delta=1)

    def test_parse_weekday_period(self):
        text = '两个星期后下午提醒我发信息给花花'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '发信息给花花')
        self.assertAlmostEqual((reminder.time - self.now).days, 14, delta=1)
        self.assertEqual(reminder.time.hour, 13)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_next_weekday(self):
        text = '下个星期一提醒我吃饭。'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertGreater(reminder.time, self.now)
        self.assertLessEqual((reminder.time - self.now).days, 7)
        self.assertEqual(reminder.time.isoweekday(), 1)

    def test_parse_weekday_period_with_wrong_segmentation(self):
        for word in [u'礼拜天', u'周日', u'周天']:
            self.setUp()
            text = word + u'晚上八点半提醒我找入团申请'
            reminder = self.parse(text)
            self.assertEqual(reminder.desc, text)
            self.assertEqual(reminder.title(), '找入团申请')
            self.assertEqual(reminder.time.isoweekday(), 7)
            self.assertEqual(reminder.time.hour, 20)
            self.assertEqual(reminder.time.minute, 30)

    def test_parse_weekday_in_parentheses(self):
        text = '明天(周四)晚上19点'
        reminder = self.parse(text)
        self.assertEqual((self.now + relativedelta(days=1)).day, reminder.time.day)
        self.assertEqual(reminder.time.hour, 19)

    def test_parse_weekday_before_clock(self):
        cases = (
            (u'周一七点提醒我开会', 7),
            (u'周一7点提醒我开会', 7),
            (u'星期一八点提醒我开会', 8),
            (u'礼拜一9点提醒我开会', 9),
            (u'下周一10点提醒我开会', 10),
        )
        for text, hour in cases:
            self.setUp()
            reminder = self.parse(text)
            self.assertEqual(reminder.title(), '开会')
            self.assertEqual(reminder.time.isoweekday(), 1)
            self.assertEqual(reminder.time.hour, hour)
        self.setUp()
        reminder = self.parse(u'每周一9点提醒我开会')
        self.assertEqual(reminder.get_repeat_text(), '每周')
        self.assertEqual(reminder.time.isoweekday(), 1)
        self.assertEqual(reminder.time.hour, 9)
        for text in (u'每周 一 上午9点开会', u'每周１上午9点开会'):
            self.setUp()
            reminder = self.parse(text)
            self.assertEqual(reminder.get_repeat_text(), '每周')
            self.assertEqual(reminder.time.isoweekday(), 1)
            self.assertEqual(reminder.time.hour, 9)
        for text in (u'周八上午9点开会', u'每周9点开会', u'周七早上9点开会'):
            self.setUp()
            self.assertRaises(ParseError, self.parse, text)
        self.setUp()
        self.assertRaises(ParseError, self.parse, u'每周一至星期 五下午3点开会')
        self.setUp()
        self.assertRaises(ParseError, self.parse, u'每周一八月初一提醒我开会')

    def test_parse_month_period(self):
        text = '三个月后的早上提醒我写代码'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '写代码')
        self.assertAlmostEqual((reminder.time - self.now).days, 90, delta=2)
        self.assertAlmostEqual(reminder.time.day, self.now.day, delta=3)
        self.assertEqual(reminder.time.hour, DEFAULT_HOUR)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_month_period_with_day(self):
        text = '下个月三号早上写代码'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '写代码')
        self.assertEqual((self.now + relativedelta(months=1)).month, reminder.time.month)
        self.assertEqual(reminder.time.day, 3)
        self.assertEqual(reminder.time.hour, DEFAULT_HOUR)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_year_period_with_day(self):
        text = '明年五月十五号叫我起床'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '起床')
        self.assertEqual((self.now + relativedelta(years=1)).year, reminder.time.year)
        self.assertEqual(reminder.time.month, 5)
        self.assertEqual(reminder.time.day, 15)
        self.assertEqual(reminder.time.hour, DEFAULT_HOUR)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_word_segmentation(self):
        text = '下月5号提醒杨二所还1600，刀正英1900'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '杨2所还1600，刀正英1900')
        self.assertEqual((self.now + relativedelta(months=1)).month, reminder.time.month)
        self.assertEqual(reminder.time.day, 5)
        self.assertEqual(reminder.time.hour, DEFAULT_HOUR)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_with_stop_words(self):
        text = '11月19号 的8点？，。  的   团费'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '团费')
        self.assertEqual(reminder.time.month, 11)
        self.assertEqual(reminder.time.day, 19)
        self.assertEqual(reminder.time.hour, 8)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_date_without_explict_ending(self):
        text = '%s-12-16 09:10:00' % self.now.year
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.time.year, self.now.year)
        self.assertEqual(reminder.time.month, 12)
        self.assertEqual(reminder.time.day, 16)
        self.assertEqual(reminder.time.hour, 9)
        self.assertEqual(reminder.time.minute, 10)

    def test_parse_repeat_year(self):
        text = '每年1月22号生日'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '生日')
        self.assertEqual(reminder.get_repeat_text(), '每年')
        self.assertEqual(reminder.time.month, 1)
        self.assertEqual(reminder.time.day, 22)
        self.assertEqual(reminder.time.hour, DEFAULT_HOUR)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_nongli(self):
        for text in ('每年阴历八月初九提醒我生日', '每年农历八月初九提醒我生日'):
            self.setUp()
            reminder = self.parse(text)
            self.assertEqual(reminder.get_repeat_text(), '每年农历八月初九')
            self.assertEqual(reminder.rule['date']['month'], 8)
            self.assertEqual(reminder.rule['date']['day'], 9)

    def test_parse_lunar_new_year_day(self):
        text = u'每年大年初一七点提醒我领红包'
        reminder = self.parse(text)
        self.assertEqual(reminder.title(), '领红包')
        self.assertEqual(reminder.get_repeat_text(), '每年农历正月初一')
        self.assertEqual(reminder.rule['date'], {'month': 1, 'day': 1, 'leap': False})
        self.assertEqual(reminder.rule['clock'], '07:00:00')

    def test_parse_repeat_no_need_reschedule(self):
        text = '每月20号提醒我还信用卡'
        _now = remind.now()
        remind.now = lambda: _now.replace(day=1)
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '还信用卡')
        self.assertEqual(reminder.get_repeat_text(), '每月')
        self.assertEqual(self.now.month, reminder.time.month)
        self.assertEqual(reminder.time.day, 20)
        self.assertEqual(reminder.time.hour, DEFAULT_HOUR)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_repeat_with_reschedule(self):
        text = '每月20号提醒我还信用卡'
        _now = remind.now()
        remind.now = lambda: _now.replace(day=21)
        reminder = self.parse(text)
        self.assertEqual(reminder.get_repeat_text(), '每月')
        self.assertEqual((self.now + relativedelta(months=1)).month, reminder.time.month)

    def test_parse_repeat_day(self):
        text = '每天晚上8点'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.get_repeat_text(), '每天')
        self.assertEqual(reminder.time.hour, 20)
        self.assertEqual(reminder.time.minute, 0)

    def test_parse_ignored_words(self):
        text = '明早10点中意'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.title(), '中意')
        self.assertEqual(reminder.time.hour, 10)

    def test_parse_o_clock(self):
        for text in ('请提醒我13点钟坐高铁', '请提醒我13点整坐高铁'):
            self.setUp()
            reminder = self.parse(text)
            self.assertEqual(reminder.desc, text)
            self.assertEqual(reminder.title(), '坐高铁')
            self.assertEqual(reminder.time.hour, 13)

    def test_parse_repeat_day_with_implict_afternoon(self):
        text = '每天七点半提醒我起床'
        reminder = self.parse(text)
        self.assertEqual(reminder.get_repeat_text(), '每天')
        self.assertEqual(reminder.time.hour, 7)

    def test_parse_repeat_week(self):
        self.parser.now = self.parser.now.replace(hour=20)
        for text in ('每两周一10点', '每两周周一上午10点', '每两周的周一上午10点'):
            self.setUp()
            reminder = self.parse(text)
            self.assertEqual(reminder.desc, text)
            self.assertEqual(reminder.get_repeat_text(), '每2周')
            self.assertEqual(reminder.time.hour, 10)
            self.assertEqual(reminder.time.minute, 0)

    # @unittest.skip("Hourly repeat not supported")
    def test_parse_repeat_hour(self):
        text = '每23个小时'
        reminder = self.parse(text)
        self.assertEqual(reminder.desc, text)
        self.assertEqual(reminder.get_repeat_text(), '每23小时')
        self.assertEqual((self.now + relativedelta(hours=23)).hour, reminder.time.hour)
        self.assertEqual(reminder.time.minute, self.now.minute)

    def test_parse_repeat_with_throttle(self):
        for text in ('每分钟提醒我一次', '每两小时'):
            self.setUp()
            self.assertRaises(ParseError, self.parse, text)
