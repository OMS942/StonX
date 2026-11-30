#!/usr/bin/env python3

import csv
import json
import logging
import os
import signal
import socket
import struct
import threading
import time
import queue
from pathlib import Path

import protocol
import security
import snapshot_udp
import server_core
from server_core import ExchangeEngine


HOST = ''
PORT_UDP = 5000
PORT_TCP = 5001
MCAST_GRP = '239.255.0.1'
TTL = 1


# ============================================================
# KATALOG WYNIKÓW TESTU
# ============================================================

RUN_DIR = Path(os.environ.get('STONX_RUN_DIR', '.')).resolve()
RUN_DIR.mkdir(parents=True, exist_ok=True)

SERVER_EVENTS_FILE = RUN_DIR / 'server_events.csv'
SERVER_STATS_FILE = RUN_DIR / 'server_stats.json'


# ============================================================
# LOGOWANIE
# ============================================================

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[logging.StreamHandler()],
)

log = logging.getLogger('stonx.server')


# ============================================================
# ENGINE
# ============================================================

engine = ExchangeEngine()
feed_signer = security.FeedSigner()
tls_ctx = security.server_context() if security.TLS else None
if security.PW_HASH:   # serwer nie przechowuje haseł jawnym tekstem
    for _acc in engine.accounts.values():
        _acc["password"] = security.hash_password(_acc["password"])


# ============================================================
# METRYKI SERWERA
# ============================================================

metrics_lock = threading.Lock()
events_lock = threading.Lock()

server_metrics = {
    'messages_received': 0,
    'messages_sent': 0,
    'app_rx_bytes': 0,
    'app_tx_bytes': 0,
    'udp_messages_received': 0,
    'udp_messages_sent': 0,
    'udp_feed_messages_sent': 0,
    'udp_feed_bytes_sent': 0,
    'feed_fec': '',             # none | rep:R | xor:K (STONX_FEED_FEC)
    'feed_fec_bytes': 0,        # narzut FEC feedu: powtórzone ticki albo pakiety parzystości
    'feed_parity_sent': 0,
    'tcp_messages_received': 0,
    'tcp_messages_sent': 0,
    'price_updates_sent': 0,
    'tcp_connections_accepted': 0,
    # RUDP (snapshot przez UDP) - narzut liczony osobno
    'rudp_transfers_ok': 0,
    'rudp_transfers_failed': 0,
    'rudp_chunks_sent': 0,
    'rudp_retx': 0,
    'rudp_timeouts': 0,
    'rudp_fast_retx': 0,
    'rudp_loss_events': 0,
    'rudp_acks_received': 0,
    'rudp_payload_bytes': 0,
    'rudp_data_bytes': 0,
    'rudp_retx_bytes': 0,
    'rudp_ack_bytes': 0,
    'rudp_transfer_ms_total': 0.0,
    'rudp_parity_sent': 0,
    'rudp_parity_bytes': 0,
    'rudp_fec_acks': 0,
    'rudp_cc': snapshot_udp.CC_SPEC,
    'rudp_fec_k': snapshot_udp.FEC_K,
    'snap_limit': server_core.SNAP_LIMIT,
    # Bezpieczeństwo (security.py)
    'sec_tls': security.TLS,
    'sec_pw_hash': security.PW_HASH,
    'sec_feed_auth': security.FEED_AUTH,
    'sec_tls_handshakes': 0,
    'sec_tls_handshake_fail': 0,
    'sec_tls_handshake_ms_total': 0.0,
    'sec_login_ok': 0,
    'sec_login_failed': 0,
    'sec_login_ms_total': 0.0,
    'sec_feed_auth_bytes': 0,
    'sec_rudp_auth': security.RUDP_AUTH,
    'sec_rudp_ack_rejected': 0,
    'sec_rudp_req_rejected': 0,
    'sec_rate_limit': security.RATE_LIMIT,
    'sec_detect': security.DETECT,
    'sec_orders_rate_limited': 0,
    'sec_login_throttled': 0,
    'sec_conn_refused_banned': 0,
    'sec_conns_kicked': 0,
}

# ---- S4: limity i detektor anomalii ----
ORDER_RATE = float(os.environ.get('STONX_ORDER_RATE', 50))     # zleceń/s na połączenie (bot: 10/s)
ORDER_BURST = float(os.environ.get('STONX_ORDER_BURST', 100))
LOGIN_FAIL_RATE, LOGIN_FAIL_BURST = 1.0, 5.0                   # nieudane logowania/s na IP
ORDER_STATUS_RATE_LIMITED = 9
conns_by_ip = {}
conns_lock = threading.Lock()
login_fail_buckets = {}


def kick_ip(ip, feature):
    """Ban z detektora: zamykamy wszystkie połączenia z tego IP."""
    with conns_lock:
        conns = list(conns_by_ip.get(ip, ()))
    for c in conns:
        try:
            c.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass
    with metrics_lock:
        server_metrics['sec_conns_kicked'] += len(conns)
    record_event(direction='RX', transport='SEC', msg_type='ban', size=len(conns), peer=ip, user=feature)
    log.info(f'BAN {ip} ({feature}), zamknięto {len(conns)} połączeń')


if security.DETECT:
    import security_detect
    detector = security_detect.Detector(RUN_DIR, on_ban=kick_ip)
else:
    detector = None

message_stats = {}

EVENT_FIELDS = [
    'timestamp_wall',
    'timestamp_mono_ns',
    'direction',
    'transport',
    'message_type',
    'sequence',
    'bytes',
    'peer',
    'user',
    'processing_ms',
]

server_events_file = None
server_events_writer = None


# ============================================================
# EVENT LOG
# ============================================================

event_queue = queue.Queue(maxsize=500_000)

MSG_NAMES = {
    value: name[4:].lower()
    for name, value in vars(protocol).items()
    if name.startswith('MSG_')
}

def message_name(msg_type):
    if isinstance(msg_type, str):   # pseudo-typy bez osobnego kodu na drucie, np. snap_data_retx
        return msg_type
    return MSG_NAMES.get(msg_type, f'unknown_{msg_type}')


def init_event_log():
    global server_events_file, server_events_writer

    server_events_file = open(
        SERVER_EVENTS_FILE,
        'w',
        newline='',
        encoding='utf-8',
    )

    server_events_writer = csv.DictWriter(
        server_events_file,
        fieldnames=EVENT_FIELDS,
        delimiter=";",
    )

    server_events_writer.writeheader()
    server_events_file.flush()

def record_event(*, direction, transport, msg_type, size, peer='', user='', sequence='', processing_ms=''):
    # Wątek TCP robi TYLKO to (zajmuje < 1 microsecond):
    try:
        event_queue.put_nowait((
            time.time(),
            time.monotonic_ns(),
            direction,
            transport,
            msg_type,
            size,
            peer,
            user,
            sequence,
            processing_ms
        ))
    except queue.Full:
        pass



def logger_worker_thread():
    """Osobny wątek w tle, który zdejmuje zdarzenia z kolejki i zapisuje do CSV"""
    while engine.running or not event_queue.empty():
        try:
            # Pobieramy zdarzenie z kolejki (czekamy max 0.1s)
            item = event_queue.get(timeout=0.1)
        except queue.Empty:
            continue

        (ts_wall, ts_mono, direction, transport, msg_type,
         size, peer, user, sequence, processing_ms) = item

        msg_name = message_name(msg_type)

        row = {
            'timestamp_wall': ts_wall,
            'timestamp_mono_ns': ts_mono,
            'direction': direction,
            'transport': transport,
            'message_type': msg_name,
            'sequence': '' if sequence is None else sequence,
            'bytes': int(size or 0),
            'peer': peer,
            'user': user,
            'processing_ms': processing_ms,
        }

        # Zapisujemy do CSV bez spowalniania wątków TCP!
        server_events_writer.writerow(row)

        if direction == 'RX':
            server_metrics['messages_received'] += 1
            server_metrics['app_rx_bytes'] += int(size or 0)
        else:
            server_metrics['messages_sent'] += 1
            server_metrics['app_tx_bytes'] += int(size or 0)

        if transport == 'UDP':
            if direction == 'RX':
                server_metrics['udp_messages_received'] += 1
            else:
                server_metrics['udp_messages_sent'] += 1
        elif transport == 'TCP':
            if direction == 'RX':
                server_metrics['tcp_messages_received'] += 1
            else:
                server_metrics['tcp_messages_sent'] += 1

        key = (transport, direction, msg_name)
        stat = message_stats.setdefault(
            key,
            {
                'count': 0,
                'bytes_total': 0,
                'bytes_min': None,
                'bytes_max': None,
            },
        )

        size = int(size or 0)
        stat['count'] += 1
        stat['bytes_total'] += size

        if stat['bytes_min'] is None or size < stat['bytes_min']:
            stat['bytes_min'] = size

        if stat['bytes_max'] is None or size > stat['bytes_max']:
            stat['bytes_max'] = size

        event_queue.task_done()



def save_stats():
    with metrics_lock:
        data = dict(server_metrics)
        data['message_stats'] = {}

        for key, stat in message_stats.items():
            transport, direction, msg_name = key
            name = f'{transport}_{direction}_{msg_name}'
            count = stat['count']

            data['message_stats'][name] = {
                'count': count,
                'bytes_total': stat['bytes_total'],
                'bytes_min': stat['bytes_min'],
                'bytes_max': stat['bytes_max'],
                'bytes_mean': (
                    stat['bytes_total'] / count
                    if count else None
                ),
            }

    if detector is not None:
        data.update(detector.stats)

    with open(SERVER_STATS_FILE, 'w', encoding='utf-8') as f:
        json.dump(data, f, indent=4, ensure_ascii=False)


def close_event_log():
    global server_events_file, server_events_writer

    with events_lock:
        if server_events_file is not None:
            server_events_file.flush()
            server_events_file.close()
            server_events_file = None
            server_events_writer = None


# ============================================================
# TCP HELPERS
# ============================================================


def send_tcp(conn, data, *, msg_type, peer='', user='', sequence='', processing_ms=''):
    try:
        record_event(
            direction='TX',
            transport='TCP',
            msg_type=msg_type,
            size=len(data),
            peer=peer,
            user=user,
            sequence=sequence,
            processing_ms=processing_ms,
        )
        conn.sendall(data)
        return True

    except (ConnectionResetError, BrokenPipeError, OSError):
        return False




def recv_tcp(conn):
    header = protocol.recv_exact(conn, 5)
    if not header:
        return None, None, 0

    m_type, m_len = protocol.unpack_header(header)
    payload = protocol.recv_exact(conn, m_len)

    if payload is None:
        return None, None, 0

    return m_type, payload, len(header) + len(payload)


# ============================================================
# UDP DISCOVERY
# ============================================================


def udp_listen(sock):
    while engine.running:
        try:
            data, addr = sock.recvfrom(4096)

            if len(data) < 5:
                continue

            m_type, m_len = protocol.unpack_header(data[:5])

            if m_len < 0 or 5 + m_len > len(data):
                continue

            record_event(
                direction='RX',
                transport='UDP',
                msg_type=m_type,
                size=len(data),
                peer=f'{addr[0]}:{addr[1]}',
            )

            if m_type == protocol.MSG_DISCOVERY_REQ:
                response = protocol.pack_discovery_resp(PORT_TCP)
                sock.sendto(response, addr)

                record_event(
                    direction='TX',
                    transport='UDP',
                    msg_type=protocol.MSG_DISCOVERY_RESP,
                    size=len(response),
                    peer=f'{addr[0]}:{addr[1]}',
                )

        except socket.timeout:
            continue
        except OSError:
            if engine.running:
                log.exception('UDP Listen Error')
        except Exception:
            if engine.running:
                log.exception('UDP Listen Error')


# ============================================================
# UDP FEED
# ============================================================


def parse_feed_fec(spec):
    """STONX_FEED_FEC: none | rep:R (tick + R poprzednich w datagramie) | xor:K (parzystość co K ticków)."""
    mode, _, n = (spec or 'none').partition(':')
    if mode not in ('rep', 'xor') or not n.isdigit() or int(n) < 1:
        return 'none', 0
    if feed_signer.mode != 'none':
        log.warning('STONX_FEED_FEC=%s pominięte: FEC feedu nie łączy się z uwierzytelnieniem feedu', spec)
        return 'none', 0
    return mode, int(n)


FEED_FEC_MODE, FEED_FEC_N = parse_feed_fec(os.environ.get('STONX_FEED_FEC', 'none'))
server_metrics['feed_fec'] = f'{FEED_FEC_MODE}:{FEED_FEC_N}' if FEED_FEC_N else 'none'
FEED_TICK_BYTES = 5 + protocol.ST_PRICE_UPDATE.size   # 30 B: datagram z jednym tickiem


def udp_send(sock):
    window = []          # rep:R - ostatnie R+1 ticków
    parity = None        # xor:K - XOR ładunków bieżącego bloku
    while engine.running:
        try:
            started = time.monotonic_ns()

            seq, ticker, price, ts = engine.update_price()
            if FEED_FEC_MODE == 'rep':
                window = (window + [(seq, ticker, price, ts)])[-(FEED_FEC_N + 1):]
                message = protocol.pack_price_update_fec(window)
                msg_type = protocol.MSG_PRICE_UPDATE_FEC
            else:
                message = feed_signer.pack(seq, ticker, price, ts)
                msg_type = protocol.MSG_PRICE_UPDATE if feed_signer.mode == 'none' else protocol.MSG_PRICE_AUTH

            sock.sendto(message, (MCAST_GRP, PORT_UDP))

            # xor:K - po ostatnim ticku bloku [K*b, K*b+K-1] wysyłamy jego parzystość
            par_msg = None
            if FEED_FEC_MODE == 'xor':
                body = message[5:]
                if seq % FEED_FEC_N == 0:
                    parity = bytearray(body)
                elif parity is not None:
                    parity = bytearray(a ^ b for a, b in zip(parity, body))
                if parity is not None and seq % FEED_FEC_N == FEED_FEC_N - 1:
                    par_msg = protocol.pack_feed_parity(seq - FEED_FEC_N + 1, parity)
                    sock.sendto(par_msg, (MCAST_GRP, PORT_UDP))
                    parity = None

            processing_ms = (
                time.monotonic_ns() - started
            ) / 1_000_000.0

            record_event(
                direction='TX',
                transport='UDP',
                msg_type=msg_type,
                size=len(message),
                peer=f'{MCAST_GRP}:{PORT_UDP}',
                sequence=seq,
                processing_ms=processing_ms,
            )
            if par_msg is not None:
                record_event(direction='TX', transport='UDP', msg_type=protocol.MSG_FEED_PARITY,
                             size=len(par_msg), peer=f'{MCAST_GRP}:{PORT_UDP}', sequence=seq - FEED_FEC_N + 1)

            with metrics_lock:
                server_metrics['udp_feed_messages_sent'] += 1 + (par_msg is not None)
                server_metrics['udp_feed_bytes_sent'] += len(message) + (len(par_msg) if par_msg else 0)
                server_metrics['price_updates_sent'] += 1
                if FEED_FEC_MODE == 'rep':       # narzut FEC liczony osobno od danych użytecznych
                    server_metrics['feed_fec_bytes'] += len(message) - FEED_TICK_BYTES
                elif par_msg is not None:
                    server_metrics['feed_fec_bytes'] += len(par_msg)
                    server_metrics['feed_parity_sent'] += 1
                if feed_signer.mode != 'none':   # narzut uwierzytelnienia: epoka + znacznik
                    server_metrics['sec_feed_auth_bytes'] += len(message) - 30

            time.sleep(0.25)

        except Exception:
            if engine.running:
                log.exception('UDP Send Error')
                time.sleep(0.25)


# ============================================================
# RUDP - TRANSFER SNAPSHOTU
# ============================================================


def rudp_transfer(ip, udp_port, request_id, snap_payload, user, auth_key=None):
    peer = f'{ip}:{udp_port}'

    def on_event(*, direction, msg_type, size, sequence):
        record_event(direction=direction, transport='RUDP', msg_type=msg_type,
                     size=size, peer=peer, user=user, sequence=sequence)

    try:
        st = snapshot_udp.run(ip, udp_port, request_id, snap_payload,
                              snapshot_udp.cc_for(ip), on_event=on_event, auth_key=auth_key)
    except Exception:
        log.exception('RUDP transfer error')
        with metrics_lock:
            server_metrics['rudp_transfers_failed'] += 1
        return

    with metrics_lock:
        m = server_metrics
        m['rudp_transfers_ok' if st['ok'] else 'rudp_transfers_failed'] += 1
        m['rudp_chunks_sent'] += st['sent']
        m['rudp_retx'] += st['retx']
        m['rudp_timeouts'] += st['timeouts']
        m['rudp_fast_retx'] += st['fast_retx']
        m['rudp_loss_events'] += st['losses']
        m['rudp_acks_received'] += st['acks']
        m['rudp_payload_bytes'] += st['bytes']
        m['rudp_data_bytes'] += st['data_bytes']
        m['rudp_retx_bytes'] += st['retx_bytes']
        m['rudp_ack_bytes'] += st['ack_bytes']
        m['rudp_transfer_ms_total'] += st.get('ms', 0.0)
        m['rudp_parity_sent'] += st['parity_sent']
        m['rudp_parity_bytes'] += st['parity_bytes']
        m['rudp_fec_acks'] += st['fec_acks']
        m['sec_rudp_ack_rejected'] += st.get('ack_rejected', 0)


# ============================================================
# OBSŁUGA KLIENTA TCP
# ============================================================


def client_handle(conn, addr):
    peer = f'{addr[0]}:{addr[1]}'
    ip = addr[0]
    authenticated_user = None
    order_bucket = security.TokenBucket(ORDER_RATE, ORDER_BURST) if security.RATE_LIMIT else None

    log.info(f'Client connected via TCP: {peer}')

    if tls_ctx is not None:
        t0 = time.monotonic_ns()
        try:
            conn.settimeout(5.0)
            conn = tls_ctx.wrap_socket(conn, server_side=True)
            conn.settimeout(None)
        except Exception as e:   # np. klient bez TLS albo skaner portów
            with metrics_lock:
                server_metrics['sec_tls_handshake_fail'] += 1
            record_event(direction='RX', transport='SEC', msg_type='tls_handshake_fail', size=0,
                         peer=peer, processing_ms=(time.monotonic_ns() - t0) / 1e6)
            log.info(f'TLS handshake failed {peer}: {e}')
            try:
                conn.close()
            except Exception:
                pass
            return
        hs_ms = (time.monotonic_ns() - t0) / 1e6
        with metrics_lock:
            server_metrics['sec_tls_handshakes'] += 1
            server_metrics['sec_tls_handshake_ms_total'] += hs_ms
        record_event(direction='RX', transport='SEC', msg_type='tls_handshake', size=0,
                     peer=peer, processing_ms=hs_ms)

    with conns_lock:   # po wrap_socket: ban zamyka gniazdo TLS, nie odłączone gniazdo TCP
        conns_by_ip.setdefault(ip, set()).add(conn)

    try:
        while engine.running:
            m_type, payload, message_size = recv_tcp(conn)

            started = time.monotonic_ns()

            if m_type is None:
                break

            record_event(
                direction='RX',
                transport='TCP',
                msg_type=m_type,
                size=message_size,
                peer=peer,
                user=authenticated_user or '',
            )

            if m_type == protocol.MSG_LOGIN_REQ:
                login, password = protocol.unpack_login_req(payload)

                fail_bucket = None
                if security.RATE_LIMIT:
                    fail_bucket = login_fail_buckets.setdefault(
                        ip, security.TokenBucket(LOGIN_FAIL_RATE, LOGIN_FAIL_BURST))
                # żeton pobierany PRZED sprawdzeniem hasła (równoległe połączenia nie przejdą obok limitu),
                # zwracany po udanym logowaniu - limit dotyczy tylko nieudanych prób
                if fail_bucket is not None and not fail_bucket.take():
                    # za dużo nieudanych prób z tego IP: odmowa bez liczenia scrypt (tania odpowiedź)
                    with metrics_lock:
                        server_metrics['sec_login_throttled'] += 1
                    if detector is not None:
                        detector.add(ip, 'login_fail')
                    send_tcp(conn, protocol.pack_response(1, 1), msg_type=protocol.MSG_RESPONSE, peer=peer)
                    continue

                ok = engine.authenticate(login, password)
                if ok and fail_bucket is not None:
                    fail_bucket.tokens += 1
                if not ok:
                    if detector is not None:
                        detector.add(ip, 'login_fail')
                auth_ms = (time.monotonic_ns() - started) / 1e6
                with metrics_lock:
                    server_metrics['sec_login_ok' if ok else 'sec_login_failed'] += 1
                    server_metrics['sec_login_ms_total'] += auth_ms
                record_event(direction='RX', transport='SEC', msg_type='login_ok' if ok else 'login_failed',
                             size=0, peer=peer, user=login, processing_ms=auth_ms)

                if ok:
                    response = protocol.pack_response(0, 0)

                    send_tcp(
                        conn,
                        response,
                        msg_type=protocol.MSG_RESPONSE,
                        peer=peer,
                        user=login,
                    )

                    snapshot = protocol.pack_snapshot(
                        *engine.get_snapshot(login)
                    )

                    send_tcp(
                        conn,
                        snapshot,
                        msg_type=protocol.MSG_SNAPSHOT,
                        peer=peer,
                        user=login,
                    )

                    authenticated_user = login

                    if feed_signer.mode != 'none':   # klucz feedu tylko po uwierzytelnieniu (i po TLS, jeśli włączony)
                        send_tcp(conn, feed_signer.key_message(), msg_type=protocol.MSG_FEED_KEY,
                                 peer=peer, user=login)

                    if login not in engine.active_clients:
                        engine.active_clients[login] = set()
                    engine.active_clients[login].add(conn)

                    log.info(f'Logged in {login}, sent snapshot')

                else:
                    response = protocol.pack_response(1, 1)

                    send_tcp(
                        conn,
                        response,
                        msg_type=protocol.MSG_RESPONSE,
                        peer=peer,
                    )

                    log.info(f'Login Failed: {login}')

            elif m_type == protocol.MSG_ORDER_REQ:
                if authenticated_user is None:
                    response = protocol.pack_response(1, 403)

                    send_tcp(
                        conn,
                        response,
                        msg_type=protocol.MSG_RESPONSE,
                        peer=peer,
                    )
                    continue

                if detector is not None:
                    detector.add(ip, 'orders')
                if order_bucket is not None and not order_bucket.take():
                    # ponad limit: tania odmowa bez dotykania silnika (klient i tak zdejmuje zlecenie z kolejki)
                    with metrics_lock:
                        server_metrics['sec_orders_rate_limited'] += 1
                    send_tcp(conn, protocol.pack_order_resp(ORDER_STATUS_RATE_LIMITED, 'StonX', 0.0, 0.0, 0.0),
                             msg_type=protocol.MSG_ORDER_RESP, peer=peer, user=authenticated_user)
                    continue

                order_type, ticker, amount = protocol.unpack_order_req(payload)

                (
                    result,
                    ticker_text,
                    avg_price,
                    stock_amount,
                    balance,
                ) = engine.process_order(
                    authenticated_user,
                    order_type,
                    ticker.decode('ascii'),
                    amount,
                )

                response = protocol.pack_order_resp(
                    0 if result else 1,
                    ticker_text,
                    avg_price,
                    stock_amount,
                    balance,
                )

                processing_ms = (
                    time.monotonic_ns() - started
                ) / 1_000_000.0

                try:
                    send_tcp(
                        conn,
                        response,
                        msg_type=protocol.MSG_ORDER_RESP,
                        peer=peer,
                        user=authenticated_user,
                        processing_ms=processing_ms,
                    )
                except (ConnectionResetError, BrokenPipeError, OSError):
                    log.info("Klient rozłączony niespodziewanie.")
                    break  # Zamknij pętlę klienta
                except Exception:
                    log.exception("Inny, nieoczekiwany błąd serwera")


            elif m_type == protocol.MSG_SNAPSHOT_REQ:
                if authenticated_user is None:
                    response = protocol.pack_response(1, 403)

                    send_tcp(
                        conn,
                        response,
                        msg_type=protocol.MSG_RESPONSE,
                        peer=peer,
                    )
                    continue

                request_id, udp_port, seq_list = protocol.unpack_snapshot_req(payload)
                snap_payload = protocol.pack_snapshot(
                    *engine.get_snapshot(authenticated_user, seq_list)
                )[5:]

                if udp_port == 0:   # warianty A / A': odpowiedź po TCP na tym połączeniu
                    send_tcp(
                        conn,
                        protocol._pack_message(protocol.MSG_SNAPSHOT, snap_payload),
                        msg_type=protocol.MSG_SNAPSHOT,
                        peer=peer,
                        user=authenticated_user,
                        sequence=request_id,
                        processing_ms=(time.monotonic_ns() - started) / 1_000_000.0,
                    )
                    continue

                auth_key = protocol.snapshot_req_key(payload) if security.RUDP_AUTH else None
                if security.RUDP_AUTH and len(auth_key) != 16:   # klient bez klucza -> brak transferu
                    with metrics_lock:
                        server_metrics['sec_rudp_req_rejected'] += 1
                    continue
                ip = conn.getpeername()[0]
                threading.Thread(
                    target=rudp_transfer,
                    args=(ip, udp_port, request_id, snap_payload, authenticated_user, auth_key),
                    daemon=True,
                ).start()

    except Exception:
        if engine.running:
            log.exception(
                f'Connection error via TCP with {peer}'
            )

    finally:
        if (
            authenticated_user
            and conn in engine.active_clients.get(authenticated_user, set())
        ):
            engine.active_clients[authenticated_user].remove(conn)

        with conns_lock:
            conns_by_ip.get(ip, set()).discard(conn)

        try:
            conn.close()
        except Exception:
            pass

        log.info(f'Client disconnected: {peer}')


# ============================================================
# TCP LISTENER
# ============================================================


def tcp_listen(sock):
    while engine.running:
        try:
            sock.settimeout(1.0)
            conn, addr = sock.accept()
            conn.settimeout(None)

            if detector is not None:
                if detector.is_banned(addr[0]):   # zbanowany IP: zamknięcie zaraz po accept
                    with metrics_lock:
                        server_metrics['sec_conn_refused_banned'] += 1
                    conn.close()
                    continue
                detector.add(addr[0], 'conns')

            with metrics_lock:
                server_metrics['tcp_connections_accepted'] += 1

            threading.Thread(
                target=client_handle,
                args=(conn, addr),
                daemon=True,
            ).start()

        except socket.timeout:
            continue
        except OSError:
            if engine.running:
                log.exception('TCP Accept Error')
        except Exception:
            if engine.running:
                log.exception('TCP Accept Error')


# ============================================================
# ZAMYKANIE
# ============================================================


def stop_server(signum=None, frame=None):
    if engine.running:
        log.info('Stopping server...')
        engine.running = False


# ============================================================
# MAIN
# ============================================================


def main():
    init_event_log()

    signal.signal(signal.SIGTERM, stop_server)
    signal.signal(signal.SIGINT, stop_server)

    sock_udp_rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock_udp_tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock_tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

    try:
        # --------------------------------------------------------
        # UDP RX
        # --------------------------------------------------------

        sock_udp_rx.setsockopt(
            socket.SOL_SOCKET,
            socket.SO_REUSEADDR,
            1,
        )
        sock_udp_rx.bind(('', PORT_UDP))

        group = socket.inet_aton(MCAST_GRP)
        mreq = struct.pack('4sl', group, socket.INADDR_ANY)
        sock_udp_rx.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_ADD_MEMBERSHIP,
            mreq,
        )
        sock_udp_rx.settimeout(1.0)

        # --------------------------------------------------------
        # UDP TX
        # --------------------------------------------------------

        sock_udp_tx.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_MULTICAST_TTL,
            struct.pack('b', TTL),
        )
        sock_udp_tx.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_MULTICAST_IF,
            socket.inet_aton('0.0.0.0'),
        )
        sock_udp_tx.setsockopt(
            socket.IPPROTO_IP,
            socket.IP_MULTICAST_LOOP,
            1,
        )

        # --------------------------------------------------------
        # TCP
        # --------------------------------------------------------

        sock_tcp.setsockopt(
            socket.SOL_SOCKET,
            socket.SO_REUSEADDR,
            1,
        )
        sock_tcp.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
        sock_tcp.bind(('0.0.0.0', PORT_TCP))
        sock_tcp.listen()

        # --------------------------------------------------------
        # THREADS
        # --------------------------------------------------------

        threads = [
            threading.Thread(
                target=udp_listen,
                args=(sock_udp_rx,),
                daemon=True,
            ),
            threading.Thread(
                target=udp_send,
                args=(sock_udp_tx,),
                daemon=True,
            ),
            threading.Thread(
                target=tcp_listen,
                args=(sock_tcp,),
                daemon=True,
            ),
            threading.Thread(
                target=logger_worker_thread,
                daemon=True),
        ]

        for thread in threads:
            thread.start()

        log.info(
            'Server started: UDP %d, TCP %d',
            PORT_UDP,
            PORT_TCP,
        )
        log.info('Server metrics: %s', SERVER_EVENTS_FILE)

        while engine.running:
            time.sleep(0.2)

    finally:
        engine.running = False

        for sock in (sock_tcp, sock_udp_rx, sock_udp_tx):
            try:
                sock.close()
            except Exception:
                pass

        # Wątki są daemonami; po zamknięciu socketów powinny wyjść.
        time.sleep(0.1)

        try:
            save_stats()
        finally:
            close_event_log()

        log.info('Server stopped.')


if __name__ == '__main__':
    main()
