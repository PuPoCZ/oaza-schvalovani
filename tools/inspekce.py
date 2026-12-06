#!/usr/bin/env python3
"""Správa appky Nápravy po inspekci MPSV z příkazové řádky (REST API Firestore).

Klíč se bere z proměnné INSP_KLIC, ze souboru ~/.config/oaza-inspekce/klic nebo z --klic.
Tickety jsou jen v databázi (texty jsou citlivé, do repozitáře nepatří). Jen standardní knihovna.

  inspekce.py stav [--kdo JMENO] [--vse]      otevřené tickety podle lhůty
  inspekce.py detail ID                        jeden ticket jako JSON
  inspekce.py nastav ID [--stav novy|resi|hotovo] [--kdo JMENO] [--termin RRRR-MM-DD] [--pozn TEXT]
                     [--z vysoka|stredni|nizka] [--spl RRRR-MM-DD] [--vyj TEXT]   závažnost, datum plnění, ve kterém vyjádření
  inspekce.py komentar ID TEXT                 přidá komentář (jméno z --jmeno)
  inspekce.py krok ID N [--ne]                 odškrtne krok N (od 1), --ne ho vrátí
  inspekce.py doruceno RRRR-MM-DD              datum doručení protokolu (z něj se počítají lhůty)
  inspekce.py nahraj SOUBOR                    nahraje tickety z JSON (stejné ID přepíše)
  inspekce.py dopln SOUBOR --pole cit,z        u existujících ticketů doplní jen vybraná pole, stav a postup nechá
  inspekce.py export [SOUBOR]                  záloha všech dat do JSON
"""
import argparse, json, os, sys, urllib.error, urllib.parse, urllib.request
from datetime import datetime, timezone

API_KEY = 'AIzaSyDowhduH6_0zkbfVn_VDKVS3Ztz6XJqjto'
BASE = 'https://firestore.googleapis.com/v1/projects/oaza-luzka/databases/(default)/documents'
ROOT = 'oaza_inspekce'
KEYS = ['t', 'o', 'zj', 'p', 'l', 'prest', 'z', 'd', 'cit', 'k', 'dok', 'stav', 'kdo', 'pozn', 'kom', 'termin', 'spl', 'vyj', 'hist', 'upr']
ZAV = {'vysoka': 'vysoká', 'stredni': 'střední', 'nizka': 'nízká'}
STAVY = {'novy': 'K řešení', 'resi': 'Řeší se', 'hotovo': 'Hotovo', 'vyjadreno': 'Vyjádřeno'}
DONE = ('hotovo', 'vyjadreno')
PORADI = ['hned', '30', '60', '120', 'bez']


def now():
    return datetime.now(timezone.utc).strftime('%Y-%m-%dT%H:%M:%S.000Z')


def klic(a):
    k = a.klic or os.environ.get('INSP_KLIC')
    if not k:
        p = os.path.expanduser('~/.config/oaza-inspekce/klic')
        if os.path.exists(p): k = open(p).read().strip()
    if not k: sys.exit('Chybí klíč: nastavte INSP_KLIC, soubor ~/.config/oaza-inspekce/klic nebo --klic.')
    return k


def dec(v):
    if 'stringValue' in v: return v['stringValue']
    if 'integerValue' in v: return int(v['integerValue'])
    if 'doubleValue' in v: return float(v['doubleValue'])
    if 'booleanValue' in v: return v['booleanValue']
    if 'nullValue' in v: return None
    if 'arrayValue' in v: return [dec(x) for x in v['arrayValue'].get('values', [])]
    if 'mapValue' in v: return {k: dec(x) for k, x in v['mapValue'].get('fields', {}).items()}
    raise ValueError(v)


def enc(v):
    if isinstance(v, bool): return {'booleanValue': v}
    if isinstance(v, int): return {'integerValue': str(v)}
    if isinstance(v, float): return {'doubleValue': v}
    if isinstance(v, str): return {'stringValue': v}
    if v is None: return {'nullValue': None}
    if isinstance(v, list): return {'arrayValue': {'values': [enc(x) for x in v]}}
    if isinstance(v, dict): return {'mapValue': {'fields': {k: enc(x) for k, x in v.items()}}}
    raise ValueError(v)


def req(method, path, body=None, params=None):
    q = {'key': API_KEY, **(params or {})}
    url = f'{BASE}/{path}?{urllib.parse.urlencode(q, doseq=True)}'
    r = urllib.request.Request(url, data=json.dumps(body).encode() if body is not None else None, method=method,
                               headers={'Content-Type': 'application/json'})
    try:
        with urllib.request.urlopen(r, timeout=30) as resp:
            raw = resp.read()
            return json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        if e.code == 404 and method == 'GET': return None
        msg = e.read().decode(errors='replace')
        if e.code == 403: sys.exit('Přístup odepřen: klíč neplatí, nebo data neodpovídají pravidlům.\n' + msg[:400])
        if e.code in (400, 409) and 'precondition' in msg.lower(): sys.exit('Data se mezitím změnila, zkuste příkaz znovu.')
        sys.exit(f'Chyba {e.code}: {msg[:600]}')


def load_all(k):
    out, token = {}, None
    while True:
        params = {'pageSize': 300, **({'pageToken': token} if token else {})}
        r = req('GET', f'{ROOT}/{k}/tickety', params=params) or {}
        for d in r.get('documents', []):
            out[d['name'].rsplit('/', 1)[1]] = {f: dec(v) for f, v in d.get('fields', {}).items()}
        token = r.get('nextPageToken')
        if not token: return out


def clean(x):
    kroky = [{'t': s, 'h': False} if isinstance(s, str) else {kk: vv for kk, vv in s.items() if kk in ('t', 'h', 'kdo', 'kdy')} for s in x.get('k', [])]
    return {'t': x.get('t', ''), 'o': x.get('o', ''), 'zj': x.get('zj', ''), 'p': x.get('p', 'bez'), 'l': x.get('l', 'bez'),
            'prest': bool(x.get('prest')), 'z': x.get('z') if x.get('z') in ZAV else 'stredni', 'd': x.get('d', ''), 'cit': x.get('cit', ''),
            'k': kroky, 'dok': x.get('dok', ''), 'stav': x.get('stav') or 'novy', 'kdo': x.get('kdo', ''), 'pozn': x.get('pozn', ''), 'kom': x.get('kom') or [], 'vyj': x.get('vyj', ''),
            'termin': x.get('termin', ''), 'spl': x.get('spl', ''), 'hist': x.get('hist') or [], 'upr': now()}


def set_stav(c, s):
    # Při přesunu do Hotovo se doplní datum plnění, při návratu se smaže (stejně jako v appce).
    if s in DONE and not c['spl']: c['spl'] = now()[:10]
    if s not in DONE: c['spl'] = ''
    c['stav'] = s


def update(k, tid, fn, co, kdo):
    path = f'{ROOT}/{k}/tickety/{tid}'
    r = req('GET', path)
    if not r: sys.exit(f'Ticket {tid} neexistuje.')
    cur = clean({f: dec(v) for f, v in r.get('fields', {}).items()})
    fn(cur)
    co = co() if callable(co) else co
    cur['hist'] = (cur['hist'] + [{'t': now(), 'kdo': kdo, 'co': co}])[-300:]
    cur['upr'] = now()
    req('PATCH', path, {'fields': {f: enc(cur[f]) for f in KEYS}}, {'currentDocument.updateTime': r['updateTime']})
    return cur


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument('--klic')
    ap.add_argument('--jmeno', default='Jarda', help='kdo změnu dělá (do historie)')
    sub = ap.add_subparsers(dest='cmd', required=True)
    s = sub.add_parser('stav'); s.add_argument('--kdo'); s.add_argument('--vse', action='store_true')
    s = sub.add_parser('detail'); s.add_argument('id')
    s = sub.add_parser('nastav'); s.add_argument('id'); s.add_argument('--stav', choices=list(STAVY)); s.add_argument('--kdo')
    s.add_argument('--termin'); s.add_argument('--pozn'); s.add_argument('--z', choices=list(ZAV)); s.add_argument('--spl'); s.add_argument('--vyj')
    s = sub.add_parser('komentar'); s.add_argument('id'); s.add_argument('text')
    s = sub.add_parser('dopln'); s.add_argument('soubor'); s.add_argument('--pole', required=True)
    s = sub.add_parser('krok'); s.add_argument('id'); s.add_argument('n', type=int); s.add_argument('--ne', action='store_true')
    s = sub.add_parser('doruceno'); s.add_argument('datum')
    s = sub.add_parser('nahraj'); s.add_argument('soubor')
    s = sub.add_parser('export'); s.add_argument('soubor', nargs='?')
    a = ap.parse_args()
    k = klic(a)

    if a.cmd == 'stav':
        t = load_all(k)
        cfg = req('GET', f'{ROOT}/{k}') or {}
        dor = dec(cfg['fields']['doruceno']) if cfg.get('fields', {}).get('doruceno') else '?'
        hot = sum(1 for x in t.values() if x.get('stav') in DONE)
        print(f'Doručení protokolu {dor}. Hotovo {hot} z {len(t)}.')
        for p in PORADI:
            rows = [(i, x) for i, x in sorted(t.items()) if x.get('p') == p and (a.vse or x.get('stav') not in DONE) and (not a.kdo or a.kdo in [s.strip() for s in (x.get('kdo') or '').replace(';', ',').split(',')])]
            if not rows: continue
            print(f'\n{p}:')
            for i, x in rows:
                kr = x.get('k', []); d = sum(1 for z in kr if z.get('h'))
                print(f"  {i}  {STAVY.get(x.get('stav'), '?'):8}  {ZAV.get(x.get('z'), 'střední'):7}  {d}/{len(kr)}  {x.get('kdo') or '-':18}  {x.get('t')}")
    elif a.cmd == 'detail':
        t = load_all(k)
        if a.id not in t: sys.exit(f'Ticket {a.id} neexistuje.')
        print(json.dumps(t[a.id], ensure_ascii=False, indent=1))
    elif a.cmd == 'nastav':
        zm = []
        def fn(c):
            if a.stav: set_stav(c, a.stav); zm.append('stav: ' + STAVY[a.stav])
            if a.z: c['z'] = a.z; zm.append('závažnost: ' + ZAV[a.z])
            if a.spl is not None: c['spl'] = a.spl; zm.append('datum plnění: ' + (a.spl or 'smazáno'))
            if a.vyj is not None: c['vyj'] = a.vyj; zm.append('ve vyjádření: ' + (a.vyj or 'nic'))
            if a.kdo is not None: c['kdo'] = a.kdo; zm.append('odpovídá: ' + (a.kdo or 'nikdo'))
            if a.termin is not None: c['termin'] = a.termin; zm.append('termín: ' + (a.termin or 'podle protokolu'))
            if a.pozn is not None: c['pozn'] = a.pozn; zm.append('upravena poznámka')
        update(k, a.id, fn, lambda: ', '.join(zm) or 'beze změny', a.jmeno)
        print('Uloženo.')
    elif a.cmd == 'krok':
        info = {}
        def fn(c):
            if not 1 <= a.n <= len(c['k']): sys.exit(f"Ticket má {len(c['k'])} kroků.")
            s = c['k'][a.n - 1]; h = not a.ne
            c['k'][a.n - 1] = {'t': s['t'], 'h': h, **({'kdo': a.jmeno, 'kdy': now()} if h else {})}
            if h and c['stav'] == 'novy': c['stav'] = 'resi'
            info['t'] = s['t']
        update(k, a.id, fn, lambda: ('vráceno: ' if a.ne else 'splněno: ') + info['t'], a.jmeno)
        print('Uloženo.')
    elif a.cmd == 'doruceno':
        req('PATCH', f'{ROOT}/{k}', {'fields': {'doruceno': enc(a.datum), 'upr': enc(now())}})
        print('Uloženo.')
    elif a.cmd == 'nahraj':
        data = json.load(open(a.soubor, encoding='utf-8'))
        arr = data if isinstance(data, list) else data.get('tickety', [])
        for x in arr:
            d = clean(x)
            req('PATCH', f"{ROOT}/{k}/tickety/{x['id']}", {'fields': {f: enc(d[f]) for f in KEYS}})
        if isinstance(data, dict) and data.get('doruceno'):
            req('PATCH', f'{ROOT}/{k}', {'fields': {'doruceno': enc(data['doruceno']), 'upr': enc(now())}})
        print(f'Nahráno {len(arr)} ticketů.')
    elif a.cmd == 'komentar':
        update(k, a.id, lambda c: c.update({'kom': (c['kom'] + [{'t': now(), 'kdo': a.jmeno, 'x': a.text[:2000]}])[-200:]}), 'komentář', a.jmeno)
        print('Uloženo.')
    elif a.cmd == 'dopln':
        pole = [f for f in a.pole.split(',') if f in KEYS and f not in ('stav', 'hist', 'upr', 'k', 'kdo', 'pozn', 'spl')]
        data = json.load(open(a.soubor, encoding='utf-8'))
        arr = data if isinstance(data, list) else data.get('tickety', [])
        for x in arr:
            src = clean(x)
            update(k, x['id'], lambda c: c.update({f: src[f] for f in pole}), 'doplněno: ' + ', '.join(pole), a.jmeno)
        print(f'Doplněno u {len(arr)} ticketů: {", ".join(pole)}.')
    elif a.cmd == 'export':
        cfg = req('GET', f'{ROOT}/{k}') or {}
        out = {'doruceno': dec(cfg['fields']['doruceno']) if cfg.get('fields', {}).get('doruceno') else '',
               'export': now(), 'tickety': [{'id': i, **x} for i, x in sorted(load_all(k).items())]}
        s = json.dumps(out, ensure_ascii=False, indent=1)
        if a.soubor: open(a.soubor, 'w', encoding='utf-8').write(s); print(f'Uloženo do {a.soubor}.')
        else: print(s)


if __name__ == '__main__':
    main()
