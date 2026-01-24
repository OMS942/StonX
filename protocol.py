import struct
import socket

# Message types (2 bytes - unsigned short)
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

#ROZMIARY DO OPTYMALIZACJI

BUY_ORDER = 0
SELL_ORDER = 1
BUY_CONFIRM = 2
SELL_CONFIRM = 3
BUY_ERR = 4
SELL_ERR = 5
TICKER_ERR = 6

ORDER_MSG = {
    BUY_CONFIRM:"Kupiono!",
    SELL_CONFIRM: "Sprzedano!",
    BUY_ERR: "Niewystarczająca ilość środków",
    SELL_ERR: "Niewstarczająca ilość akcji",
    TICKER_ERR: "Niewłaściwy ticker"
}

#Errors
ERR_SUCCESS = 0
ERR_AUTH_FAILED = 1
ERR_INVALID_TICKER = 2
ERR_FORBIDDEN = 3

ERROR_MESSAGES = {
    ERR_SUCCESS: "Sukces!",
    ERR_AUTH_FAILED: "Podany login lub hasło jest nieprawidłowe.",
    ERR_FORBIDDEN: "FORBIDDEN!"
}

#Header
HEADER_FORMAT = "!BI"
HEADER_SIZE = struct.calcsize(HEADER_FORMAT)

def unpack_header(data):
    return struct.unpack(HEADER_FORMAT, data)

#price_update
def pack_price_update(seq_num, ticker, price, timestamp):
    payload = struct.pack("!I5sdd", seq_num, ticker.encode('ascii'), price, timestamp)
    header = struct.pack(HEADER_FORMAT, MSG_PRICE_UPDATE, len(payload))

    return header + payload

def unpack_price_update(data):
    return struct.unpack("!I5sdd", data)

def pack_discovery_req(magic, ver, cookie):
    payload = struct.pack("!5sfQ", magic, ver, cookie) #to cookie sprawdzić czy ma sens rozmiar itp
    header = struct.pack(HEADER_FORMAT, MSG_DISCOVERY_REQ, len(payload))

    return header + payload

def unpack_discovery_req(data):
    return struct.unpack("!5sfQ", data)

def pack_discovery_resp(magic, ver, tcp_port, cookie):
    payload = struct.pack("!5sfHQ", magic, ver, tcp_port, cookie) #to cookie sprawdzić czy ma sens rozmiar itp
    header = struct.pack(HEADER_FORMAT, MSG_DISCOVERY_RESP, len(payload))

    return header + payload

def unpack_discovery_resp(data):
    return struct.unpack("!5sfHQ", data)

def pack_login_req(login, password):
    l_bytes = login.encode('utf-8')
    p_bytes = password.encode('utf-8')
    format = f"!B{len(l_bytes)}sB{len(p_bytes)}s"
    payload = struct.pack(format, len(l_bytes), l_bytes, len(p_bytes), p_bytes)

    header = struct.pack(HEADER_FORMAT, MSG_LOGIN_REQ, len(payload))
    return header + payload

def unpack_login_req(payload):
    offset = 0

    login_len = payload[offset]
    offset += 1

    login = payload[offset:offset+login_len].decode('utf-8')
    offset += login_len

    password_len = payload[offset]
    offset += 1

    password = payload[offset:offset+password_len].decode('utf-8')

    return login, password

def pack_register_req(nick, login, password):
    n_bytes = nick.encode('utf-8')
    l_bytes = login.encode('utf-8')
    p_bytes = password.encode('utf-8')
    format = f"!B{len(n_bytes)}sB{len(l_bytes)}sB{len(p_bytes)}s"
    payload = struct.pack(format, len(l_bytes), l_bytes, len(p_bytes), p_bytes)

    header = struct.pack(HEADER_FORMAT, MSG_REGISTER_REQ, len(payload))
    return header + payload

def unpack_register_req(payload):
    offset = 0

    nick_len = payload[offset]
    offset +=1

    nick = payload[offset:offset+nick_len]
    offset += nick_len

    login_len = payload[offset]
    offset += 1

    login = payload[offset:offset+login_len].decode('utf-8')
    offset += login_len

    password_len = payload[offset]
    offset += 1

    password = payload[offset:offset+password_len].decode('utf-8')

    return nick, login, password

def pack_response(status, code):
    payload = struct.pack("!BB", status, code)

    header = struct.pack(HEADER_FORMAT, MSG_RESPONSE, len(payload))
    return header + payload

def unpack_response(data):
    return struct.unpack("!BB", data)

def pack_snapshot_req():
    payload = struct.pack("!B", 123)

    header = struct.pack(HEADER_FORMAT, MSG_SNAPSHOT_REQ, len(payload))

    return header + payload

def unpack_snapshot_req(data):
    return struct.unpack("!B", data)

def pack_snapshot(last_seq, price_history, balance, stocks):

    payload = bytearray()

    payload.extend(struct.pack("!IdI", last_seq, balance, len(price_history)))

    for ts, price in price_history:
        payload.extend(struct.pack("!dd", ts, price))

    payload.extend(struct.pack("!I", len(stocks)))


    for ticker, stock_info in stocks.items():
        ticker_bytes = ticker.encode('utf-8')
        payload.extend(struct.pack("!H", len(ticker_bytes)))  # uint16 length
        payload.extend(ticker_bytes)
        payload.extend(struct.pack("!d", stock_info["amount"]))
        payload.extend(struct.pack("!d", stock_info["avg_price"]))


        # --- GLOBAL HEADER ---
    header = struct.pack(HEADER_FORMAT, MSG_SNAPSHOT, len(payload))

    return header + payload

def unpack_snapshot(data):
    last_seq, balance, price_length = struct.unpack("!IdI", data[:16])

    prices = []
    stocks = {}
    offset = 16

    for _ in range(price_length):
        ts, price = struct.unpack("!dd", data[offset:offset+16])
        prices.append((ts,price))
        offset += 16

    stocks_length = struct.unpack("!I", data[offset:offset+4])[0]
    offset += 4

    for _ in range(stocks_length):
        print("test unpacku")
        ticker_length = struct.unpack("!H", data[offset:offset+2])[0]
        print("unpack działa")
        offset = offset + 2
        ticker = data[offset:offset+ticker_length].decode('utf-8')
        offset += ticker_length
        amount, avg_price = struct.unpack("!dd", data[offset:offset+16])
        offset += 16
        stocks[ticker] = {'amount': amount, 'avg_price': avg_price}

        
    return last_seq, prices, balance, stocks

def recv_exact(sock, n):
    data = bytearray()
    
    while len(data) < n:
        try:
            bytes = sock.recv(n - len(data))
            if not bytes:
                return None
            data.extend(bytes)
        except socket.timeout:
            continue #czy na pewno continue?           
        except Exception as e:
            return None
    return data

def pack_order_req(type, ticker, amount):
    payload = struct.pack("!I5sd", type, ticker.encode('ascii'), amount)
    header = struct.pack(HEADER_FORMAT, MSG_ORDER_REQ, len(payload))

    return header + payload

def unpack_order_req(data):
    return struct.unpack("!I5sd", data)

def pack_order_resp(status, ticker, avg_price, stock_amount, current_balance):
    payload = struct.pack("!B5sddd", status, ticker, avg_price, stock_amount, current_balance)
    header = struct.pack(HEADER_FORMAT, MSG_ORDER_RESP, len(payload))

    return header + payload

def unpack_order_resp(data):
    return struct.unpack("!B5sddd", data)