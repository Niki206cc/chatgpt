"""Allegati nell'elenco mail: quante foto e quanti documenti ha ogni mail.

Con IMAP si legge solo la BODYSTRUCTURE (la struttura della mail, pochi byte),
senza scaricare gli allegati: l'elenco resta veloce.
"""
import imaplib
import re
from email.header import decode_header, make_header

import fixed_app as fixed

base = fixed.base

MIN_PHOTO_BYTES = 20 * 1024  # sotto questa soglia di solito sono loghi/firme incorporati
IGNORED_APP_SUBTYPES = {'PKCS7-SIGNATURE', 'X-PKCS7-SIGNATURE', 'MS-TNEF', 'PGP-SIGNATURE', 'ICS'}
DOC_EXT = re.compile(r'\.(pdf|docx?|odt|rtf|txt|xlsx?|ods|pptx?|zip|rar|7z)$', re.I)
IMG_EXT = re.compile(r'\.(jpe?g|png|gif|webp|heic|heif|bmp|tiff?)$', re.I)


# --- parser minimale delle liste IMAP --------------------------------------------
def _tokenize(data: bytes):
    i, n = 0, len(data)
    while i < n:
        c = data[i:i + 1]
        if c in (b' ', b'\r', b'\n'):
            i += 1
        elif c in (b'(', b')'):
            yield c.decode(); i += 1
        elif c == b'"':
            j, buf = i + 1, bytearray()
            while j < n and data[j:j + 1] != b'"':
                if data[j:j + 1] == b'\\':
                    j += 1
                buf += data[j:j + 1]; j += 1
            yield ('S', bytes(buf).decode('utf-8', 'replace')); i = j + 1
        elif c == b'{':
            j = data.index(b'}', i)
            length = int(data[i + 1:j])
            start = j + 1
            while data[start:start + 1] in (b'\r', b'\n'):
                start += 1
            yield ('S', data[start:start + length].decode('utf-8', 'replace')); i = start + length
        else:
            j = i
            while j < n and data[j:j + 1] not in (b' ', b'(', b')', b'\r', b'\n'):
                j += 1
            atom = data[i:j].decode('utf-8', 'replace'); i = j
            yield None if atom.upper() == 'NIL' else ('A', atom)


def _parse(tokens):
    stack, cur = [], []
    for t in tokens:
        if t == '(':
            stack.append(cur); cur = []
        elif t == ')':
            if not stack:  # parentesi di chiusura della risposta FETCH
                break
            done = cur; cur = stack.pop(); cur.append(done)
        else:
            cur.append(t[1] if isinstance(t, tuple) else t)
    return cur


def _decode(text):
    if not text:
        return ''
    try:
        return str(make_header(decode_header(text)))
    except Exception:
        return text


def _params(lst):
    out = {}
    if isinstance(lst, list):
        for k, v in zip(lst[0::2], lst[1::2]):
            if isinstance(k, str):
                out[k.lower()] = v
    return out


def _leaf_info(node):
    ctype = str(node[0] or '').upper()
    sub = str(node[1] or '').upper() if len(node) > 1 else ''
    params = _params(node[2] if len(node) > 2 else None)
    try:
        size = int(node[6]) if len(node) > 6 else 0
    except (TypeError, ValueError):
        size = 0
    disposition, dparams = '', {}
    for el in node[7:]:  # la disposizione è una lista ("ATTACHMENT" (...)) tra le estensioni
        if isinstance(el, list) and el and isinstance(el[0], str) and el[0].upper() in ('ATTACHMENT', 'INLINE'):
            disposition, dparams = el[0].upper(), _params(el[1] if len(el) > 1 else None)
            break
    name = _decode(dparams.get('filename') or params.get('name') or dparams.get('filename*') or params.get('name*') or '')
    return ctype, sub, size, disposition, name


def _walk(node, acc):
    if not isinstance(node, list) or not node:
        return
    if isinstance(node[0], list):  # multipart
        for child in node:
            if isinstance(child, list):
                _walk(child, acc)
        return
    ctype, sub, size, disp, name = _leaf_info(node)
    if ctype == 'IMAGE' or (name and IMG_EXT.search(name)):
        if size >= MIN_PHOTO_BYTES or disp == 'ATTACHMENT':
            acc['images'] += 1
            acc['names'].append(name or f'immagine.{sub.lower()}')
    elif ctype == 'APPLICATION' and sub not in IGNORED_APP_SUBTYPES:
        acc['docs'] += 1
        acc['names'].append(name or f'documento.{sub.lower()}')
    elif ctype == 'TEXT' and (disp == 'ATTACHMENT' or (name and DOC_EXT.search(name))):
        acc['docs'] += 1
        acc['names'].append(name or 'testo.txt')
    elif ctype == 'MESSAGE' and sub == 'RFC822':
        acc['docs'] += 1
        acc['names'].append(name or 'mail inoltrata')


def attachments_from_bodystructure(raw: bytes):
    acc = {'images': 0, 'docs': 0, 'names': []}
    m = re.search(rb'BODYSTRUCTURE\s', raw, re.I)
    if not m:
        return acc
    tree = _parse(_tokenize(raw[m.end():]))
    if tree:
        _walk(tree[0], acc)
    return acc


def _join_fetch(msg_data):
    """Ricompone la risposta FETCH (alcuni nomi file arrivano come literal separati)."""
    chunks, current = [], b''
    for part in msg_data or []:
        if isinstance(part, tuple):
            current += part[0] + b'\r\n' + part[1]
        elif isinstance(part, bytes):
            current += part
            if part.strip().endswith(b')'):
                chunks.append(current); current = b''
    if current:
        chunks.append(current)
    return chunks


def add_imap_attachment_info(cfg, items):
    if not items:
        return
    by_uid = {str(it.server_id): it for it in items}
    mail = imaplib.IMAP4_SSL(cfg['in_server'], int(cfg['in_port']), timeout=30)
    try:
        mail.login(cfg['in_user'], cfg['in_password'])
        mail.select('INBOX', readonly=True)
        status, data = mail.uid('fetch', ','.join(by_uid), '(UID BODYSTRUCTURE)')
        if status != 'OK':
            return
        for chunk in _join_fetch(data):
            m = re.search(rb'UID (\d+)', chunk)
            if m and m.group(1).decode() in by_uid:
                by_uid[m.group(1).decode()].attach_info = attachments_from_bodystructure(chunk)
    finally:
        try:
            mail.logout()
        except Exception:
            pass


_original_fetch_imap_headers = base.fetch_imap_headers


def fetch_imap_headers_with_attachments(cfg):
    items = _original_fetch_imap_headers(cfg)
    try:
        add_imap_attachment_info(cfg, items)
    except Exception as exc:  # l'elenco mail deve funzionare comunque
        base.log_exception('Lettura allegati per elenco mail', exc)
    return items


base.fetch_imap_headers = fetch_imap_headers_with_attachments

_original_previews = fixed.previews


def _short_date(text):
    from email.utils import parsedate_to_datetime
    try:
        d = parsedate_to_datetime(text)
        if d.tzinfo is not None:
            d = d.astimezone()  # fuso del container (Europe/Rome)
        return d.strftime('%d/%m/%Y %H:%M')
    except Exception:
        return text


def _sender_name(text):
    from email.utils import parseaddr
    name, addr = parseaddr(text or '')
    return name.strip() or addr or text


def previews_with_attachments():
    out = _original_previews()
    by_id = {str(it.server_id): it for it in base.MAIL_CACHE}
    for row in out:
        info = getattr(by_id.get(str(row['i'])), 'attach_info', None)
        row['attach_known'] = info is not None
        row['images'] = (info or {}).get('images', 0)
        row['docs'] = (info or {}).get('docs', 0)
        row['attach_names'] = ', '.join((info or {}).get('names', []))[:300]
        row['date'] = _short_date(row.get('date', ''))
        row['sender_name'] = _sender_name(row.get('sender', ''))
    return out


fixed.previews = previews_with_attachments
