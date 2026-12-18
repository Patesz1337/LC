"""Larkinor Center. Alapból csak próba, íráshoz --eles szükséges."""
import hashlib
import html
import json
import re
import sys
import time
from datetime import date, datetime, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parent
DATA = ROOT / 'data.json'
NAMES = ROOT / 'egyedi_nevek_teljes.json'
STATE = ROOT / 'haladas.json'
BAD = ROOT / 'rossz_nevek.json'
PROBE = 'AudiRS4'
BASE = 'https://l1.larkinor.hu/cgi-bin/larkinor?oldalTipus=otKarakterlap&melyik='
FIELDS = dict(line.split(' ', 1) for line in """ero Erő
iq IQ
ugyesseg Ügyesség
kitartas Kitartás
szerencse Szerencse
szint Tapasztalati szint
gyorsasag Gyorsaság
elet Életpont
varazs Varázspont
bank Pénz bankban
piac Pénz piacon
katt Klikkszám
tpkatt Tp/Katt
fsza Szúró-vágó fegyverszaki
fszb Ütő-zúzó fegyverszaki
fszc Távolsági fegyverszaki
magia Mágia
rablas Rablás
lopas Lopás
zsebeles Zsebelés
kuldi Teljesített küldetés
kovacs Kovácsolás
monszt Monsztalogia
hnp Hírnév-pont
irtas Megölt démonok
toltes Feltöltéspontok
epitok Építéspontok
hoditok Kiirtott sereg
katt_tarolo Kattintás tárolóban
szornyek Megismert szörnyek száma""".splitlines())


def parse(raw, name):
    text = raw.decode('iso-8859-2')
    if 'Hiányzik a karakter, vagy rossz adatokat adtál meg' in text:
        return None
    cells = {}
    for td in re.findall(r'<td\b[^>]*>(.*?)</td>', text, re.S | re.I):
        cell = ' '.join(html.unescape(re.sub('<[^>]+>', ' ', td)).split())
        key, _, value = cell.partition(':')
        cells[key.strip()] = value.strip()
    if cells.get('Név') != ' '.join(name.split()):
        raise ValueError('eltérő név vagy ismeretlen oldal')
    row = {'nev': name}
    for key, label in FIELDS.items():
        value = cells.get(label, '').split('(')[0].strip()
        if not re.fullmatch(r'-?\d+(?: \d{3})*', value):
            raise ValueError(label)
        row[key] = int(value.replace(' ', ''))
    tp = re.fullmatch(r'([\d ]+)\(\s*(\d+)\s*%\s*\)', cells.get('+TP', cells.get('TP', '')))
    if not tp:
        raise ValueError('TP')
    row.update(tp=int(tp[1].replace(' ', '')), tp_szazalek=int(tp[2]))
    return row


class RosszNev(Exception):
    """Csak erre a névre ad 403-at a játék, a többire működik."""


def jo_nev_megy():
    url = BASE + quote(PROBE, safe="!*'()", encoding='iso-8859-2')
    try:
        with urlopen(url, timeout=20) as response:
            return b'403 Forbidden' not in response.read(500000)
    except (HTTPError, OSError, EOFError):
        return False


def load_bad():
    if not BAD.exists():
        return {}
    data = json.loads(BAD.read_text(encoding='utf8'))
    if not isinstance(data, dict) or not all(isinstance(k, str) and isinstance(v, str) for k, v in data.items()):
        raise SystemExit('Hibás rossz_nevek.json')
    return data


def ujra_kell(day):
    return (datetime.now(timezone.utc).date() - date.fromisoformat(day)).days >= 7


def fetch(name):
    url = BASE + quote(name, safe="!*'()", encoding='iso-8859-2')
    for attempt in range(3):
        try:
            with urlopen(url, timeout=20) as response:
                raw = response.read(500000)
            if b'403 Forbidden' in raw:
                raise HTTPError(url, 403, 'Forbidden', {}, None)
            return parse(raw, name)
        except HTTPError as exc:
            if exc.code == 403 and name != PROBE and jo_nev_megy():
                raise RosszNev(name)
            if exc.code in (403, 429):
                delay = exc.headers.get('Retry-After', '')
                wait = max(120, int(delay) if delay.isdigit() else 0)
                if attempt or wait > 900 or (delay and not delay.isdigit()):
                    raise SystemExit('Tartós korlátozás, a gyűjtés leállt.')
                print(f'HTTP {exc.code}, {wait} másodperc szünet', flush=True)
                time.sleep(wait)
                continue
            if attempt == 2:
                raise
        except (OSError, EOFError):
            if attempt == 2:
                raise
        time.sleep(5 * (attempt + 1))


def save(file, obj):
    tmp = file.with_suffix('.tmp')
    tmp.write_text(json.dumps(obj, ensure_ascii=False, separators=(',', ':')) + '\n', encoding='utf8')
    tmp.replace(file)


def now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds').replace('+00:00', 'Z')


def main(live):
    names = json.loads(NAMES.read_text(encoding='utf-8-sig'))
    if not isinstance(names, list) or not names or not all(isinstance(n, str) and n.strip() for n in names):
        raise SystemExit('Hibás névlista')
    if len(set(names)) != len(names):
        raise SystemExit('Ismétlődő név a listában')
    for name in names:
        name.encode('iso-8859-2')
    previous = json.loads(DATA.read_text(encoding='utf8'))['karakterek']
    old = {r['nev']: r for r in previous}
    print(f'{len(names)} név, {len(old)} korábbi rekord', flush=True)
    if not live:
        for name in ['AudiRS4', '*FöldKupac*', '(:Házhoz Megy:)', '675', 'Altunie']:
            row = fetch(name)
            if not row or set(row) != set(previous[0]):
                raise SystemExit('Eltérő adatszerkezet')
            print(name, len(row)-1, 'mező', row['szint'], flush=True)
            time.sleep(0.1)
        return
    if len(old) != len(previous) or not set(old).issubset(names):
        raise SystemExit('Korábbi név hiányzik a listából vagy ismétlődik az adatbázisban')
    signature = hashlib.sha256(NAMES.read_bytes() + DATA.read_bytes()).hexdigest()
    state = dict(signature=signature, start=now(), rows={})
    if STATE.exists() and 0 <= time.time()-STATE.stat().st_mtime < 18*3600:
        cached = json.loads(STATE.read_text(encoding='utf8'))
        if cached['signature'] == signature and time.time()-datetime.fromisoformat(cached['start']).timestamp() < 18*3600:
            state = cached
    rows = state['rows']
    bad = load_bad()
    bad.update(state.setdefault('rossz', {}))
    today = datetime.now(timezone.utc).date().isoformat()
    print(f'Folytatás innen: {len(rows)}, rossz nevek: {len(bad)}', flush=True)
    errors = consecutive = 0
    started = time.monotonic()
    try:
        for i, name in enumerate(names, 1):
            if name in rows:
                continue
            if name in bad and not ujra_kell(bad[name]):
                continue
            if time.monotonic()-started > 5*3600:
                raise SystemExit('Időkeret elérve, újraindítással folytatható')
            time.sleep(0.2)
            try:
                rows[name] = fetch(name)
                consecutive = 0
                bad.pop(name, None)
                state['rossz'].pop(name, None)
            except RosszNev:
                rows[name] = None
                bad[name] = state['rossz'][name] = today
                print(f'{i}. rossz név (403): {name!r}', flush=True)
            except (OSError, EOFError, ValueError) as exc:
                errors += 1
                consecutive += 1
                print(f'{i}. lekérés hibás: {exc}', flush=True)
                if consecutive >= 5 or errors >= 100:
                    raise SystemExit('Túl sok hiba, nincs közzététel')
            if i % 500 == 0:
                save(STATE, state)
                print(f'{i}/{len(names)}, hibák: {errors}', flush=True)
    finally:
        save(STATE, state)
    fresh = {n:r for n,r in rows.items() if r}
    retained = {n for n in set(old)-set(fresh) if n not in bad}
    print(f'Friss: {len(fresh)}, megőrzött: {len(retained)}, rossz nevek: {len(bad)}, hibák: {errors}')
    if not fresh or len(retained) > 0.01*len(old) or errors > 0.01*len(names):
        raise SystemExit('Túl sok hiányzó adat, a régi toplista marad')
    output = [fresh.get(n) or old.get(n) for n in names if n in fresh or n in old]
    save(BAD, dict(sorted(bad.items())))
    save(DATA, dict(frissitve_tol=state['start'], frissitve_ig=now(), karakterek=output))


if __name__ == '__main__':
    main(sys.argv[1:] == ['--eles'])
