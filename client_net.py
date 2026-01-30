import socket
import threading
import time
import protocol
import struct
import logging
from signals import ClientSignals

MCAST_GRP = '239.255.0.1'
PORT = 5000

# --- Logging ---
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler("server.log"),
        logging.StreamHandler()
    ]
)

class StonXClient():
    def __init__(self):
        self.signals = ClientSignals()
        self.is_connected = False
        self.is_logged_in = False
        self.server_found = False
        self.running = True
        self.tcp_port = None
        self.tcp_ip = None

        self.sock_UDP_disc = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock_UDP_disc.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock_UDP_disc.bind(('', PORT))
        self.sock_UDP_disc.settimeout(3)

        group = socket.inet_aton(MCAST_GRP)
        mreq = struct.pack('4sL', group, socket.INADDR_ANY)
        self.sock_UDP_disc.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)

        self.sock_UDP_feed = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock_UDP_feed.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self.sock_UDP_feed.bind(('', PORT))
        self.sock_UDP_feed.settimeout(3)
        self.sock_UDP_feed.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)

        self.sock_TCP = None
        self.tcp_send_lock = threading.Lock()

    def start_discovery_loop(self):
        t = threading.Thread(target=self.discovery_loop, daemon=True)
        t.start()

    def discovery_loop(self):
        while self.running and not self.server_found:
            try:
                logging.info("Sending DISCOVERY...")
                message = protocol.pack_discovery_req()
                self.sock_UDP_disc.sendto(message, (MCAST_GRP, PORT))
            except Exception:
                logging.exception("Discovery error")

            time.sleep(2)

    def start_listen_udp(self):
        t = threading.Thread(target=self.udp_loop, daemon=True)
        t.start()

    def udp_loop(self):
        while self.running:
            try:
                data, addr = self.sock_UDP_feed.recvfrom(1024)
                m_type, m_len = protocol.unpack_header(data[:5])
                payload = data[5:5 + m_len]

                if m_type == protocol.MSG_DISCOVERY_RESP:
                    m_tcp_port = protocol.unpack_discovery_resp(payload)
                    self.tcp_port = m_tcp_port[0]
                    self.tcp_ip = addr[0]
                    self.server_found = True
                    logging.info(f"Found StonX server at: {addr}")

                elif m_type == protocol.MSG_PRICE_UPDATE:
                    if self.is_logged_in:
                        seq, ticker, price, ts = protocol.unpack_price_update(payload)
                        self.signals.price_update.emit(seq, ticker.decode('ascii'), price, ts)

            except Exception:
                logging.exception("UDP error")

    def connect_and_login(self, ip, port, login, password):
        try:
            self.sock_TCP = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
            self.sock_TCP.connect((ip, port))

            message = protocol.pack_login_req(login, password)

            with self.tcp_send_lock:
                self.sock_TCP.sendall(message)

            t = threading.Thread(target=self.tcp_loop, daemon=True)
            t.start()

        except Exception:
            logging.exception(f"Connection error")

    def place_order(self, order_type, ticker, amount):
        #order_type: BUY =  0, SELL = 1
        try:
            message = protocol.pack_order_req(order_type, ticker, amount)

            with self.tcp_send_lock:
                self.sock_TCP.sendall(message)
            logging.info("Order placed via TCP")

        except Exception:
            logging.exception(f"Failed to place order")

    def get_snapshot(self):
        try:
            message = protocol.pack_snapshot_req()

            with self.tcp_send_lock:
                self.sock_TCP.sendall(message)
            logging.info("Snapshot request sent via TCP")

        except Exception:
            logging.exception(f"Failed to get snapshot")

    def tcp_loop(self):
        try:
            while self.running:
                header = protocol.recv_exact(self.sock_TCP, 5)
                if not header: 
                    break

                m_type, m_len = protocol.unpack_header(header)
                payload = protocol.recv_exact(self.sock_TCP, m_len)
                if not payload: 
                    break

                if m_type == protocol.MSG_RESPONSE:
                    state, code = protocol.unpack_response(payload)
                    success = (state == 0)
                    msg_text = protocol.MESSAGES.get(code, "Unknown")
                                          
                    self.is_logged_in = success
                    if not success:
                        self.sock_TCP.close()

                    self.signals.login_result.emit(success, msg_text)

                elif m_type == protocol.MSG_SNAPSHOT:
                    last_seq, history, balance, stocks = protocol.unpack_snapshot(payload)
                    self.signals.snapshot.emit(last_seq, history, balance, stocks)


                elif m_type == protocol.MSG_ORDER_RESP:
                    status, ticker, stock_amount, avg_price, current_balance = protocol.unpack_order_resp(payload)
                    self.signals.order_result.emit(status, ticker.decode('ascii'), avg_price, stock_amount, current_balance)

        except Exception:
            logging.exception(f"TCP Error")
