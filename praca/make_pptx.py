#!/usr/bin/env python3
"""Prezentacja na obronę wg szablonu AGH (PowerPoint COM, pywin32).

    python praca/make_pptx.py --template szablon.pptx [--out praca/prezentacja.pptx] [--album 123456]

Szablon: AGH_prezentacja_3_idub_pl_2023.ppt zapisany jako .pptx (slajd 1 tytułowy, slajd 2 treść z logo).
Rysunki z praca/rys, diagram architektury z praca/rys/arch.png (wycięty z praca_inzynierska.docx).
"""
import argparse
import re
from pathlib import Path

import win32com.client as win32
from PIL import Image

HERE = Path(__file__).resolve().parent
RYS = HERE / "rys"

W, H = 1057.75, 595.0
X0, X1 = 40.0, W - 40.0          # marginesy treści
Y0, Y1 = 108.0, 532.0            # pod logo / nad dolnym paskiem


def rgb(hexstr):
    r, g, b = int(hexstr[0:2], 16), int(hexstr[2:4], 16), int(hexstr[4:6], 16)
    return r + g * 256 + b * 65536   # COM: BGR


GREEN = rgb("18683A")    # ciemna zieleń AGH (dolny pasek)
GREEN_L = rgb("4CA64C")  # jasna zieleń (górny pasek)
RED = rgb("A6192E")      # czerwień AGH
INK = rgb("1E1E1E")
MUTED = rgb("5F6368")
TINT = rgb("EEF5EF")     # karta: zielonkawe tło
GRAY = rgb("F3F3F3")
WHITE = rgb("FFFFFF")
FONT = "Calibri"

TITLE_PL = "Analiza wydajności i bezpieczeństwa systemu klient–serwer\nw warunkach emulowanej sieci komputerowej"


def text(slide, x, y, w, h, s, size=16, color=INK, bold=False, align=1, anchor=1, bullets=False, space=4, name=None):
    """Pole tekstowe; linie = akapity, **pogrubienie** w linii. align 1=lewo 2=środek; anchor 1=góra 3=środek."""
    sh = slide.Shapes.AddTextbox(1, x, y, w, h)
    if name:
        sh.Name = name
    fill_text(sh, s, size, color, bold, align, anchor, bullets, space)
    return sh


def fill_text(sh, s, size=16, color=INK, bold=False, align=1, anchor=1, bullets=False, space=4, margin=None):
    tf = sh.TextFrame
    try:
        tf.WordWrap = True
        tf.AutoSize = 0
    except Exception:   # komórki tabel nie mają tych właściwości
        pass
    tf.VerticalAnchor = anchor
    if margin is not None:
        tf.MarginLeft = tf.MarginRight = tf.MarginTop = tf.MarginBottom = margin
    lines = s.split("\n")
    spans, plain = [], []
    pos = 0
    for li, line in enumerate(lines):
        parts = re.split(r"(\*\*[^*]+\*\*)", line)
        for p in parts:
            if p.startswith("**") and p.endswith("**"):
                t = p[2:-2]
                spans.append((pos, len(t)))
            else:
                t = p
            plain.append(t)
            pos += len(t)
        if li < len(lines) - 1:
            plain.append("\r")
            pos += 1
    tr = tf.TextRange
    tr.Text = "".join(plain)
    tr.Font.Name = FONT
    tr.Font.Size = size
    tr.Font.Color.RGB = color
    tr.Font.Bold = bold
    tr.ParagraphFormat.Alignment = align
    tr.ParagraphFormat.LineRuleAfter = False   # odstęp w punktach, nie w liniach
    tr.ParagraphFormat.SpaceAfter = space
    for start, n in spans:
        tr.Characters(start + 1, n).Font.Bold = True
    if bullets:
        for i in range(1, len(lines) + 1):
            b = tr.Paragraphs(i, 1).ParagraphFormat.Bullet
            b.Visible = True
            b.Character = 8226
            b.Font.Color.RGB = GREEN
        tf.Ruler.Levels(1).FirstMargin = 0
        tf.Ruler.Levels(1).LeftMargin = 14
    return sh


def card(slide, x, y, w, h, fill=TINT, name=None):
    sh = slide.Shapes.AddShape(5, x, y, w, h)   # zaokrąglony prostokąt
    sh.Adjustments.SetItem(1, 0.06)
    sh.Fill.ForeColor.RGB = fill
    sh.Line.Visible = 0
    sh.Shadow.Visible = 0
    if name:
        sh.Name = name
    return sh


def badge(slide, x, y, d, label, fill=GREEN, size=16):
    sh = slide.Shapes.AddShape(9, x, y, d, d)   # koło
    sh.Fill.ForeColor.RGB = fill
    sh.Line.Visible = 0
    sh.Shadow.Visible = 0
    fill_text(sh, label, size=size, color=WHITE, bold=True, align=2, anchor=3, margin=0)
    return sh


def picture(slide, path, x, y, w=None, h=None):
    iw, ih = Image.open(path).size
    if w and h:   # zmieść w prostokącie, wyśrodkuj
        sc = min(w / iw, h / ih)
        pw, ph = iw * sc, ih * sc
        x, y = x + (w - pw) / 2, y + (h - ph) / 2
    elif w:
        pw, ph = w, w * ih / iw
    else:
        pw, ph = h * iw / ih, h
    return slide.Shapes.AddPicture(str(path), False, True, x, y, pw, ph)


def table(slide, rows, x, y, w, col_w, size=13, row_h=None, head_fill=GREEN):
    nr, nc = len(rows), len(rows[0])
    sh = slide.Shapes.AddTable(nr, nc, x, y, w, (row_h or 30) * nr)
    t = sh.Table
    for c, cw in enumerate(col_w, start=1):
        t.Columns(c).Width = cw
    for r in range(1, nr + 1):
        for c in range(1, nc + 1):
            cell = t.Cell(r, c)
            cs = cell.Shape
            head = r == 1
            cs.Fill.ForeColor.RGB = head_fill if head else (GRAY if r % 2 == 0 else WHITE)
            tf = cs.TextFrame
            tf.MarginLeft = tf.MarginRight = 6
            tf.MarginTop = tf.MarginBottom = 3
            val = rows[r - 1][c - 1]
            fill_text(cs, val, size=size, color=WHITE if head else INK, bold=head, space=0)
            tf.VerticalAnchor = 3
    return sh


def title(slide, s):
    text(slide, 175, 50, X1 - 175, 46, s, size=28, color=GREEN, bold=True, anchor=3, name="Tytuł")


def notes(slide, s):
    slide.NotesPage.Shapes.Placeholders(2).TextFrame.TextRange.Text = s


# ---------------------------------------------------------------- slajdy

def s_title(sl, album):
    for sh in list(sl.Shapes):
        if not sh.HasTextFrame:
            continue
        t = sh.TextFrame.TextRange.Text.strip()
        if t.startswith("Tytuł"):
            fill_text(sh, TITLE_PL, size=24, color=INK, bold=True, space=0)
            sh.Top, sh.Width, sh.Height = 105, 730, 72
        elif t == "Data":
            info = (f"**Oliwier Sajdak**, nr albumu {album}\n"
                    "Promotor: dr hab. inż. Jerzy Domżał\n"
                    "Wydział Informatyki, Elektroniki i Telekomunikacji\n"
                    "Kierunek: Elektronika i Telekomunikacja · rok akademicki 2026/2027")
            fill_text(sh, info, size=14, color=MUTED, space=2)
            sh.Top, sh.Width, sh.Height = 195, 730, 90
        elif t.startswith("Akademia"):
            sh.Top = 305
        elif t.startswith("AGH University"):
            sh.Top = 322
    notes(sl, "Dzień dobry. Przedstawię projekt inżynierski o wydajności i bezpieczeństwie systemu klient–serwer "
              "badanego w emulowanej sieci Mininet.")


def s_goal(sl):
    title(sl, "Cel i motywacja pracy")
    card(sl, X0, Y0, 420, Y1 - Y0)
    text(sl, X0 + 20, Y0 + 16, 380, 30, "Problem inżynierski", size=18, color=GREEN, bold=True)
    text(sl, X0 + 20, Y0 + 52, 380, 300,
         "Symulator giełdy ma trzy rodzaje ruchu o sprzecznych wymaganiach:\n"
         "**zlecenia** – krótkie, wymagają małego opóźnienia,\n"
         "**feed cen** (multicast, 4 ticki/s) – liczy się świeżość,\n"
         "**snapshoty** historii (do 1 MB) – liczy się przepływność.\n"
         "Duży transfer TCP zapełnia bufor węzła i RTT zleceń rośnie z 20 ms do setek milisekund. "
         "Do tego system jest jawny i nieodporny na ataki z sieci.",
         size=17, bullets=False, space=10)
    gx = X0 + 450
    text(sl, gx, Y0, X1 - gx, 60,
         "**Cel główny:** analiza wydajności i bezpieczeństwa systemu klient–serwer w sieci emulowanej oraz "
         "zaprojektowanie, implementacja i porównanie mechanizmów poprawiających jego działanie.",
         size=16, space=0)
    goals = [
        ("1", "Zmierzyć wpływ opóźnienia, strat, pasma i kolejki na system bazowy"),
        ("2", "Zbudować własny transport snapshotów nad UDP (RUDP) z kilkoma sterowaniami okna"),
        ("3", "Naprawiać straty feedu cen: NACK oraz FEC (powtórzenie, XOR)"),
        ("4", "Przeprowadzić ataki S1–S4 i zmierzyć skuteczność i koszt obron"),
    ]
    cw, ch = (X1 - gx - 20) / 2, 150
    for i, (n, s) in enumerate(goals):
        cx = gx + (i % 2) * (cw + 20)
        cy = Y0 + 96 + (i // 2) * (ch + 20)
        card(sl, cx, cy, cw, ch, fill=GRAY)
        badge(sl, cx + 14, cy + 14, 32, n, fill=GREEN if i < 3 else RED)
        text(sl, cx + 56, cy + 12, cw - 70, ch - 24, s, size=15, anchor=1)
    notes(sl, "Problem: trzy kanały o różnych wymaganiach dzielą jedno łącze. Duży snapshot po TCP zapycha kolejkę "
              "i opóźnia zlecenia. Cel główny i cztery cele szczegółowe: pomiar systemu bazowego, własny RUDP, "
              "naprawa strat feedu, bezpieczeństwo.")


def s_assumptions(sl):
    title(sl, "Założenia i pytania badawcze")
    hyp = [
        ("H1", "Sterowanie oknem reagujące na wzrost opóźnienia utrzyma RTT zleceń blisko RTT ścieżki mimo dużych transferów."),
        ("H2", "Sterowanie, które nie traktuje każdej straty jako przeciążenia, skróci pobieranie snapshotów przy losowych stratach."),
        ("H3", "FEC naprawi straty feedu szybciej niż NACK, kosztem pasma."),
        ("H4", "Standardowe mechanizmy kryptograficzne zatrzymają ataki przy małym koszcie wydajności."),
    ]
    y = Y0
    for k, s in hyp:
        badge(sl, X0, y + 4, 40, k, size=14)
        text(sl, X0 + 54, y, 530, 80, s, size=16, anchor=1)
        y += 104
    rx = X0 + 620
    card(sl, rx, Y0, X1 - rx, Y1 - Y0)
    text(sl, rx + 18, Y0 + 14, X1 - rx - 36, 30, "Założenia i wymagania", size=18, color=GREEN, bold=True)
    text(sl, rx + 18, Y0 + 50, X1 - rx - 36, 360,
         "Niezmieniony kod aplikacji (Python) na stosie TCP/IP Linuksa\n"
         "Mininet: gwiazda klienci–przełącznik–serwer, netem + tbf\n"
         "1–50 klientów, 10–100 Mb/s, RTT 0–200 ms, straty 0–10%, kolejka 40–1000 pakietów\n"
         "Snapshot 20 KB – 1 MB, feed 4 ticki/s, zlecenie co 0,1 s\n"
         "Każda konfiguracja ≥ 3 powtórzenia, jeden wiersz metryk na przebieg\n"
         "Narzut liczony osobno: dane, ACK, retransmisje, FEC",
         size=14, bullets=True, space=7)
    notes(sl, "Cztery hipotezy, które weryfikuję na końcu. Po prawej zakres parametrów: emulacja pozwala uruchomić "
              "ten sam kod co w realnym systemie i powtarzać setki przebiegów.")


def s_review(sl):
    title(sl, "Przegląd istniejących rozwiązań")
    rows = [
        ["Rozwiązanie", "Zalety", "Ograniczenia", "Wykorzystanie w pracy"],
        ["TCP Reno / CUBIC", "niezawodność, kolejność, w jądrze", "HOL, strata = przeciążenie, bufferbloat", "wariant bazowy A, A2"],
        ["TCP Vegas, LEDBAT", "reagują na kolejkę, krótkie bufory", "ustępują pasma TCP", "idea AIMD opóźnieniowego (C2)"],
        ["QUIC (RFC 9000)", "strumienie bez HOL, TLS 1.3, nonce", "punkt–punkt, mechanizmy trudno mierzyć osobno", "punkt odniesienia, dalsze prace"],
        ["FEC XOR (RFC 5109)", "naprawa bez czekania na RTT", "narzut 1/K, 1 strata na blok", "snapshoty (D) i feed (X4)"],
        ["TLS, HMAC, Ed25519", "poufność, integralność, podpis", "koszt CPU i bajtów", "obrony S1–S3"],
        ["Token bucket, CUSUM", "prosty limit, szybka detekcja zmian", "fałszywe alarmy przy zatorze", "obrony S4"],
    ]
    table(sl, rows, X0, Y0, X1 - X0, [190, 250, 290, 248], size=14, row_h=44)
    text(sl, X0, Y1 - 52, X1 - X0, 50,
         "Środowisko: **Mininet** (prawdziwy stos Linuksa, niezmieniona aplikacja) zamiast symulatora ns-3 "
         "(wymaga przepisania aplikacji na model) czy kontenerów Docker z netem (trudniejsza automatyzacja topologii).",
         size=13, color=MUTED, space=0)
    notes(sl, "Zestawienie technologii, na których się opieram. Własny RUDP łączy pomysły z TCP, Vegas/LEDBAT i FEC; "
              "QUIC robi podobne rzeczy, ale jako gotowa biblioteka nie pozwala mierzyć mechanizmów osobno.")


def s_arch(sl, arch):
    title(sl, "Koncepcja i architektura systemu")
    picture(sl, arch, X0, Y0, 640, Y1 - Y0 - 10)
    rx = X0 + 665
    text(sl, rx, Y0, X1 - rx, 30, "Stanowisko badawcze", size=18, color=GREEN, bold=True)
    text(sl, rx, Y0 + 36, X1 - rx, 170,
         "Hosty Mininet: serwer, N klientów (boty), napastnik hA\n"
         "Łącza TCLink: pasmo, opóźnienie, straty, kolejka\n"
         "Skrypt run_experiment.py: przebieg → metrics.csv",
         size=14, bullets=True, space=6)
    text(sl, rx, Y0 + 210, X1 - rx, 30, "Decyzje projektowe", size=18, color=GREEN, bold=True)
    text(sl, rx, Y0 + 246, X1 - rx, 180,
         "Trzy kanały rozdzielone wg wymagań\n"
         "Własny RUDP zamiast QUIC: każdy mechanizm włączany i mierzony osobno\n"
         "Każdy mechanizm na osobnej gałęzi git, warianty jako flagi",
         size=14, bullets=True, space=6)
    notes(sl, "Serwer ma cztery wątki: TCP dla zleceń, multicast dla cen, transfer RUDP i logger metryk. Klient ma "
              "odpowiadające pętle. Wszystko w Mininecie, łącza z netem. Własny transport wybrałem, żeby móc mierzyć "
              "okno, retransmisje i FEC osobno.")


def s_impl(sl):
    title(sl, "Realizacja: wkład własny")
    cols = [
        ("Transport RUDP", GREEN,
         "chunki 1187 B, ACK per chunk\nSelective Repeat, RTO (RFC 6298, Karn)\nszybka retransmisja\n"
         "okno: stałe, AIMD stratowe, AIMD opóźnieniowe\nFEC XOR co K chunków"),
        ("Strumień cen", GREEN,
         "wykrywanie luk w numerach seq\nNACK: brakujące ticki po TCP\nFEC: powtórzenie R = 3\nFEC: parzystość XOR K = 4"),
        ("Bezpieczeństwo", RED,
         "TLS 1.3 + hasła scrypt\nHMAC / Ed25519 na feedzie\nnonce + HMAC w ACK RUDP\ntoken bucket, detektor CUSUM\n9 skryptów ataku (host hA)"),
    ]
    cw = (X1 - X0 - 40) / 3
    ch = 270
    for i, (head, col, body) in enumerate(cols):
        cx = X0 + i * (cw + 20)
        card(sl, cx, Y0, cw, ch, fill=GRAY)
        text(sl, cx + 18, Y0 + 14, cw - 36, 30, head, size=19, color=col, bold=True)
        text(sl, cx + 18, Y0 + 52, cw - 36, ch - 64, body, size=14, bullets=True, space=5)
    stats = [("895", "przebiegów eksperymentów"), ("6", "wariantów transportu snapshotów"),
             ("9", "scenariuszy ataku"), ("200", "kolumn wyników na przebieg")]
    sw = (X1 - X0) / 4
    for i, (big, small) in enumerate(stats):
        sx = X0 + i * sw
        text(sl, sx, Y0 + ch + 22, sw, 56, big, size=40, color=GREEN, bold=True, align=2, space=0)
        text(sl, sx, Y0 + ch + 80, sw, 30, small, size=13, color=MUTED, align=2, space=0)
    notes(sl, "To jest mój wkład: cały transport RUDP od zera, naprawa strat feedu, zabezpieczenia i skrypty ataków "
              "oraz framework pomiarowy. Wyzwanie: błąd pomiaru RTT przez GIL Pythona – znaleziony w danych, "
              "poprawiony i 150 przebiegów powtórzono.")


def s_perf(sl):
    title(sl, "Wyniki: kolejkowanie i losowe straty")
    picture(sl, RYS / "e2_order_rtt.png", X0, Y0, 470, Y1 - Y0)
    rx = X0 + 490
    picture(sl, RYS / "e1_snapshot_vs_loss.png", rx, Y0, X1 - rx, 230)
    sw = (X1 - rx) / 2
    callouts = [("28 ms", "zamiast 330 ms", "mediana RTT zleceń, kolejka 1000 pakietów (C2 wobec TCP)"),
                ("0,9 s", "zamiast 4,8 s", "pobranie snapshotu 200 KB, RTT 100 ms, 2% strat (C2 wobec TCP)")]
    for i, (big, mid, small) in enumerate(callouts):
        sx = rx + i * sw
        text(sl, sx, Y0 + 250, sw - 10, 50, big, size=36, color=GREEN, bold=True, space=0)
        text(sl, sx, Y0 + 300, sw - 10, 26, mid, size=16, color=INK, bold=True, space=0)
        text(sl, sx, Y0 + 328, sw - 10, 60, small, size=13, color=MUTED, space=0)
    text(sl, rx, Y1 - 36, X1 - rx, 34, "Koszt: kilkukrotnie wyższe CPU (Python) i ustępowanie pasma TCP na wspólnym łączu.",
         size=13, color=RED, space=0)
    notes(sl, "Lewy wykres: przy dużej kolejce TCP podnosi RTT zleceń do 330 ms, AIMD opóźnieniowe trzyma 28 ms. "
              "Prawy: przy stratach sterowanie, które nie zmniejsza okna po każdej stracie, pobiera snapshot ok. 5 razy "
              "szybciej. Prosty AIMD stratowy (C) jest gorszy od TCP.")


def s_feed(sl):
    title(sl, "Wyniki: naprawa strat w strumieniu cen")
    picture(sl, RYS / "f1_feed_loss.png", X0, Y0, 620, 250)
    text(sl, X0, Y0 + 272, 620, 150,
         "Czas naprawy wyznacza odstęp ticków (250 ms): luka jest widoczna dopiero przy następnym ticku\n"
         "Powtórzenie naprawia od razu, NACK dodaje RTT, XOR czeka na parzystość końca bloku\n"
         "Koszt NACK rośnie z liczbą klientów (każdy prosi osobno), FEC idzie raz multicastem",
         size=15, bullets=True, space=8)
    rx = X0 + 650
    rows = [["Wariant", "Strata", "P99", "Narzut"],
            ["bez naprawy", "≈ 2·p", "12 ms", "0%"],
            ["NACK", "0%", "284 ms", "per klient"],
            ["powtórzenie R=3", "0%", "262 ms", "251%"],
            ["XOR K=4", "0%", "623 ms", "28%"]]
    table(sl, rows, rx, Y0, X1 - rx, [118, 58, 70, X1 - rx - 246], size=14, row_h=40)
    text(sl, rx, Y0 + 222, X1 - rx, 26, "przy 2% strat, RTT 20 ms, 10 klientów", size=12, color=MUTED, space=0)
    text(sl, rx, Y0 + 270, X1 - rx, 60, "0%", size=44, color=GREEN, bold=True, space=0)
    text(sl, rx, Y0 + 330, X1 - rx, 60, "ticków utraconych przy każdej z trzech napraw, aż do 10% strat na łącze",
         size=15, color=INK, space=0)
    notes(sl, "Seria F, 84 przebiegi. Wszystkie trzy mechanizmy dają zero utraconych ticków. Różnią się czasem i kosztem: "
              "powtórzenie najszybsze, ale 2,5 razy więcej pasma; XOR tani, ale czeka na koniec bloku; koszt NACK "
              "rośnie z liczbą klientów, bo każdy prosi osobno.")


def s_sec(sl):
    title(sl, "Wyniki: bezpieczeństwo (S1–S4)")
    rows = [
        ["Atak", "Bez obrony", "Obrona", "Z obroną", "Koszt obrony"],
        ["S1 podsłuch", "5/5 haseł, zlecenia, salda", "TLS 1.3 + scrypt", "0 haseł", "CPU +46–58%, logowanie +1 RTT"],
        ["S2 fałszywy feed", "100% fałszywych ticków", "HMAC / Ed25519", "0% (HMAC: insider 100%)", "+60% / +220% datagramu"],
        ["S3 fałszywe ACK", "8 snapshotów zamiast 114", "nonce + HMAC ACK", "114 snapshotów", "+8 B na chunk i ACK"],
        ["S3 optimistic ACK", "RTT ofiar 22 → 123 ms", "nonce + HMAC ACK", "RTT ofiar 26–32 ms", "weryfikacja każdego ACK"],
        ["S4 zalew", "RTT ofiar 2,5–20 s", "token bucket + CUSUM", "0,5 s, ban po 0,6–1,1 s", "fałszywe bany przy zatorze"],
        ["S4 zgadywanie haseł", "hasło po 13 s", "token bucket", "nie złamane", "brak mierzalnego"],
    ]
    table(sl, rows, X0, Y0, X1 - X0, [170, 210, 180, 200, 218], size=15, row_h=50)
    text(sl, X0, Y1 - 60, X1 - X0, 58,
         "Wszystkie obrony zatrzymały swoje ataki bez zmiany RTT zleceń. Otwarte: saldo w nieszyfrowanym snapshocie "
         "RUDP, CPU zużywane na odrzucanie fałszywych ACK, fałszywe alarmy detektora przy przeciążeniu.",
         size=13, color=MUTED, space=0)
    notes(sl, "165 przebiegów, napastnik hA w tej samej sieci. Ciekawe wnioski: HMAC z kluczem grupowym nie chroni przed "
              "zalogowanym klientem, dopiero podpis Ed25519. Token bucket nie pomaga na zalew, bo odrzucenie zlecenia "
              "kosztuje prawie tyle co obsługa – dopiero CUSUM z banem.")


def s_summary(sl):
    title(sl, "Podsumowanie i wnioski")
    rows = [
        ["Hipoteza", "Wynik", "Weryfikacja"],
        ["H1 opóźnieniowe okno", "RTT zleceń 28 ms zamiast 330 ms; ustępuje TCP na wspólnym łączu", "potwierdzona"],
        ["H2 odporność na straty", "snapshot 0,9 s zamiast 4,8 s; AIMD stratowy gorszy od TCP", "potwierdzona"],
        ["H3 FEC szybszy niż NACK", "powtórzenie tak (262 vs 284 ms), XOR wolniejszy przy 4 tickach/s", "częściowo"],
        ["H4 tanie zabezpieczenia", "wszystkie ataki zatrzymane; TLS kosztuje CPU, HMAC nie chroni przed insiderem", "potwierdzona"],
    ]
    sh = table(sl, rows, X0, Y0, X1 - X0, [210, 608, 160], size=14, row_h=46)
    t = sh.Table
    for r in range(2, 6):
        tr = t.Cell(r, 3).Shape.TextFrame.TextRange
        tr.Font.Bold = True
        tr.Font.Color.RGB = GREEN if "potw" in tr.Text else RED
    text(sl, X0, Y0 + 260, X1 - X0, 30, "Kierunki dalszych prac", size=18, color=GREEN, bold=True)
    text(sl, X0, Y0 + 296, (X1 - X0) / 2 - 10, 130,
         "porównanie własnego transportu z QUIC\nszyfrowanie snapshotów RUDP (DTLS)\npacing i skumulowane ACK (SACK)",
         size=15, bullets=True, space=6)
    text(sl, X0 + (X1 - X0) / 2 + 10, Y0 + 296, (X1 - X0) / 2 - 10, 130,
         "detektor uczony na ruchu normalnym (Isolation Forest)\nadaptacyjny dobór K w FEC\npętla transportowa w kodzie natywnym",
         size=15, bullets=True, space=6)
    notes(sl, "Weryfikacja hipotez: trzy potwierdzone, H3 częściowo – przy wolnym feedzie XOR musi czekać na blok. "
              "Cel pracy osiągnięty: zmierzone, zaimplementowane i porównane mechanizmy wydajności i bezpieczeństwa.")


def s_end(sl):
    for sh in list(sl.Shapes):
        if not sh.HasTextFrame:
            continue
        t = sh.TextFrame.TextRange.Text.strip()
        if t.startswith("Analiza"):
            fill_text(sh, "Dziękuję za uwagę", size=36, color=INK, bold=True, space=0)
        elif t.startswith("Oliwier"):
            fill_text(sh, "Oliwier Sajdak · promotor: dr hab. inż. Jerzy Domżał", size=14, color=MUTED, space=0)
    notes(sl, "Dziękuję, chętnie odpowiem na pytania.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--out", default=str(HERE / "prezentacja_obrona.pptx"))
    ap.add_argument("--arch", default=str(RYS / "arch.png"))
    ap.add_argument("--album", default="……")
    ap.add_argument("--pdf")
    a = ap.parse_args()

    app = win32.Dispatch("PowerPoint.Application")
    pres = app.Presentations.Open(str(Path(a.template).resolve()), False, False, False)
    try:
        builders = [s_goal, s_assumptions, s_review, lambda s: s_arch(s, a.arch), s_impl, s_perf, s_feed, s_sec,
                    s_summary]
        s_title(pres.Slides(1), a.album)
        content = pres.Slides(2)
        for i in range(len(builders) - 1):
            content.Duplicate()
        pres.Slides(1).Duplicate().MoveTo(pres.Slides.Count)
        for i, b in enumerate(builders):
            b(pres.Slides(2 + i))
        s_end(pres.Slides(pres.Slides.Count))
        out = str(Path(a.out).resolve())
        pres.SaveAs(out, 24)
        if a.pdf:
            pres.SaveAs(str(Path(a.pdf).resolve()), 32)
        print("zapisano", out, "slajdów:", pres.Slides.Count)
    finally:
        pres.Close()


if __name__ == "__main__":
    main()
