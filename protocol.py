import struct

# --- CONSTANTS ---
# Message types
MSG_PRICE_UPDATE = 1
MSG_LOGIN_REQ = 2
MSG_REGISTER_REQ = 3
MSG_ORDER_REQ = 4
MSG_ORDER_RESP = 5
MSG_SNAPSHOT = 6
MSG_SNAPSHOT_REQ = 7
MSG_DISCOVERY_REQ = 8
MSG_DISCOVERY_RESP = 9
MSG_ERROR = 10
MSG_RESPONSE = 11
MSG_PRICE_UPDATE_FEC = 12   # feed z powtórzeniem: bieżący tick + R poprzednich (STONX_FEED_FEC=rep:R)
MSG_FEED_PARITY = 13        # feed: parzystość XOR bloku K ticków (STONX_FEED_FEC=xor:K)
MSG_SNAP_DATA = 14   # wolne numery
MSG_SNAP_ACK = 15
MSG_SNAP_PARITY = 16  # FEC XOR dla bloku chunków snapshotu
MSG_PRICE_AUTH = 17   # feed z znacznikiem HMAC / podpisem Ed25519 (security.py)
MSG_FEED_KEY = 18     # materiał klucza feedu, wysyłany po TCP(+TLS) po zalogowaniu


# Order types & Statuses
BUY_ORDER = 0
SELL_ORDER = 1
BUY_CONFIRM = 2
SELL_CONFIRM = 3
BUY_ERR = 4
SELL_ERR = 5
TICKER_ERR = 6

ORDER_MSG = {
    BUY_CONFIRM: "Kupiono!",
    SELL_CONFIRM: "Sprzedano!",
    BUY_ERR: "Niewystarczająca ilość środków",
    SELL_ERR: "Niewystarczająca ilość akcji",
    TICKER_ERR: "Niewłaściwy ticker"
}

# Errors
SUCCESS = 0
AUTH_FAILED = 1
ERR_INVALID_TICKER = 2
FORBIDDEN = 3

MESSAGES = {
SUCCESS: "Sukces!",
AUTH_FAILED: "Podany login lub hasło jest nieprawidłowe.",
FORBIDDEN: "FORBIDDEN!"
}

# --- PRE-COMPILED STRUCTS---
ST_HEADER = struct.Struct("!BI")
ST_PRICE_UPDATE = struct.Struct("!I5sdd")
ST_DISCOVERY_RESP = struct.Struct("!H")
ST_RESPONSE = struct.Struct("!BB")
ST_SNAPSHOT_REQ = struct.Struct("!B")
ST_ORDER_REQ = struct.Struct("!I5sd")
ST_ORDER_RESP = struct.Struct("!B5sddd")

# --- HELPER FUNCTIONS ---

def _pack_message(msg_type, payload):
    header = ST_HEADER.pack(msg_type, len(payload))
    return header + payload

def unpack_header(data):
    return ST_HEADER.unpack(data)

def recv_exact(sock, n):
    buf = bytearray(n)
    view = memoryview(buf)
    bytes_received = 0

    while bytes_received < n:
        try:

            packet = sock.recv(n - bytes_received)
            if not packet:
                return None
            view[bytes_received:bytes_received + len(packet)] = packet
            bytes_received += len(packet)

        except Exception:
            return None

    return buf

# --- PACKING / UNPACKING ---

def pack_price_update(seq_num, ticker, price, timestamp):
    payload = ST_PRICE_UPDATE.pack(seq_num, ticker.encode('ascii'), price, timestamp)
    return _pack_message(MSG_PRICE_UPDATE, payload)

def unpack_price_update(data):
    seq, ticker, price, ts = ST_PRICE_UPDATE.unpack(data)
    return seq, ticker.rstrip(b'\x00'), price, ts

def pack_price_update_fec(ticks):
    """Feed z powtórzeniem: ticks = [(seq, ticker, price, ts), ...] rosnąco, ostatni = bieżący."""
    payload = bytes([len(ticks)]) + b"".join(
        ST_PRICE_UPDATE.pack(s, t.encode('ascii'), p, ts) for s, t, p, ts in ticks)
    return _pack_message(MSG_PRICE_UPDATE_FEC, payload)

def unpack_price_update_fec(data):
    n, size = data[0], ST_PRICE_UPDATE.size
    return [unpack_price_update(data[1 + i * size:1 + (i + 1) * size]) for i in range(n)]

def pack_feed_parity(block_start, xor_payload):
    """Parzystość XOR ładunków ST_PRICE_UPDATE ticków block_start..block_start+K-1."""
    return _pack_message(MSG_FEED_PARITY, struct.pack("!I", block_start) + bytes(xor_payload))

def unpack_feed_parity(data):
    (start,) = struct.unpack_from("!I", data, 0)
    return start, data[4:]

def pack_discovery_req():
    return ST_HEADER.pack(MSG_DISCOVERY_REQ, 0)

def pack_discovery_resp(tcp_port):
    payload = ST_DISCOVERY_RESP.pack(tcp_port)
    return _pack_message(MSG_DISCOVERY_RESP, payload)

def unpack_discovery_resp(data):
    return ST_DISCOVERY_RESP.unpack(data)

def pack_login_req(login, password):
    l_bytes = login.encode('utf-8')
    p_bytes = password.encode('utf-8')

    fmt = f"!B{len(l_bytes)}sB{len(p_bytes)}s"
    payload = struct.pack(fmt, len(l_bytes), l_bytes, len(p_bytes), p_bytes)
    return _pack_message(MSG_LOGIN_REQ, payload)


def unpack_login_req(payload):
    mv = memoryview(payload)
    offset = 0

    l_len = mv[offset]
    offset += 1
    login = mv[offset:offset + l_len].tobytes().decode('utf-8')
    offset += l_len

    p_len = mv[offset]
    offset += 1
    password = mv[offset:offset + p_len].tobytes().decode('utf-8')

    return login, password

def pack_response(status, code):
    payload = ST_RESPONSE.pack(status, code)
    return _pack_message(MSG_RESPONSE, payload)

def unpack_response(data):
    return ST_RESPONSE.unpack(data)


SNAP_MAX_DGRAM = 1200
SNAP_HDR = struct.Struct("!IHH")                       # transfer_id, idx, total
SNAP_CHUNK = SNAP_MAX_DGRAM - 5 - SNAP_HDR.size        # 1187


def pack_snapshot_req(request_id, udp_port, seq_list=None, key=b""):
    """key: klucz transferu RUDP (STONX_RUDP_AUTH) - doklejany na końcu, idzie po TCP(+TLS)."""
    seq_list = seq_list or []
    count = len(seq_list)
    payload = struct.pack(f"!IHH{count}I", request_id, udp_port, count, *seq_list) + key
    return _pack_message(MSG_SNAPSHOT_REQ, payload)


def snapshot_req_key(data):
    count = struct.unpack_from("!H", data, 6)[0]
    return bytes(data[8 + 4 * count:])


def unpack_snapshot_req(data):
    request_id, udp_port, count = struct.unpack_from("!IHH", data, 0)
    seq_list = list(struct.unpack_from(f"!{count}I", data, 8)) if count else []
    return request_id, udp_port, seq_list


RUDP_NONCE = 8   # losowe nonce chunka (STONX_RUDP_AUTH): ACK musi je znać -> dowód odbioru
RUDP_MAC = 8     # obcięty HMAC w ACK


def pack_snap_data(tid, idx, total, chunk, nonce=b""):
    """Z nonce: SNAP_HDR + nonce + chunk (unpack_snap_data zwraca wtedy nonce+chunk jako dane)."""
    return _pack_message(MSG_SNAP_DATA, SNAP_HDR.pack(tid, idx, total) + nonce + chunk)


def unpack_snap_data(payload):
    tid, idx, total = SNAP_HDR.unpack_from(payload, 0)
    return tid, idx, total, payload[SNAP_HDR.size:]


ACK_FEC_RECOVERED = 1   # flaga: chunk odtworzony z parity (nadawca nie bierze próbki RTT)


def pack_snap_ack(tid, idx, flags=0, mac=b""):
    return _pack_message(MSG_SNAP_ACK, struct.pack("!IHB", tid, idx, flags) + mac)


def unpack_snap_ack(payload):
    tid, idx = struct.unpack_from("!IH", payload, 0)
    flags = payload[6] if len(payload) > 6 else 0
    return tid, idx, flags


SNAP_PARITY_HDR = struct.Struct("!IHHHH")   # transfer_id, block_start, k, total, last_len


def xor_chunks(chunks, size=None):
    """XOR chunków dopełnionych zerami do wspólnej długości."""
    size = size or max(len(c) for c in chunks)
    acc = 0
    for c in chunks:   # XOR na liczbach całkowitych - pętla po bajtach w Pythonie trzymała GIL dziesiątki ms
        acc ^= int.from_bytes(c.ljust(size, b"\0"), "big")
    return acc.to_bytes(size, "big")


def pack_snap_parity(tid, block_start, k, total, last_len, parity):
    return _pack_message(MSG_SNAP_PARITY, SNAP_PARITY_HDR.pack(tid, block_start, k, total, last_len) + parity)


def unpack_snap_parity(payload):
    tid, start, k, total, last_len = SNAP_PARITY_HDR.unpack_from(payload, 0)
    return tid, start, k, total, last_len, payload[SNAP_PARITY_HDR.size:]


def pack_snapshot(price_history, balance, stocks):
    payload = bytearray()

    payload.extend(struct.pack("!dI", balance, len(price_history)))

    st_hist_item = struct.Struct("!ddI")
    for ts, price, seq in price_history:
        payload.extend(st_hist_item.pack(ts, price, seq))

    payload.extend(struct.pack("!I", len(stocks)))

    st_stock_val = struct.Struct("!dd")

    for ticker, stock_info in stocks.items():
        t_bytes = ticker.encode('utf-8')
        payload.extend(struct.pack("!H", len(t_bytes)))
        payload.extend(t_bytes)
        payload.extend(st_stock_val.pack(stock_info["amount"], stock_info["avg_price"]))

    return _pack_message(MSG_SNAPSHOT, payload)


def unpack_snapshot(data):
    offset = 0

    balance, price_len = struct.unpack_from("!dI", data, offset)
    offset += struct.calcsize("!dI")

    prices = []
    st_hist = struct.Struct("!ddI")
    hist_size = st_hist.size

    for _ in range(price_len):
        ts, price, seq = st_hist.unpack_from(data, offset)
        prices.append((ts, price, seq))
        offset += hist_size

    stocks = {}
    stocks_len = struct.unpack_from("!I", data, offset)[0]
    offset += 4

    st_stock_val = struct.Struct("!dd")
    stock_val_size = st_stock_val.size

    for _ in range(stocks_len):
        t_len = struct.unpack_from("!H", data, offset)[0]
        offset += 2

        ticker = data[offset:offset + t_len].decode('utf-8')
        offset += t_len

        amount, avg_price = st_stock_val.unpack_from(data, offset)
        offset += stock_val_size

        stocks[ticker] = {'amount': amount, 'avg_price': avg_price}

    return prices, balance, stocks


FEED_AUTH_MODES = {"hmac": 1, "ed25519": 2}


def pack_feed_key(mode, epoch, key):
    return _pack_message(MSG_FEED_KEY, struct.pack("!BH", FEED_AUTH_MODES[mode], epoch) + key)


def unpack_feed_key(payload):
    code, epoch = struct.unpack_from("!BH", payload, 0)
    mode = {v: k for k, v in FEED_AUTH_MODES.items()}[code]
    return mode, epoch, bytes(payload[3:])


def pack_order_req(type, ticker, amount):
    payload = ST_ORDER_REQ.pack(type, ticker.encode('ascii'), amount)
    return _pack_message(MSG_ORDER_REQ, payload)


def unpack_order_req(data):
    type_, ticker, amount = ST_ORDER_REQ.unpack(data)
    return type_, ticker.rstrip(b'\x00'), amount


def pack_order_resp(status, ticker, avg_price, stock_amount, current_balance):
    payload = ST_ORDER_RESP.pack(status, ticker.encode('ascii'), avg_price, stock_amount, current_balance)
    return _pack_message(MSG_ORDER_RESP, payload)


def unpack_order_resp(data):
    status, ticker, avg, amt, bal = ST_ORDER_RESP.unpack(data)
    return status, ticker.rstrip(b'\x00'), avg, amt, bal