# coding: utf-8

import time
import random
from datetime import timedelta

from django.core.management import BaseCommand
from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.utils import DatabaseError
from django.utils import timezone
from common import wechat_client
from remind.models import Remind
from wechatpy import WeChatClientException

BATCH_SIZE = 90


class Command(BaseCommand):

    def handle(self, *args, **options):
        self.check_subscribtion()
        self.clear_unsubscribed()

    def clear_unsubscribed(self):
        # Spare users who messaged us within a day, they may have unsubscribed by mistake
        stale = get_user_model().objects.filter(subscribe=False).exclude(
            last_message_time__gte=timezone.now() - timedelta(days=1))
        try:
            with transaction.atomic():
                reminds, _ = Remind.objects.filter(owner__in=stale).delete()
                # Through the ORM, so their tokens and EOS alerts cascade
                _, deleted = stale.delete()
            print('deleted %d reminds, %d users' % (reminds, deleted.get('wechat_user.WechatUser', 0)))
        except DatabaseError as e:
            print(e)

    def check_subscribtion(self):
        start = time.time()
        user_manager = get_user_model().objects
        total_size = user_manager.count()
        updated = 0
        unsubscribed = 0
        for _ in range(10):
            offset = random.randint(0, total_size)
            user_id_list = user_manager.filter(subscribe=True, source__isnull=True).values_list('openid', flat=True)[
                           offset:offset + BATCH_SIZE]
            print(user_id_list.query)
            if len(user_id_list) == 0:
                continue
            try:
                user_info_list = wechat_client.user.get_batch(user_id_list)
            except WeChatClientException as e:
                print(e)
                continue
            for user_info in user_info_list:
                updated += user_manager.filter(openid=user_info['openid']).update(**user_manager.amend_model_params(**user_info))
                if not user_info['subscribe']:
                    unsubscribed += 1

        print('updated %d users, unsubscribed %d, cost(s): %f' % (updated, unsubscribed, time.time()-start))
