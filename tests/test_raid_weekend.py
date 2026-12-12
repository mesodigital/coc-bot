import io
import os
import sys
import unittest
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import timedelta
from unittest.mock import Mock, patch

import app_config
import coc
import monitor
from cwl.war import parse_api_time
from raid_weekend import cycle, demo, messages

START_TEXT = '20261211T070000Z'
END_TEXT = '20261214T070000Z'
START = parse_api_time(START_TEXT)
END = parse_api_time(END_TEXT)
DM = '628123456789'
GROUP = '120000000000000001@g.us'


def member(tag, attacks, gold, bonus=0):
    return {'tag': tag, 'name': tag, 'attacks': attacks, 'attackLimit': 5,
            'bonusAttackLimit': bonus, 'capitalResourcesLooted': gold}


class RaidCycleTests(unittest.TestCase):
    def setUp(self):
        self.settings = app_config.RaidClan('#RAID', (GROUP,), (18 * 3600, 3600), 600)
        self.client = Mock()
        self.raid = {'state': 'ongoing', 'startTime': START_TEXT, 'endTime': END_TEXT,
                     'members': [member('Archer', 3, 10000, 1), member('Giant', 5, 15000)],
                     'totalAttacks': 8}
        self.client.get_raid_seasons.return_value = {'items': [self.raid]}
        self.client.get_clan.return_value = {'name': 'Contoh', 'memberList': [
            {'tag': name, 'name': name} for name in ('Archer', 'Giant', 'Wizard')]}
        patches = ExitStack()
        self.addCleanup(patches.close)
        self.outbox = patches.enter_context(patch.object(cycle, 'deliveries'))
        self.storage = patches.enter_context(patch.object(cycle, 'storage'))

    def published(self):
        args, kw = self.outbox.publish.call_args
        self.assertEqual(args[:3], ('raid', '#RAID', (START,)))
        self.assertEqual(args[4], (GROUP,))
        return args[3], kw['expires_at'], args[5]()

    def test_start_and_exact_reminder_boundaries(self):
        h18, h1 = END - timedelta(hours=18), END - timedelta(hours=1)
        for now, kind, expiry in ((START, 'started', h18), (h18, 'reminder:64800', h1),
                                  (h1, 'reminder:3600', END)):
            with self.subTest(kind=kind):
                self.outbox.reset_mock()
                cycle.run_cycle(self.client, self.settings, now=now)
                self.outbox.publish.assert_called_once()
                got, expires, body = self.published()
                self.assertEqual((got, expires), (kind, expiry))
                if kind.startswith('reminder:'):
                    self.assertIn('Wizard', body)
                    self.assertIn('Archer — sisa 3 attack', body)
                    self.assertNotIn('Giant', body)
        self.storage.save_roster.assert_called_with(
            '#RAID', START, h1, {'Archer': 'Archer', 'Giant': 'Giant', 'Wizard': 'Wizard'})

    def test_final_waits_for_ended_and_uses_saved_roster(self):
        cycle.run_cycle(self.client, self.settings, now=END)
        self.outbox.publish.assert_not_called()
        self.raid['state'] = 'ended'
        self.storage.load_roster.return_value = {'Archer': 'Archer', 'Wizard': 'Wizard'}
        cycle.run_cycle(self.client, self.settings, now=END + timedelta(minutes=3))
        kind, expires, body = self.published()
        self.assertEqual((kind, expires), ('ended', END + cycle.SUMMARY_WINDOW))
        self.assertIn('• Wizard', body)
        self.assertLess(body.index('1. Giant'), body.index('2. Archer'))
        self.client.get_clan.assert_not_called()

    def test_no_end_notification_for_stale_raid(self):
        self.raid['state'] = 'ended'
        cycle.run_cycle(self.client, self.settings, now=END + cycle.SUMMARY_WINDOW)
        self.outbox.publish.assert_not_called()
        self.storage.load_roster.assert_not_called()

    def test_missing_roster_and_dry_run_do_not_write_storage(self):
        self.client.get_clan.side_effect = coc.ApiError('unavailable')
        with self.assertLogs('coc-bot', level='WARNING'):
            cycle.run_cycle(self.client, self.settings, dry_run=True, now=END - timedelta(hours=1))
        self.assertEqual(self.storage.mock_calls, [])
        self.assertIn('Daftar anggota tidak tersedia', self.published()[2])
        self.assertIn('Archer — sisa 3 attack', self.published()[2])

    def test_incomplete_attacks_do_not_publish_final(self):
        self.raid.update(state='ended', totalAttacks=100)
        with self.assertRaisesRegex(ValueError, 'tidak sesuai'):
            cycle.run_cycle(self.client, self.settings, now=END)
        self.outbox.publish.assert_not_called()

    def test_top_five_sorted_by_gold_with_stable_ties(self):
        players = {str(i): member(f'P{i}', 3, 10000 + (i // 2) * 1000) for i in range(8)}
        body = messages.ended('#RAID', END, players, None)
        self.assertIn('Roster saat raid aktif tidak tersedia', body)
        self.assertIn('1. P6 — 13.000 Capital Gold', body)
        self.assertIn('2. P7 — 13.000 Capital Gold', body)
        self.assertIn('5. P2 — 11.000 Capital Gold', body)
        self.assertNotIn('6. P3', body)

    def test_raid_api_uses_encoded_clan_tag_and_latest_entry(self):
        client = coc.CocClient(token='test')
        with patch.object(client, '_get') as request:
            client.get_raid_seasons('#RAID')
        request.assert_called_once_with('/clans/%23RAID/capitalraidseasons?limit=1')


class RaidConfigAndDemoTests(unittest.TestCase):
    def test_config_routes_default_custom_and_disabled(self):
        clans = {'clans': [dict(tag=f'#TAG{i}', classic_war=False, cwl=False,
                                whatsapp_groups=[GROUP], **fields)
                           for i, fields in enumerate(({'raid_weekend': True},
                                                       {'raid_weekend': True, 'raid_reminder_hours': []},
                                                       {}))]}
        with patch.dict(os.environ, clear=True):
            config = app_config._file_config(clans)
        self.assertEqual([r.reminder_seconds for r in config.raid], [(64800, 3600), ()])
        self.assertEqual(config.routes, {('raid', '#TAG0'): (GROUP,), ('raid', '#TAG1'): (GROUP,)})

    def test_raid_only_monitor_migrates_and_flushes_group_route(self):
        settings = app_config.RaidClan('#RAID', (GROUP,), (64800, 3600), 600)
        routes = {('raid', '#RAID'): (GROUP,)}
        config = app_config.AppConfig((), (), False, routes, DM, (settings,))
        client = Mock()
        with ExitStack() as patches:
            schema = patches.enter_context(patch.object(monitor.db, 'init_schema'))
            raid_schema = patches.enter_context(patch.object(monitor.raid_storage, 'init_schema'))
            outbox_schema = patches.enter_context(patch.object(monitor.deliveries, 'init_schema'))
            poll = patches.enter_context(patch.object(monitor, 'run_raid_cycle'))
            flush = patches.enter_context(patch.object(monitor.deliveries, 'flush'))
            monitor._init_schema(config)
            monitor._run_monitor(client, config, once=True, dry_run=False)
        schema.assert_called_once_with()
        raid_schema.assert_called_once_with()
        outbox_schema.assert_called_once_with()
        poll.assert_called_once_with(client, settings, dry_run=False)
        flush.assert_called_once_with(routes)

    def test_cli_sends_four_messages_only_to_dm_without_monitor_config(self):
        with (patch.object(demo, 'load_dotenv'), patch.object(monitor, 'load_config') as config,
              patch.dict(os.environ, {'WA_TARGET': DM, 'GROUP_TARGET': GROUP}, clear=True),
              patch.object(sys, 'argv', ['monitor.py', '--test-raid-notify']),
              patch.object(demo.notify, 'send_whatsapp') as send, redirect_stdout(io.StringIO())):
            monitor.main()
        config.assert_not_called()
        self.assertEqual(send.call_count, 4)
        expected = (('Dimulai', '🎉🏰'), ('H-18 Jam', '💪 Masih ada waktu'),
                    ('H-1 Jam', '🔥 Kesempatan terakhir'), ('Raid Weekend Selesai', '🥇 1.'))
        for call, (heading, accent) in zip(send.call_args_list, expected):
            self.assertEqual(call.kwargs, {'number': DM})
            self.assertIn(heading, call.args[0])
            self.assertIn(accent, call.args[0])
            self.assertIn('DATA SIMULASI', call.args[0])

    def test_group_target_is_rejected_even_if_legacy_group_is_configured(self):
        with (patch.object(demo, 'load_dotenv'), patch.dict(os.environ, {
                  'WA_TARGET': GROUP, 'GROUP_TARGET': GROUP}, clear=True),
              patch.object(sys, 'argv', ['monitor.py', '--test-raid-notify']),
              patch.object(demo.notify, 'send_whatsapp') as send,
              redirect_stderr(io.StringIO()), self.assertRaises(SystemExit)):
            monitor.main()
        send.assert_not_called()

    def test_dry_run_previews_all_four_and_sends_none(self):
        output = io.StringIO()
        with (patch.object(demo, 'load_dotenv'), patch.dict(os.environ, {'WA_TARGET': DM}, clear=True),
              patch.object(demo.notify, 'send_whatsapp') as send, redirect_stdout(output)):
            demo.run(dry_run=True)
        send.assert_not_called()
        self.assertEqual(output.getvalue().count('DATA SIMULASI'), 4)
        self.assertNotIn(DM, output.getvalue())
