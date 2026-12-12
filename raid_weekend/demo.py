"""Send the four sample raid messages to the operator's private WA_TARGET."""
import os
import re
from datetime import timedelta

import requests

import notify
from cwl.config import ROOT, load_dotenv
from cwl.war import parse_api_time

from . import messages


def _sample_messages():
    start = parse_api_time('20261211T070000Z')
    end = start + timedelta(days=3)
    clan = 'Klan Contoh #RAID'
    roster = {'#A': 'Archer', '#B': 'Barbarian', '#C': 'Wizard', '#D': 'Valkyrie',
              '#E': 'P.E.K.K.A', '#F': 'Hog Rider', '#G': 'Minion', '#H': 'Witch'}

    def member(tag, attacks, gold, bonus=0):
        return {'tag': tag, 'name': roster[tag], 'attacks': attacks, 'attackLimit': 5,
                'bonusAttackLimit': bonus, 'capitalResourcesLooted': gold}

    mid = {'#A': member('#A', 3, 12500, 1), '#B': member('#B', 2, 9700),
           '#C': member('#C', 6, 24300, 1)}
    late = {**mid, '#A': member('#A', 5, 21000, 1), '#D': member('#D', 4, 18900, 1),
            '#E': member('#E', 5, 20500), '#F': member('#F', 3, 16400, 1)}
    final = {**late, '#A': member('#A', 6, 25000, 1), '#D': member('#D', 6, 28800, 1)}
    return (('mulai', messages.started(clan, start, end)),
            ('H-18 jam', messages.reminder(clan, end, 18 * 3600, mid, roster)),
            ('H-1 jam', messages.reminder(clan, end, 3600, late, roster)),
            ('selesai', messages.ended(clan, end, final, roster)))


def run(*, dry_run=False):
    load_dotenv(ROOT / '.env')
    target = os.environ.get('WA_TARGET', '').strip()
    if not re.fullmatch(r'[1-9][0-9]{6,14}(?:@s\.whatsapp\.net)?', target):
        raise ValueError('WA_TARGET harus nomor WhatsApp pribadi dengan kode negara (tanpa +), bukan grup.')
    failed = []
    for label, body in _sample_messages():
        text = '*🧪 TES v3.0 — DATA SIMULASI*\n\n' + body
        if dry_run:
            print(f'----- DRY RUN {label} → WA_TARGET -----\n{text}')
            continue
        try:
            response = notify.send_whatsapp(text, number=target)
            if isinstance(response, dict) and response.get('status') == 'ERROR':
                raise RuntimeError('Evolution API melaporkan ERROR.')
        except (requests.RequestException, RuntimeError, ValueError):
            failed.append(label)
        else:
            print(f'Tes raid {label}: diterima Evolution untuk WA_TARGET.')
    if failed:
        raise ValueError(f'Evolution tidak mengonfirmasi tes raid: {", ".join(failed)}.')
