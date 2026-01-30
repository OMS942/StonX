import protocol
import socket
import threading
import time
import struct
import logging
from server_core import ExchangeEngine

HOST = ''
PORT_UDP = 5000
PORT_TCP = 5001
MCAST_GRP = '239.255.0.1'
TTL = 1

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s [%(levelname)s] %(message)s',
    handlers=[
        logging.FileHandler("server.log"),
        logging.StreamHandler()
    ]
)

engine = ExchangeEngine()

def udp_listen(sock):
    while engine.running:
        try:
            data, addr = sock.recvfrom(4096)
            header = data[:5]
            m_type, m_len = protocol.unpack_header(header)

            if m_type == protocol.MSG_DISCOVERY_REQ:
                response = protocol.pack_discovery_resp(PORT_TCP)
                sock.sendto(response, (MCAST_GRP, PORT_UDP))
        except socket.timeout:
            continue
        except Exception:
            if engine.running:
                logging.exception(f"UDP Listen Error")

def udp_send(sock):
    while engine.running:
        try:
            message = protocol.pack_price_update(*engine.update_price())
            sock.sendto(message, (MCAST_GRP, PORT_UDP))
            time.sleep(0.25)            
        except Exception:
            if engine.running:
                time.sleep(0.25)
                logging.exception(f"UDP Send Error")

def client_handle(conn, addr):
        logging.info(f"Client connected via TCP: {addr}")
        authenticated_user = None
        try:
             while engine.running:
                header = protocol.recv_exact(conn, 5)
                if not header:
                    break

                m_type, m_len = protocol.unpack_header(header)
                payload = protocol.recv_exact(conn, m_len)
                if not payload:
                    break

                if m_type == protocol.MSG_LOGIN_REQ:
                    login, password = protocol.unpack_login_req(payload)
                    if engine.authenticate(login, password):
                        response = protocol.pack_response(0, 0)
                        conn.sendall(response)

                        snapshot = protocol.pack_snapshot(*engine.get_snapshot(login))
                        conn.sendall(snapshot)

                        authenticated_user = login
                        if login not in engine.active_clients:
                            engine.active_clients[login] = set()
                        engine.active_clients[login].add(conn)

                        logging.info(f"Logged in {login}, sent snapshot")
                    else:
                        response = protocol.pack_response(1, 1)
                        conn.sendall(response)
                        logging.info(f"Login Failed: {login}")

                elif m_type == protocol.MSG_ORDER_REQ:
                    logging.info("Recived order request")
                    if authenticated_user is None:
                        response = protocol.pack_response(1, 403)
                        conn.sendall(response)
                        continue

                    order_type, ticker, amount = protocol.unpack_order_req(payload)
                    result, ticker, avg_price, stock_amount, balance = engine.process_order(authenticated_user, order_type, ticker.decode('ascii'), amount)

                    response = protocol.pack_order_resp(0 if result else 1, ticker, avg_price, stock_amount, balance)

                    for sock in engine.active_clients.get(authenticated_user, set()):
                        try:
                            sock.sendall(response)

                        except Exception:
                            continue

                elif m_type == protocol.MSG_SNAPSHOT_REQ:
                    logging.info("Recived snapshot request")
                    if authenticated_user is None:
                        response = protocol.pack_response(1, 403)
                        conn.sendall(response)
                        continue

                    snapshot = protocol.pack_snapshot(*engine.get_snapshot(authenticated_user))
                    conn.sendall(snapshot)

        except Exception:
            logging.exception(f"Connection error via TCP with {addr}")

        finally:
            if authenticated_user and conn in engine.active_clients.get(authenticated_user, set()):
                engine.active_clients[authenticated_user].remove(conn)
            conn.close()

def tcp_listen(sock):
    while engine.running:
        try:
            sock.settimeout(1.0)
            conn, addr = sock.accept()
            sock.settimeout(None)
            thread = threading.Thread(target=client_handle, args=(conn, addr), daemon=True)
            thread.start()
        except socket.timeout:
            continue
        except Exception:
            if engine.running:
                logging.exception(f"TCP Accept Error")

def main():
    sock_udp_rx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock_udp_rx.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock_udp_rx.bind(('', PORT_UDP))

    group = socket.inet_aton(MCAST_GRP)
    mreq = struct.pack('4sl', group, socket.INADDR_ANY)
    sock_udp_rx.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
    sock_udp_rx.settimeout(1)

    sock_udp_tx = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock_udp_tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack('b', TTL))
    sock_udp_tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_IF, socket.inet_aton('0.0.0.0'))
    sock_udp_tx.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)

    sock_tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock_tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock_tcp.bind(('0.0.0.0', PORT_TCP))
    sock_tcp.listen()

    udp_listen_thread = threading.Thread(target=udp_listen, args=(sock_udp_rx,), daemon=True)
    udp_sending_thread = threading.Thread(target=udp_send, args=(sock_udp_tx,), daemon=True)
    tcp_listen_thread = threading.Thread(target=tcp_listen, args=(sock_tcp,), daemon=True)

    udp_listen_thread.start()
    udp_sending_thread.start()
    tcp_listen_thread.start()

    try:
        while True:
            time.sleep(1)
    except KeyboardInterrupt:
        engine.running = False

    sock_tcp.close()
    sock_udp_rx.close()
    sock_udp_tx.close()

if __name__ == '__main__':
    main()

