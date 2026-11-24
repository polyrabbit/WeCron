import argparse

from django.core.cache import caches
from django.core.management import BaseCommand, call_command
from django.utils import timezone


class Command(BaseCommand):
    help = 'Run a cron command on only one machine, as every machine runs the same crontab'

    def add_arguments(self, parser):
        parser.add_argument('command')
        parser.add_argument('args', nargs=argparse.REMAINDER)

    def handle(self, *args, command, **options):
        # Machines fire the same cron within the same minute, so the first to claim this hour runs it
        key = 'cron:%s:%s' % (' '.join([command, *args]), timezone.now().strftime('%Y%m%d%H'))
        if caches['cron'].add(key, True, 3600):
            call_command(command, *args)
        else:
            self.stdout.write('Skipped %s, another run already claimed this hour' % command)
