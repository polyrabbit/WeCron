# coding: utf-8
import logging
import json
import os
import re

from datetime import timedelta
from django.core.cache import cache
from django.utils import timezone
from django.contrib.auth import get_user_model
from wechatpy.replies import TextReply, TransferCustomerServiceReply, ImageReply
from wechatpy.exceptions import WeChatClientException
from pydub import AudioSegment
from pydub.exceptions import CouldntDecodeError

from common import wechat_client
from remind.models import Remind
from .todo_parser import parse, ParseError

logger = logging.getLogger(__name__)

# Only messages from users open WeChat's 48 hours window for text messages, events allow a few replies within a minute
USER_MESSAGES = frozenset(['text', 'image', 'voice', 'video', 'shortvideo', 'location', 'link'])
# WeChat drops a text message over 2048 bytes, keep a margin for the envelope
MAX_TEXT_REPLY_BYTES = 2000
TRUNCATED_MARK = '……'


def fit_text_reply(text):
    """Cut a reply down to what WeChat accepts, on line boundaries so a link is never broken"""
    if len(text.encode()) <= MAX_TEXT_REPLY_BYTES:
        return text
    budget = MAX_TEXT_REPLY_BYTES - len(TRUNCATED_MARK.encode()) - 1
    lines, size = [], 0
    for line in text.split('\n'):
        size += len(line.encode()) + 1
        if size > budget:
            break
        lines.append(line)
    lines.append(TRUNCATED_MARK)
    return '\n'.join(lines)


class WechatMessage(object):

    def __init__(self, message):
        self.message = message
        self.user = get_user_model().objects.get_or_fetch(message.source)
        if message.type in USER_MESSAGES:
            self.user.last_message_time = timezone.now()
            self.user.save(update_fields=['last_message_time'])
        self.user.activate_timezone()

    @property
    def json_msg(self):
        return json.dumps(self.message._data, ensure_ascii=False, indent=2)

    def text_reply(self, reply_str):
        return TextReply(
            content=fit_text_reply(reply_str),
            message=self.message,
        ).render()

    def handle(self):
        logger.info('Get a %s %s from %s', getattr(self.message, 'event', ''),
                    self.message.type, self.user.get_full_name())
        handler = getattr(self, 'handle_%s' % self.message.type.lower(), self.handle_unknown)
        return handler()

    def handle_event(self):
        handler = getattr(self, 'handle_%s_event' % self.message.event.lower(), self.handle_unknown_event)
        return handler()

    def handle_text(self, reminder=None):
        try:
            if not reminder:
                if re.search(r'(^eos\s*ram$)|(^ram$)', self.message.content, re.I):
                    return self.text_reply('EOS Ram价格提醒<a href="http://wecron.betacat.io/eosram/">请点击这里</a>')

                reminder = parse(self.message.content, uid=self.message.source)
                reminder.owner = self.user
                if hasattr(self.message, 'media_id'):
                    # This is a voice message
                    reminder.media_id = self.message.media_id
                reminder.save()
            reply_lines = [
                '/:ok将在%s提醒你%s' % (reminder.time_until(), reminder.event or ''),
                '\n备注: %s' % reminder.desc,
                '时间: %s' % reminder.local_time_string()
            ]
            if reminder.has_repeat():
                reply_lines.append('重复: %s' % reminder.get_repeat_text())
            # TODO: add \U0001F449 to the left of 修改
            reply_lines.append('\n' + reminder.link('修改/分享'))
            return self.text_reply('\n'.join(reply_lines))
        except ParseError as e:
            return self.text_reply(str(e))
        except (WeChatClientException, KeyError):  # TODO: refine it
            pass
        except Exception as e:  # Catch all kinds of wired errors
            logger.exception('Semantic parse error')
        if hasattr(self.message, 'media_id'):  # speech to text has a low recognition rate...
            return self.text_reply(
                '\U0001F648微信的语音转文字功能识别出来的是：\n\n“%s”\n\n'
                '是不是它又识别错了。。。要不直接发文字给我吧~' % self.message.content
            )
        return self.text_reply(
            '\U0001F648抱歉，我还只是一个比较初级的定时机器人，理解不了您刚才所说的话：\n\n“%s”\n\n'
            '或者您可以换个姿势告诉我该怎么定时，比如这样：\n\n'
            '“两个星期后提醒我去复诊”。\n'
            '“周五晚上提醒我打电话给老妈”。\n'
            '“每月20号提醒我还信用卡[捂脸]”。' % self.message.content
        )

    def welcome_text(self):
        return (
            '亲爱的 %s，欢迎使用微定时\U0001F60A\n\n'
            '这是一个从 2015 年一路维护到现在的小工具，就想帮你把该记的事都记住。\n\n'
            '直接说一句话就能创建提醒，比如“明天上午10点提醒我开会”，到点准时通知你。\n\n'
            '觉得还不错的话，欢迎把微定时推荐给亲朋好友，也欢迎各种反馈\U0001F91D\n\n'
            'PS 微定时完全开源，代码都在<a href="https://github.com/polyrabbit/WeCron">\U0001F449这里</a>，'
            '如果它帮到了你，欢迎去点个 Star 支持一下~'
            % self.user.get_full_name()
        )

    def handle_subscribe_event(self):
        self.user.subscribe = True
        self.user.save(update_fields=['subscribe'])
        return self.text_reply(self.welcome_text())

    def handle_subscribe_scan_event(self):
        if not self.user.subscribe:
            self.user.subscribe = True
            self.user.save(update_fields=['subscribe'])
            wechat_client.message.send_text(self.user.openid, self.welcome_text())
        if self.message.scene_id.isdigit():
            # legacy, when wechat doesn't support string as scene id
            subscribe_remind = Remind.objects.filter(
                id__gt='%s-0000-0000-0000-000000000000' % (hex(int(self.message.scene_id)).replace('0x', ''))
            ).order_by('id').first()
        elif self.message.scene_id == 'eos_ram_price':
            logger.info('Get an EOS ram price subscription from %s', self.user.get_full_name())
            return self.text_reply('亲爱的 %s，欢迎订阅EOS Ram价格变动提醒！\n\n'
                                   '点击<a href="http://wecron.betacat.io/eosram/">\U0001F449这里</a>'
                                   '设置你的提醒' % (self.user.get_full_name()))
        else:
            subscribe_remind = Remind.objects.filter(id=self.message.scene_id).first()
        if subscribe_remind:
            if subscribe_remind.add_participant(self.user.openid):
                logger.info('User(%s) participants a remind(%s)', self.user.get_full_name(), subscribe_remind)
            return self.handle_text(subscribe_remind)
        logger.warning('Cannot find remind from scene id %s', self.message.scene_id)
        return self.text_reply('处理不了的scene id呢: %s' % self.message.scene_id)

    handle_scan_event = handle_subscribe_scan_event

    def handle_unsubscribe_event(self):
        self.user.unsubscribe()
        return self.text_reply("Bye")

    def handle_unknown(self):
        return self.text_reply(
            '/:jj如需设置提醒，只需用语音或文字告诉我就行了，比如这样：\n\n'
            '“两个星期后提醒我去复诊”。\n'
            '“周五晚上提醒我打电话给老妈”。\n'
            '“每月20号提醒我还信用卡[捂脸]”。'
        )

    def handle_unknown_event(self):
        return self.handle_unknown()
        # return self.text_reply(
        #     'Hi %s! your %s event is\n%s' % (
        #         self.user.get_full_name(), self.message.event.lower(), self.json_msg)
        # )

    def handle_voice(self):
        # WeChat stopped sending Recognition; the 16k copy transcribes better than the 8k MediaId,
        # which stays as the fallback in case the 16k one can't be decoded
        media_16k = self.message._data.get('MediaId16K')
        self.message.content = (media_16k and speech_to_text(media_16k)) or speech_to_text(self.message.media_id)
        if not self.message.content:
            return self.text_reply(
                '\U0001F648哎呀，看起来微信的语音转文字功能又双叒叕罬蝃抽风了，请重试一遍，或者直接发文字给我~'
            )
        return self.handle_text()

    def handle_location_event(self):
        return self.text_reply('\U0001F4AA基于地理位置的提醒正在开发中，敬请期待~\n' + self.json_msg)

    handle_location = handle_location_event

    def handle_click_event(self):
        if self.message.key.lower() == 'time_remind_today':
            now = timezone.now()
            time_reminds = self.user.get_time_reminds().filter(time__date=now).order_by('time').all()
            remind_text_list = self.format_remind_list(time_reminds)
            if remind_text_list:
                return self.text_reply('/:sunHi %s, 你今天的提醒有:\n\n%s' % (self.user.get_full_name(),
                                                                              '\n'.join(remind_text_list)))
            return self.text_reply('/:coffee今天没有提醒，休息一下吧！')
        elif self.message.key.lower() == 'time_remind_tomorrow':
            tomorrow = timezone.now() + timedelta(days=1)
            time_reminds = self.user.get_time_reminds().filter(time__date=tomorrow).order_by('time').all()
            remind_text_list = self.format_remind_list(time_reminds, True)
            if remind_text_list:
                return self.text_reply('/:sunHi %s, 你明天的提醒有:\n\n%s' % (self.user.get_full_name(),
                                                                              '\n'.join(remind_text_list)))
            return self.text_reply('/:coffee明天还没有提醒，休息一下吧！')
        elif self.message.key.lower() == 'customer_service':
            logger.info('Transfer to customer service for %s', self.user.get_full_name())
            return TransferCustomerServiceReply(message=self.message).render()
        elif self.message.key.lower() == 'join_group':
            logger.info('Sending 小密圈 QR code to %s', self.user.get_full_name())
            wechat_client.message.send_text(self.user.openid, u'喜欢微定时？请加入微定时小密圈，欢迎各种反馈和建议~')
            # http://mmbiz.qpic.cn/mmbiz_jpg/U4AEiaplkjQ3olQ6WLhRNIsLxb2LD4kdQSWN6PxulSiaY0dhwrY4HUVBBYFC8xawEd6Sf4ErGLk7EZTeD094ozxw/0?wx_fmt=jpeg
            return ImageReply(message=self.message, media_id='S8Jjk9aHXZ7wXSwK1qqu2UnkQSAHid-VQv_kxNUZnMI').render()
        elif self.message.key.lower() == 'donate':
            logger.info('Sending donation QR code to %s', self.user.get_full_name())
            wechat_client.message.send_text(self.user.openid, u'好的服务离不开大家的鼓励和支持，如果觉得微定时给你的生活带来了一丝便利，'
                                                              u'请使劲儿用赞赏来支持。')
            # http://mmbiz.qpic.cn/mmbiz_png/U4AEiaplkjQ2mLxVZTECsibyWGB2Jtxs1JRvLVuEmYuW8TWvjiawPicfllfMbCxbEkUaasffkREJuG6OB4czIKpqAA/0?wx_fmt=png
            return ImageReply(message=self.message, media_id='7S0601j-TRXg9wK_KVwWO6dYbJF01T3qAeY7LZmfvss').render()
        # elif self.message.key.lower() == 'donate_geizang': # geizang is dead
        #     logger.info('Sending donation GeiZang QR code to %s', self.user.get_full_name())
        #     wechat_client.message.send_text(self.user.openid, u'好的服务离不开大家的鼓励和支持，如果觉得微定时给你的生活带来了一丝便利，'
        #                                                       u'请使劲儿用赞赏来支持。')
        #     # http://mmbiz.qpic.cn/mmbiz_png/U4AEiaplkjQ0DypiahsELePfHTh2NysKvQmqTBoqVTHabpPPJiaqg5aFunCUdVwraGMdcCo2Tz9GngWccoch3YWow/0?wx_fmt=png
        #     return ImageReply(message=self.message, media_id='S8Jjk9aHXZ7wXSwK1qqu2d1M_OVm4CoEECgdDlrG0mQ').render()
        elif self.message.key.lower() == 'add_friend':
            logger.info('Sending personal QR code to %s', self.user.get_full_name())
            wechat_client.message.send_text(self.user.openid, u'长按下面的二维码，添加作者个人微信，等你来撩~')
            # http://mmbiz.qpic.cn/mmbiz_jpg/U4AEiaplkjQ1x2YoD9GRticXvMk5iaWJCtEVuChsHecnwdfHFbiafJarWXyiaABTu4pPUKibvnJ1ZGwUF7arzCaFkArw/0?wx_fmt=jpeg
            return ImageReply(message=self.message, media_id='7S0601j-TRXg9wK_KVwWOyIpME1FMy2eBhh6z8eyWrE').render()
        return self.handle_unknown_event()

    @staticmethod
    def format_remind_list(reminds, next_run_found=False):
        now = timezone.now()
        remind_text_list = []
        for rem in reminds:
            emoji = '\U0001F552'  # Clock
            # takewhile is too aggressive
            if rem.time < now:
                emoji = '\U00002713 '  # Done
            elif not next_run_found:
                next_run_found = True
                emoji = '\U0001F51C'  # Soon
            # A title may wrap, keep every reminder on one line so the reply can be cut between them
            remind_text_list.append('%s %s - %s' %
                                    (emoji, rem.local_time_string('G:i'),
                                     rem.link(' '.join(rem.title().split()))))
        return remind_text_list


def handle_message(msg):
    # WeChat resends a push it got no reply to within 5s. An empty reply to the resend ends the retries
    # without handling the message twice; pushes without a MsgId (id 0), like clicks, pass through.
    key = 'wechat-msg:%s' % msg.id
    if msg.id and not cache.add(key, True, 60):
        logger.info('Dropped a resend of %s message %s from %s', msg.type, msg.id, msg.source)
        return ''
    try:
        return WechatMessage(msg).handle()
    except Exception:
        # Forget a failed message, so that WeChat's resend gets another try
        cache.delete(key)
        raise


def speech_to_text(media_id):
    if not media_id:
        return None
    media_url = wechat_client.media.get_url(media_id).replace('http://', 'https://')
    media_resp = wechat_client.get(media_url)
    if len(media_resp.content) == 0:
        logger.warning('Failed to download media id %s', media_id)
        return ''

    fname = 'audio.amr'
    d = media_resp.headers['content-disposition']
    matches = re.findall("filename=(.+)", d)
    if matches and len(matches) > 0:
        fname = matches[0].strip('"')
    fpath = '/tmp/' + fname
    with open(fpath, 'wb') as f:
        f.write(media_resp.content)

    try:
        audio = AudioSegment.from_file(fpath)
        # The speech API only takes 16k mono mp3
        out_file = audio.set_frame_rate(16000).set_channels(1).export(format='mp3')
        mp3_content = out_file.read()
        out_file.close()
    except CouldntDecodeError:
        logger.warning('Failed to decode media id %s', media_id)
        return ''
    finally:
        os.remove(fpath)

    submit_url = 'https://api.weixin.qq.com/cgi-bin/media/voice/addvoicetorecofortext?access_token=%s&format=mp3&voice_id=%s' % (wechat_client.access_token, media_id)
    submit_json = wechat_client.post(submit_url, files={fname: mp3_content})
    if submit_json.get('errcode') != 0 and submit_json.get('errcode') != '0':
        logger.warning('Failed to submit media id %s: %s', media_id, submit_json)
        return ''

    text_url = 'https://api.weixin.qq.com/cgi-bin/media/voice/queryrecoresultfortext?access_token=%s&voice_id=%s&lang=zh_CN' % (wechat_client.access_token, media_id)
    text_json = wechat_client.post(text_url)
    logger.info('Speech to text result of media id %s: "%s"', media_id, text_json.get('result'))
    return text_json.get('result')
