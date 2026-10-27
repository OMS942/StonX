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
MSG_PRICE_UPDATE_FEC = 12
MSG_PARITY = 13

XOR_K = 4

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

def pack_parity(block_start, xor_payload):
    return _pack_message(MSG_PARITY, struct.pack("!I", block_start) + bytes(xor_payload))

def unpack_parity(data):
    (start,) = struct.unpack_from("!I", data, 0)
    return start, data[4:]

def pack_price_update(seq_num, ticker, price, timestamp):
    payload = ST_PRICE_UPDATE.pack(seq_num, ticker.encode('ascii'), price, timestamp)
    return _pack_message(MSG_PRICE_UPDATE, payload)

def unpack_price_update(data):
    seq, ticker, price, ts = ST_PRICE_UPDATE.unpack(data)
    return seq, ticker.rstrip(b'\x00'), price, ts

def pack_price_update_fec(ticker, ticks):
    # ticks: [(seq, price, ts), ...] rosnąco
    t = ticker.encode("ascii")
    payload = bytearray(struct.pack("!BB", len(t), len(ticks)))
    payload.extend(t)
    for seq, price, ts in ticks:
        payload.extend(struct.pack("!Idd", seq, price, ts))
    return _pack_message(MSG_PRICE_UPDATE_FEC, bytes(payload))


def unpack_price_update_fec(data):
    t_len, count = struct.unpack_from("!BB", data, 0)
    offset = 2
    ticker = data[offset:offset + t_len]
    offset += t_len
    ticks = []
    for _ in range(count):
        ticks.append(struct.unpack_from("!Idd", data, offset))
        offset += 20
    return ticker, ticks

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


def pack_snapshot_req(seq_list=None):
    if seq_list is None:
        seq_list = []

    count = len(seq_list)

    fmt = f"!H{count}I"

    payload = struct.pack(fmt, count, *seq_list)
    return _pack_message(MSG_SNAPSHOT_REQ, payload)


def unpack_snapshot_req(data):
    (count,) = struct.unpack("!H", data[:2])

    seq_list = []
    if count > 0:
        seq_list = list(struct.unpack(f"!{count}I", data[2:]))

    return seq_list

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