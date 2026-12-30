import json
import time
from django.core.management.base import BaseCommand, CommandError
from django.db import close_old_connections
from operations.directory_access import config as access_config, notify, process_leases
from operations.vpn_groupware import sync_approvals


class Command(BaseCommand):
    help = 'Sync groupware VPN approvals, preview/apply VPN start/expiry membership, and send queued access notices.'

    def add_arguments(self, parser):
        parser.add_argument('--apply', action='store_true')
        parser.add_argument('--mail-only', action='store_true', help='Send access/recovery notifications without applying VPN groups.')
        parser.add_argument('--no-gw', action='store_true', help='Skip groupware approval sync during --apply.')
        parser.add_argument('--watch', action='store_true')
        parser.add_argument('--interval', type=int, default=300)

    def handle(self, *args, **options):
        if options['interval'] < 60:
            raise CommandError('interval은 60초 이상입니다.')
        try:
            while True:
                close_old_connections()
                result = {}
                if not options['mail_only']:
                    if options['apply'] and not options['no_gw'] and access_config('GW_URL') and (access_config('GW_COOKIE') or access_config('GW_USERNAME')):
                        try:
                            gw_report = sync_approvals(dry_run=False)
                            result['groupware'] = {k: v for k, v in gw_report.items() if k != 'items'}
                        except Exception as error:
                            result['groupware_error'] = type(error).__name__
                    result['leases'] = process_leases(options['apply'])
                if options['apply'] or options['mail_only']:
                    result['mail'] = notify()
                self.stdout.write(json.dumps(result, ensure_ascii=False))
                if not options['watch']:
                    break
                time.sleep(options['interval'])
        except KeyboardInterrupt:
            self.stdout.write('VPN 처리를 종료했습니다.')
