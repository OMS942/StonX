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
    notes(sl, "[ok. 15 s]\n"
              "Dzień dobry. Nazywam się Oliwier Sajdak, promotorem pracy jest dr hab. inż. Jerzy Domżał. "
              "Temat to analiza wydajności i bezpieczeństwa systemu klient–serwer w emulowanej sieci komputerowej.\n"
              "Od razu przejdź dalej, nie czytaj slajdu.")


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
         size=17, space=10)
    gx = X0 + 450
    text(sl, gx, Y0, X1 - gx, 60,
         "**Cel główny:** analiza wydajności i bezpieczeństwa systemu klient–serwer w sieci emulowanej oraz "
         "zaprojektowanie, implementacja i porównanie mechanizmów poprawiających jego działanie.",
         size=16, space=0)
    goals = [
        ("1", "Zmierzyć wpływ opóźnienia, strat, pasma i kolejki na system bazowy"),
        ("2", "Zbudować własny transport snapshotów nad UDP (RUDP) z kilkoma sterowaniami okna"),
        ("3", "Naprawiać straty feedu cen: żądania brakujących ticków i korekcja błędów w przód"),
        ("4", "Przeprowadzić ataki (podsłuch, fałszowanie, ataki na RUDP, zalewanie) i zmierzyć koszt obron"),
    ]
    cw, ch = (X1 - gx - 20) / 2, 150
    for i, (n, s) in enumerate(goals):
        cx = gx + (i % 2) * (cw + 20)
        cy = Y0 + 96 + (i // 2) * (ch + 20)
        card(sl, cx, cy, cw, ch, fill=GRAY)
        badge(sl, cx + 14, cy + 14, 32, n, fill=GREEN if i < 3 else RED)
        text(sl, cx + 56, cy + 12, cw - 70, ch - 24, s, size=15, anchor=1)
    notes(sl, "[ok. 60 s]\n"
              "Badany system to symulator giełdy: serwer i klienci-boty. Ma trzy rodzaje ruchu, każdy z innymi "
              "wymaganiami. Zlecenia są małe i muszą dojść szybko. Ceny idą multicastem cztery razy na sekundę "
              "i liczy się, żeby były świeże. Snapshoty to historia cen do 1 MB, tu liczy się przepływność.\n"
              "Problem: wszystko dzieli jedno łącze. Gdy snapshot idzie po TCP, zapełnia bufor w przełączniku "
              "i zlecenia czekają w kolejce – RTT rośnie z 20 ms do setek milisekund. Drugi problem: system nie "
              "ma żadnych zabezpieczeń.\n"
              "Stąd cel: zmierzyć, jak sieć wpływa na system, zaprojektować mechanizmy, które to poprawiają, "
              "i sprawdzić bezpieczeństwo. Cztery cele szczegółowe po prawej – do każdego wrócę w wynikach.")


def s_assumptions(sl):
    title(sl, "Założenia i pytania badawcze")
    hyp = [
        "Sterowanie oknem reagujące na wzrost opóźnienia utrzyma RTT zleceń blisko RTT ścieżki mimo dużych transferów.",
        "Sterowanie, które nie traktuje każdej straty jako przeciążenia, skróci pobieranie snapshotów przy losowych stratach.",
        "Korekcja błędów w przód naprawi straty feedu szybciej niż żądanie retransmisji, kosztem pasma.",
        "Standardowe mechanizmy kryptograficzne zatrzymają ataki przy małym koszcie wydajności.",
    ]
    y = Y0
    for i, s in enumerate(hyp, start=1):
        badge(sl, X0, y + 4, 40, str(i), size=16)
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
         "Narzut liczony osobno: dane, potwierdzenia, retransmisje, nadmiarowość",
         size=14, bullets=True, space=7)
    notes(sl, "[ok. 45 s]\n"
              "Pracę zaplanowałem wokół czterech pytań badawczych – na końcu pokażę, które się potwierdziły.\n"
              "Pierwsze: czy sterowanie oknem, które reaguje na rosnące opóźnienie, a nie dopiero na stratę, "
              "utrzyma krótką kolejkę. Drugie: czy przy losowych stratach opłaca się nie zwalniać po każdej "
              "stracie, jak robi TCP. Trzecie: czy korekcja błędów w przód naprawia straty cen szybciej niż "
              "proszenie o retransmisję. Czwarte: czy zabezpieczenia są tanie.\n"
              "Po prawej zakres badań – w skrócie: ten sam kod co w prawdziwym systemie, sieć emulowana, "
              "parametry od sieci lokalnej do słabego łącza, każda konfiguracja powtarzana co najmniej trzy razy.")


def s_review(sl):
    title(sl, "Przegląd istniejących rozwiązań")
    rows = [
        ["Rozwiązanie", "Zalety", "Ograniczenia", "Wykorzystanie w pracy"],
        ["TCP Reno / CUBIC", "niezawodność, kolejność, w jądrze", "blokada kolejki, strata = przeciążenie", "system bazowy"],
        ["TCP Vegas, LEDBAT", "reagują na kolejkę, krótkie bufory", "ustępują pasma TCP", "AIMD opóźnieniowe w RUDP"],
        ["QUIC (RFC 9000)", "strumienie, TLS 1.3, szyfrowane ACK", "punkt–punkt, mechanizmy trudno mierzyć osobno", "punkt odniesienia"],
        ["FEC XOR (RFC 5109)", "naprawa bez czekania na RTT", "narzut 1/K, 1 strata na blok", "snapshoty i feed cen"],
        ["TLS, HMAC, Ed25519", "poufność, integralność, podpis", "koszt CPU i bajtów", "ochrona haseł, feedu, ACK"],
        ["Token bucket, CUSUM", "prosty limit, szybka detekcja zmian", "fałszywe alarmy przy zatorze", "ochrona dostępności"],
    ]
    table(sl, rows, X0, Y0, X1 - X0, [190, 250, 290, 248], size=14, row_h=44)
    text(sl, X0, Y1 - 52, X1 - X0, 50,
         "Środowisko: **Mininet** (prawdziwy stos Linuksa, niezmieniona aplikacja) zamiast symulatora ns-3 "
         "(wymaga przepisania aplikacji na model) czy kontenerów Docker z netem (trudniejsza automatyzacja topologii).",
         size=13, color=MUTED, space=0)
    notes(sl, "[ok. 30 s – nie czytaj tabeli, wskaż tylko trzy rzeczy]\n"
              "Opieram się na znanych rozwiązaniach. Z TCP Vegas i LEDBAT wziąłem pomysł reagowania na opóźnienie, "
              "z RFC 5109 – prosty kod parzystości XOR. QUIC rozwiązuje podobne problemy, ale jako gotowa biblioteka "
              "nie pozwala mierzyć okna, retransmisji i korekcji błędów osobno – dlatego zbudowałem własny transport.\n"
              "Środowisko: Mininet, bo uruchamia niezmieniony kod na prawdziwym stosie Linuksa.\n"
              "Jeśli zapytają o ns-3: dyskretny symulator, pełna powtarzalność, ale trzeba by przepisać aplikację.")


def s_arch(sl, arch):
    title(sl, "Koncepcja i architektura systemu")
    picture(sl, arch, X0, Y0, 640, Y1 - Y0 - 10)
    rx = X0 + 665
    text(sl, rx, Y0, X1 - rx, 30, "Stanowisko badawcze", size=18, color=GREEN, bold=True)
    text(sl, rx, Y0 + 36, X1 - rx, 170,
         "Hosty Mininet: serwer, N klientów (boty), napastnik\n"
         "Łącza TCLink: pasmo, opóźnienie, straty, kolejka\n"
         "Skrypt run_experiment.py: przebieg → metrics.csv",
         size=14, bullets=True, space=6)
    text(sl, rx, Y0 + 210, X1 - rx, 30, "Decyzje projektowe", size=18, color=GREEN, bold=True)
    text(sl, rx, Y0 + 246, X1 - rx, 180,
         "Trzy kanały rozdzielone wg wymagań\n"
         "Własny RUDP zamiast QUIC: każdy mechanizm włączany i mierzony osobno\n"
         "Każdy mechanizm na osobnej gałęzi git, warianty jako flagi",
         size=14, bullets=True, space=6)
    notes(sl, "[ok. 60 s]\n"
              "Tak wygląda system. Po lewej serwer, po prawej klienci, w środku przełącznik Mininetu, na którego "
              "łączach ustawiam pasmo, opóźnienie, straty i długość kolejki.\n"
              "Trzy kanały: zlecenia po TCP, ceny multicastem UDP, a snapshoty po TCP albo moim protokołem RUDP – "
              "niebieskie bloki to część, którą dopisałem od zera.\n"
              "Do badań bezpieczeństwa w tej samej sieci jest dodatkowy host napastnika.\n"
              "Każdy przebieg kończy się jednym wierszem w metrics.csv, więc setki przebiegów porównuję jedną tabelą.\n"
              "Każdy mechanizm był rozwijany na osobnej gałęzi, żeby dało się łatwo wrócić do wariantu.")


def s_impl(sl):
    title(sl, "Realizacja: wkład własny")
    cols = [
        ("Transport RUDP", GREEN,
         "chunki 1187 B, potwierdzenie każdego\nselektywna retransmisja, RTO jak w TCP\nszybka retransmisja\n"
         "okno: stałe, AIMD stratowe, AIMD opóźnieniowe\nparzystość XOR co K chunków"),
        ("Strumień cen", GREEN,
         "wykrywanie luk w numerach sekwencyjnych\nżądanie brakujących ticków po TCP\nkażdy datagram niesie 3 poprzednie ticki\n"
         "parzystość XOR co 4 ticki"),
        ("Bezpieczeństwo", RED,
         "TLS 1.3 + hasła scrypt\nHMAC / podpis Ed25519 na feedzie\nlosowe nonce + HMAC w potwierdzeniach\n"
         "limit tempa, detektor anomalii CUSUM\n9 skryptów ataku"),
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
    notes(sl, "[ok. 50 s – to jest slajd o Twoim wkładzie, mów w pierwszej osobie]\n"
              "Zaprojektowałem i zaimplementowałem trzy rzeczy.\n"
              "Pierwsza – transport RUDP: snapshot dzielę na chunki, każdy jest potwierdzany, serwer powtarza "
              "tylko zgubione, czas oczekiwania liczy jak TCP. Napisałem trzy sterowania oknem: stałe, AIMD "
              "reagujące na straty i AIMD reagujące na opóźnienie, plus opcjonalną parzystość XOR.\n"
              "Druga – naprawa strat w strumieniu cen: klient prosi o brakujące ticki albo odtwarza je z nadmiarowości.\n"
              "Trzecia – zabezpieczenia i skrypty ataków.\n"
              "Do tego framework pomiarowy: łącznie 895 przebiegów.\n"
              "Jedno zdanie o trudnościach: w danych znalazłem błąd pomiaru RTT spowodowany przez GIL Pythona – "
              "poprawiłem go i powtórzyłem 150 przebiegów.")


def s_perf(sl):
    title(sl, "Wyniki: kolejkowanie i losowe straty")
    picture(sl, RYS / "p_queue.png", X0, Y0, 480, 290)
    rx = X0 + 500
    picture(sl, RYS / "p_loss.png", rx, Y0, X1 - rx, 290)
    callouts = [(X0, 480, "28 ms zamiast 330 ms", "mediana RTT zleceń przy pełnym buforze: AIMD opóźnieniowe wobec TCP"),
                (rx, X1 - rx, "0,9 s zamiast 4,8 s", "pobranie snapshotu przy RTT 100 ms i 2% strat: AIMD opóźnieniowe wobec TCP")]
    for x, w, big, small in callouts:
        text(sl, x, Y0 + 305, w, 44, big, size=28, color=GREEN, bold=True, space=0)
        text(sl, x, Y0 + 350, w, 44, small, size=13, color=MUTED, space=0)
    text(sl, X0, Y1 - 28, X1 - X0, 26,
         "Koszt: kilkukrotnie wyższe zużycie CPU (Python) i ustępowanie pasma TCP na wspólnym łączu.",
         size=13, color=RED, space=0)
    notes(sl, "[ok. 75 s – najważniejszy slajd wydajności]\n"
              "Lewy wykres: pięciu klientów pobiera snapshoty, a ja mierzę, ile czeka zlecenie. Przy dużym buforze "
              "TCP trzyma kolejkę pełną i zlecenie czeka 330 ms. Osobne połączenie TCP prawie nie pomaga, bo bufor "
              "w przełączniku jest wspólny. Mój RUDP z oknem reagującym na opóźnienie trzyma 28 ms, czyli prawie "
              "samo RTT ścieżki – to potwierdza pierwsze pytanie.\n"
              "Prawy wykres: losowe straty przy RTT 100 ms. TCP traktuje każdą stratę jak przeciążenie i zwalnia – "
              "przy 2% strat pobiera snapshot 4,8 s, mój wariant 0,9 s. Ciekawostka: prosty AIMD stratowy (żółty) "
              "jest gorszy od TCP, bo nie ma mechanizmów, które TCP dopracowywał latami.\n"
              "Uczciwie o kosztach: RUDP w Pythonie zużywa kilka razy więcej CPU niż TCP w jądrze i na wspólnym "
              "łączu ustępuje pasma TCP.")


def s_feed(sl):
    title(sl, "Wyniki: naprawa strat w strumieniu cen")
    picture(sl, RYS / "f1_feed_loss.png", X0, Y0, 620, 250)
    text(sl, X0, Y0 + 272, 620, 150,
         "Czas naprawy wyznacza odstęp ticków (250 ms): luka jest widoczna dopiero przy następnym ticku\n"
         "Powtórzenie naprawia od razu, żądanie dodaje RTT, XOR czeka na parzystość końca bloku\n"
         "Koszt żądań rośnie z liczbą klientów (każdy prosi osobno), nadmiarowość idzie raz multicastem",
         size=15, bullets=True, space=8)
    rx = X0 + 650
    rows = [["Wariant", "Strata", "P99", "Narzut"],
            ["bez naprawy", "≈ 2·p", "12 ms", "0%"],
            ["żądanie brakujących", "0%", "284 ms", "per klient"],
            ["powtórzenie 3 ticków", "0%", "262 ms", "251%"],
            ["parzystość XOR", "0%", "623 ms", "28%"]]
    table(sl, rows, rx, Y0, X1 - rx, [140, 54, 64, X1 - rx - 258], size=13, row_h=40)
    text(sl, rx, Y0 + 222, X1 - rx, 26, "przy 2% strat, RTT 20 ms, 10 klientów", size=12, color=MUTED, space=0)
    text(sl, rx, Y0 + 270, X1 - rx, 60, "0%", size=44, color=GREEN, bold=True, space=0)
    text(sl, rx, Y0 + 330, X1 - rx, 60, "ticków utraconych przy każdej z trzech napraw, aż do 10% strat na łącze",
         size=15, color=INK, space=0)
    notes(sl, "[ok. 60 s]\n"
              "Strumień cen idzie multicastem bez potwierdzeń, więc straty widzi aplikacja. Porównałem trzy naprawy: "
              "klient prosi o brakujący tick po TCP, każdy datagram niesie dodatkowo trzy poprzednie ticki, albo "
              "co cztery ticki serwer wysyła pakiet parzystości XOR.\n"
              "Lewy wykres: bez naprawy aplikacja traci tyle ticków, ile sieć; każda naprawa daje zero.\n"
              "Różnica jest w czasie i koszcie – tabela. Powtórzenie jest najszybsze, ale zwiększa ruch 2,5 raza. "
              "XOR kosztuje tylko 28%, ale musi czekać na koniec bloku, więc przy czterech tickach na sekundę jest "
              "najwolniejszy. Żądanie jest tanie przy kilku klientach, ale jego koszt rośnie z liczbą klientów.\n"
              "Wniosek: trzecie pytanie potwierdza się tylko częściowo – szybciej działa powtórzenie, XOR nie.")


def s_sec(sl):
    title(sl, "Wyniki: bezpieczeństwo")
    rows = [
        ["Atak", "Bez obrony", "Obrona", "Z obroną", "Koszt obrony"],
        ["Podsłuch", "5/5 haseł, zlecenia, salda", "TLS 1.3 + scrypt", "0 haseł", "CPU +46–58%, logowanie +1 RTT"],
        ["Fałszywe ceny", "100% fałszywych ticków", "HMAC / Ed25519", "0% (HMAC: insider 100%)", "+60% / +220% datagramu"],
        ["Fałszywe ACK", "8 snapshotów zamiast 114", "nonce + HMAC w ACK", "114 snapshotów", "+8 B na chunk i ACK"],
        ["Przedwczesne ACK", "RTT ofiar 22 → 123 ms", "nonce + HMAC w ACK", "RTT ofiar 26–32 ms", "weryfikacja każdego ACK"],
        ["Zalew zleceniami", "RTT ofiar 2,5–20 s", "limit tempa + CUSUM", "0,5 s, ban po 0,6–1,1 s", "fałszywe bany przy zatorze"],
        ["Zgadywanie haseł", "hasło po 13 s", "limit tempa", "nie złamane", "brak mierzalnego"],
    ]
    table(sl, rows, X0, Y0, X1 - X0, [170, 210, 180, 200, 218], size=15, row_h=50)
    text(sl, X0, Y1 - 60, X1 - X0, 58,
         "Wszystkie obrony zatrzymały swoje ataki bez zmiany RTT zleceń. Otwarte: saldo w nieszyfrowanym snapshocie "
         "RUDP, CPU zużywane na odrzucanie fałszywych ACK, fałszywe alarmy detektora przy przeciążeniu.",
         size=13, color=MUTED, space=0)
    notes(sl, "[ok. 75 s – opowiedz 3 wiersze, resztę tylko wskaż]\n"
              "Napastnik to host w tej samej sieci. Każdy atak zmierzyłem bez obrony i z obroną.\n"
              "Podsłuch: bez szyfrowania przechwytuje wszystkie hasła. TLS 1.3 to zamyka, kosztem ok. połowy więcej "
              "CPU serwera i jednego RTT przy logowaniu, ale bez zmiany opóźnienia zleceń.\n"
              "Fałszywe ceny: napastnik nadaje tick przed prawdziwym i klient go przyjmuje. HMAC z kluczem wspólnym "
              "dla grupy chroni tylko przed obcym – zalogowany klient zna klucz i może fałszować dalej. Dopiero "
              "podpis Ed25519 to zamyka, bo klient ma tylko klucz publiczny.\n"
              "Ataki na mój protokół: fałszywe potwierdzenia i potwierdzanie z wyprzedzeniem. Obrona: losowe nonce "
              "w każdym chunku, którego nie zna nikt, kto chunka nie odebrał, plus HMAC.\n"
              "Zalew: sam limit tempa nie pomaga, bo odrzucenie zlecenia kosztuje prawie tyle co obsługa. Pomaga "
              "detektor CUSUM, który banuje napastnika w około sekundę.")


def s_summary(sl):
    title(sl, "Podsumowanie i wnioski")
    rows = [
        ["Pytanie badawcze", "Wynik", "Weryfikacja"],
        ["1. Okno reagujące na opóźnienie", "RTT zleceń 28 ms zamiast 330 ms; ustępuje TCP na wspólnym łączu", "potwierdzone"],
        ["2. Odporność na losowe straty", "snapshot 0,9 s zamiast 4,8 s; AIMD stratowe gorsze od TCP", "potwierdzone"],
        ["3. Nadmiarowość szybsza od żądań", "powtórzenie tak (262 vs 284 ms), XOR wolniejszy przy 4 tickach/s", "częściowo"],
        ["4. Tanie zabezpieczenia", "wszystkie ataki zatrzymane; TLS kosztuje CPU, HMAC nie chroni przed insiderem", "potwierdzone"],
    ]
    sh = table(sl, rows, X0, Y0, X1 - X0, [250, 578, 150], size=14, row_h=46)
    t = sh.Table
    for r in range(2, 6):
        tr = t.Cell(r, 3).Shape.TextFrame.TextRange
        tr.Font.Bold = True
        tr.Font.Color.RGB = GREEN if "potw" in tr.Text else RED
    text(sl, X0, Y0 + 260, X1 - X0, 30, "Kierunki dalszych prac", size=18, color=GREEN, bold=True)
    text(sl, X0, Y0 + 296, (X1 - X0) / 2 - 10, 130,
         "porównanie własnego transportu z QUIC\nszyfrowanie snapshotów RUDP (DTLS)\npacing i skumulowane potwierdzenia",
         size=15, bullets=True, space=6)
    text(sl, X0 + (X1 - X0) / 2 + 10, Y0 + 296, (X1 - X0) / 2 - 10, 130,
         "detektor uczony na ruchu normalnym (Isolation Forest)\nadaptacyjny dobór rozmiaru bloku XOR\npętla transportowa w kodzie natywnym",
         size=15, bullets=True, space=6)
    notes(sl, "[ok. 45 s]\n"
              "Podsumowując: z czterech pytań trzy się potwierdziły, trzecie częściowo – przy wolnym strumieniu cen "
              "parzystość XOR musi czekać na blok i przegrywa z prostym żądaniem.\n"
              "Cel pracy został osiągnięty: zmierzyłem system, zaimplementowałem i porównałem mechanizmy wydajności "
              "i bezpieczeństwa, a także pokazałem ich koszty i słabe punkty.\n"
              "Dalej: porównanie z QUIC, szyfrowanie snapshotów i detektor uczony na ruchu normalnym.\n"
              "Dziękuję – przejdź na ostatni slajd.")


def s_end(sl):
    for sh in list(sl.Shapes):
        if not sh.HasTextFrame:
            continue
        t = sh.TextFrame.TextRange.Text.strip()
        if t.startswith("Analiza"):
            fill_text(sh, "Dziękuję za uwagę", size=36, color=INK, bold=True, space=0)
        elif t.startswith("Oliwier"):
            fill_text(sh, "Oliwier Sajdak · promotor: dr hab. inż. Jerzy Domżał", size=14, color=MUTED, space=0)
    notes(sl, "Dziękuję za uwagę, chętnie odpowiem na pytania.\n"
              "Łącznie ok. 8–9 minut. Gdy brakuje czasu: slajd 3 i 4 po jednym zdaniu, na slajdzie 9 tylko "
              "podsłuch i fałszywe ceny.")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--template", required=True)
    ap.add_argument("--out", default=str(HERE / "prezentacja_obrona.pptx"))
    ap.add_argument("--arch", default=str(RYS / "arch.png"))
    ap.add_argument("--album", default="421559")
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
