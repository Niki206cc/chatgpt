"""Archivio completo delle conferme inviate: pagina consultabile e download CSV."""
import csv
import io
import math
from datetime import datetime

import confirmation_patch as cp

app = cp.app
base = cp.base
PAGE_SIZE = 100
MONTHS_IT = ['gennaio', 'febbraio', 'marzo', 'aprile', 'maggio', 'giugno', 'luglio',
             'agosto', 'settembre', 'ottobre', 'novembre', 'dicembre']


def _parse_line(line):
    parts = [p.strip() for p in line.split(' | ')]
    if len(parts) < 2:
        return None
    stamp, status = parts[0], parts[1]
    email = parts[2] if len(parts) > 2 else ''
    rest = parts[3:]
    error = ''
    if status != 'OK' and len(rest) > 1:
        error = rest[-1]
        rest = rest[:-1]
    title = ' | '.join(rest)
    try:
        when = datetime.strptime(stamp, '%Y-%m-%d %H:%M:%S')
    except ValueError:
        return None
    return {'when': when, 'date': when.strftime('%d/%m/%Y'), 'time': when.strftime('%H:%M'),
            'month': when.strftime('%Y-%m'), 'status': status, 'ok': status == 'OK',
            'email': email, 'title': title, 'error': error}


def load_confirmations():
    path = cp.CONFIRMATION_LOG_FILE
    if not path.exists():
        return []
    try:
        lines = path.read_text(encoding='utf-8', errors='replace').splitlines()
    except Exception as exc:
        base.log_exception('Errore lettura archivio conferme', exc)
        return []
    rows = [r for r in (_parse_line(l) for l in lines if l.strip()) if r]
    rows.reverse()  # dalla più recente
    return rows


def _filtered(rows, q, month, status):
    q = (q or '').strip().lower()
    out = []
    for r in rows:
        if month and r['month'] != month:
            continue
        if status == 'ok' and not r['ok']:
            continue
        if status == 'errori' and r['ok']:
            continue
        if q and q not in r['email'].lower() and q not in r['title'].lower():
            continue
        out.append(r)
    return out


def _month_label(key):
    y, m = key.split('-')
    return f'{MONTHS_IT[int(m) - 1].capitalize()} {y}'


def confirmations_archive_route():
    from flask import render_template, request
    q = request.args.get('q', '')
    month = request.args.get('mese', '')
    status = request.args.get('esito', '')
    rows = load_confirmations()
    months = sorted({r['month'] for r in rows}, reverse=True)
    month_counts = {}
    for r in rows:
        month_counts[r['month']] = month_counts.get(r['month'], 0) + 1
    found = _filtered(rows, q, month, status)
    pages = max(1, math.ceil(len(found) / PAGE_SIZE))
    try:
        page = min(max(1, int(request.args.get('pagina', 1))), pages)
    except ValueError:
        page = 1
    shown = found[(page - 1) * PAGE_SIZE: page * PAGE_SIZE]
    return render_template(
        'confirmations.html', title=f'{base.APP_TITLE} - Archivio conferme',
        rows=shown, total=len(rows), found=len(found), page=pages and page, pages=pages,
        q=q, month=month, status=status,
        months=[(m, _month_label(m), month_counts[m]) for m in months],
        errors=sum(1 for r in rows if not r['ok']),
        first=rows[-1]['date'] if rows else '', last=rows[0]['date'] if rows else '',
    )


def confirmations_csv_route():
    from flask import Response, request
    rows = _filtered(load_confirmations(), request.args.get('q', ''), request.args.get('mese', ''), request.args.get('esito', ''))
    buf = io.StringIO()
    buf.write('﻿')  # BOM: Excel riconosce gli accenti
    w = csv.writer(buf, delimiter=';')
    w.writerow(['Data', 'Ora', 'Esito', 'Mittente', 'Titolo articolo', 'Errore'])
    for r in rows:
        w.writerow([r['date'], r['time'], r['status'], r['email'], r['title'], r['error']])
    name = f'conferme-inviate-{datetime.now().strftime("%Y-%m-%d")}.csv'
    return Response(buf.getvalue(), mimetype='text/csv; charset=utf-8',
                    headers={'Content-Disposition': f'attachment; filename="{name}"'})


app.add_url_rule('/archivio-conferme', endpoint='confirmations_archive_route', view_func=confirmations_archive_route)
app.add_url_rule('/archivio-conferme.csv', endpoint='confirmations_csv_route', view_func=confirmations_csv_route)
