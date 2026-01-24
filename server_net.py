import protocol
import socket
import threading
import time
import struct
from datetime import datetime
from server_core import ExchangeEngine

HOST = ''
PORT_UDP = 5000
PORT_TCP = 5001
MAGIC = b'StonX'
VER = 0.1
COOKIE = 1
MCAST_GRP = '224.0.0.1'
TTL = 1

engine = ExchangeEngine()

def udp_listen(sock):
    while engine.running:
        try:
            data, addr = sock.recvfrom(4096)
            header = data[:5]
            m_type, m_len = protocol.unpack_header(header)

            if m_type == protocol.MSG_DISCOVERY_REQ:
                response = protocol.pack_discovery_resp(MAGIC, VER, PORT_TCP, COOKIE)
                sock.sendto(response, addr)
        except socket.timeout:
            continue
        except Exception as e:
            if engine.running:
                print(f"Błąd UDP Listen: {e}")

def udp_send(sock):
    while engine.running:
        try:
            message = protocol.pack_price_update(*engine.update_price())
            sock.sendto(message, (MCAST_GRP, PORT_UDP))
            time.sleep(0.25)            
        except Exception as e:
            if engine.running:
                time.sleep(0.25)
                print(f"Błąd UDP Send: {e}")

def client_handle(conn, addr):
        print(f"Połączono klienta TCP: {addr}")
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

                        print(f"Zalogowano {login}, wysłano snapshot.")
                    else:
                        response = protocol.pack_response(1, 1)
                        conn.sendall(response)
                        print(f"Nieudane logowanie: {login}")

                elif m_type == protocol.MSG_ORDER_REQ:
                    print("Odebrano żadanie zlecenia")
                    if authenticated_user is None:
                        response = protocol.pack_response(1, 403)
                        conn.sendall(response)
                        continue

                    order_type, ticker, amount = protocol.unpack_order_req(payload)
                    result, ticker, avg_price, stock_amount, balance = engine.process_order(authenticated_user, order_type, ticker.decode('ascii'), amount)

                    response = protocol.pack_order_resp(0 if result else 1, ticker.encode('ascii'), avg_price, stock_amount, balance)
                    conn.sendall(response)

                elif m_type == protocol.MSG_SNAPSHOT_REQ:
                    print("Odebrano żadanie snapshotu")
                    if authenticated_user is None:
                        response = protocol.pack_response(1, 403)
                        conn.sendall(response)
                        continue

                    snapshot = protocol.pack_snapshot(*engine.get_snapshot(authenticated_user))
                    conn.sendall(snapshot)

        except Exception as e:
            print(f"Błąd połączenia TCP z {addr}: {e}")

        finally:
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
        except Exception as e:
            if engine.running:
                print(f"Błąd TCP Accept: {e}")

def main():
    sock_udp = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock_udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, struct.pack('b', TTL))
    sock_udp.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_LOOP, 1)
    sock_udp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock_udp.bind(('', PORT_UDP))

    group = socket.inet_aton(MCAST_GRP)
    mreq = struct.pack('4sl', group, socket.INADDR_ANY)
    sock_udp.setsockopt(socket.IPPROTO_IP, socket.IP_ADD_MEMBERSHIP, mreq)
    sock_udp.settimeout(1)

    sock_tcp = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock_tcp.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock_tcp.bind(('0.0.0.0', PORT_TCP))
    sock_tcp.listen()

    udp_listen_thread = threading.Thread(target=udp_listen, args=(sock_udp,), daemon=True)
    udp_sending_thread = threading.Thread(target=udp_send, args=(sock_udp,), daemon=True)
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
    sock_udp.close()

if __name__ == '__main__':
    main()

