#!/usr/bin/env python3
"""Praca w Wordzie wg szablonu AGH: strona tytułowa z .doc uczelni + treść szkicu (eksport .docx z dokumentu).

    python praca/make_docx.py --body szkic.docx --title strona_tytulowa.doc [--out praca/praca_inzynierska.docx]
                              [--autor ...] [--opiekun ...]  (domyślnie dane ze strony tytułowej) [--pdf podglad.pdf]

Składa dokument w Wordzie (COM, pywin32), więc wymaga Windows z MS Word. Formatowanie jak w szablonie LaTeX AGH:
Times 12 pt, interlinia 1,1, marginesy 2/2 cm + 1 cm na oprawę (lustrzane), 2,5 cm góra/dół, rozdział od nowej
strony („Rozdział N” + tytuł, numer strony na dole), dalej numer strony w nagłówku z linią, podpisy „Rysunek X.Y:”
pod rysunkiem i „Tabela X.Y:” nad tabelą, tabele z liniami poziomymi, spis treści, rysunków i tabel.
Pomija nagłówek szkicu, uwagę o bibliografii i listę „Do zrobienia”.
"""
import argparse
import re
import shutil
import tempfile
from pathlib import Path

import win32com.client as win32

TITLE_PL = "Analiza wydajności i bezpieczeństwa systemu klient-serwer w warunkach emulowanej sieci komputerowej"
TITLE_EN = "Analysis of performance and security of a client-server system in an emulated computer network"
FIELD = "Elektronika i Telekomunikacja"
FACULTY = "Wydział Informatyki, Elektroniki i Telekomunikacji"
THESIS_KIND = "Projekt inżynierski"
AUTHOR = "Oliwier Sajdak"
SUPERVISOR = "dr hab. inż. Jerzy Domżał"

# tabele bez podpisu w szkicu: pierwszy nagłówek -> podpis
TABLE_CAPTIONS = {"Typ wiadomości": "Wiadomości protokołu aplikacyjnego",
                  "Wariant|Transport snapshotu": "Porównywane warianty przesyłania snapshotów",
                  "Seria|Przedmiot pomiaru": "Serie pomiarów bezpieczeństwa S0-S5",
                  "Seria": "Serie eksperymentów E0-E7"}
# równania ze szkicu (LaTeX w bloku kodu) -> format liniowy Worda
EQUATIONS = {"B \\approx": "B≈MSS/RTT·√(3/(2p_s ))",
             "P_{odzysk}": "P_\"odzysk\"=(1-p_s )^K+K p_s (1-p_s )^K=(1-p_s )^K (1+K p_s )",
             "\mathrm{RTTVAR}": "\"RTTVAR\"←3/4 \"RTTVAR\"+1/4 |\"SRTT\"-\"RTT\"|",
             "\mathrm{SRTT}": "\"SRTT\"←7/8 \"SRTT\"+1/8 \"RTT\"",
             "\mathrm{RTO}": "\"RTO\"=\"SRTT\"+4·\"RTTVAR\"",
             "\mathrm{BDP}": "\"BDP\"=C·\"RTT\",    X=\"min\"(W/\"RTT\",C)",
             "d_q": "d_q=(Q·L)/C",
             "S \leftarrow": "S←\"max\"(0,S+z-K)"}
UNNUMBERED = {"Streszczenie", "Abstract", "Spis treści"}     # rozdziały bez numeru i poza spisem treści
TOC_ONLY = {"Bibliografia", "Spis rysunków", "Spis tabel"}   # bez numeru, ale w spisie treści

CM = 28.3465
WD = dict(sect_next=2, page_break=7, hdr_primary=1, hdr_first=2, hdr_even=3, field_page=33, left=0, center=1,
          right=2, justify=3, line_multiple=5, bottom=-3, top=-1, heading1=-2, heading2=-3, toc1=-20, toc2=-21,
          in_table=12, docx=16, pdf=17, pl=1045, en=1033)


def set_font(target, size=12, bold=None, italic=None, name="Times New Roman"):
    target.Font.Name = name
    target.Font.Size = size
    if bold is not None:
        target.Font.Bold = bold
    if italic is not None:
        target.Font.Italic = italic
    target.Font.Color = 0


def para_style(doc, name, base=None, size=12, bold=False, align=WD["justify"], indent=0.0, before=0, after=0,
               keep_next=False, line=1.1):
    try:
        st = doc.Styles(name)
    except Exception:
        st = doc.Styles.Add(name, 1)
    if base:
        st.BaseStyle = base
    set_font(st, size, bold, False)
    pf = st.ParagraphFormat
    pf.Alignment = align
    pf.FirstLineIndent = indent * CM
    pf.LeftIndent = 0
    pf.SpaceBefore, pf.SpaceAfter = before, after
    pf.LineSpacingRule = WD["line_multiple"]
    pf.LineSpacing = 12 * line
    pf.KeepWithNext = keep_next
    pf.WidowControl = True
    st.LanguageID = WD["pl"]
    return st


def setup_styles(doc):
    para_style(doc, "Tekst pracy", indent=0.63)
    para_style(doc, "Rozdział bez numeru", size=24, bold=True, align=WD["left"], after=36, keep_next=True, line=1.0)
    para_style(doc, "Podpis rysunku", size=11, align=WD["center"], before=4, after=14, line=1.0)
    para_style(doc, "Podpis tabeli", size=11, align=WD["center"], before=10, after=4, keep_next=True, line=1.0)
    para_style(doc, "Rysunek", align=WD["center"], before=10, after=0, keep_next=True, line=1.0)
    for idx, size, before, after in ((WD["heading1"], 24, 0, 36), (WD["heading2"], 17, 18, 8)):
        st = doc.Styles(idx)
        set_font(st, size, True, False)
        pf = st.ParagraphFormat
        pf.Alignment, pf.FirstLineIndent, pf.LeftIndent = WD["left"], 0, 0
        pf.SpaceBefore, pf.SpaceAfter, pf.KeepWithNext, pf.PageBreakBefore = before, after, True, False
        pf.LineSpacingRule, pf.LineSpacing = WD["line_multiple"], 12
    lp = doc.Styles(-180)   # Akapit z listą
    set_font(lp, 12)
    lp.ParagraphFormat.SpaceAfter = 2
    lp.ParagraphFormat.Alignment = WD["justify"]
    lp.ParagraphFormat.LineSpacingRule, lp.ParagraphFormat.LineSpacing = WD["line_multiple"], 13.2
    for idx, bold in ((WD["toc1"], True), (WD["toc2"], False)):
        st = doc.Styles(idx)
        set_font(st, 12, bold)
        st.ParagraphFormat.SpaceBefore = 8 if bold else 0
        st.ParagraphFormat.SpaceAfter = 0
    for idx in (-32, -33):   # nagłówek, stopka
        set_font(doc.Styles(idx), 12)


def text(p):
    return p.Range.Text.rstrip("\r\x07").strip()


def replace_all(doc, old, new):
    f = doc.Content.Find
    f.ClearFormatting()
    f.Replacement.ClearFormatting()
    f.Execute(old, True, False, False, False, False, True, 0, False, new, 2)


def set_para_text(doc, p, new):
    r = p.Range
    r.MoveEnd(1, -1)
    r.Text = new
    return r


def chapter_heading(doc, p, label, title):
    """„Rozdział N” (mniejszy) + złamanie wiersza + tytuł, całość w stylu Nagłówek 1."""
    r = set_para_text(doc, p, f"{label}\v{title}")
    p.Style = doc.Styles(WD["heading1"])
    first = doc.Range(r.Start, r.Start + len(label))
    first.Font.Size = 20


def fit_title(doc):
    """Szablon strony tytułowej trzyma odstępy pustymi akapitami: dłuższe tytuły spychają „Kraków” na stronę 2.
    Usuwa po jednym pustym akapicie na przemian nad i pod danymi autora, aż wszystko zmieści się na stronie 1."""
    for k in range(20):
        ps = list(doc.Paragraphs)
        krakow = next(p for p in ps if text(p).startswith("Kraków"))
        if krakow.Range.Information(3) == 1:
            return
        autor = next(i for i, p in enumerate(ps) if text(p).startswith(("Autorzy", "Autor:")))
        k_idx = ps.index(krakow) if krakow in ps else next(i for i, p in enumerate(ps) if text(p).startswith("Kraków"))
        block = range(autor - 1, 0, -1) if k % 2 == 0 else range(k_idx - 1, autor, -1)
        idx = next((i for i in block if not text(ps[i]) and not text(ps[i - 1])), None)
        if idx is None:
            return
        ps[idx].Range.Delete()


def subscripts(doc, start):
    """p_s w tekście -> p z indeksem dolnym s, )^K i )^2 -> indeks górny."""
    r = doc.Range(start, doc.Content.End)
    while r.Find.Execute("p_s", True, True):        # MatchCase, MatchWholeWord
        a = r.Start + 1
        doc.Range(a, a + 2).Text = "s"              # podmiana, bo Delete() dokłada spację
        doc.Range(a, a + 1).Font.Subscript = True
        r = doc.Range(a + 1, doc.Content.End)
    for power in ("K", "2"):                        # (1 - p_s)^K, (1 - p)^2 -> indeks górny
        r = doc.Range(start, doc.Content.End)
        while r.Find.Execute(f")^^{power}", True):  # „^^” to w Wordzie znak „^”
            a = r.Start + 1
            doc.Range(a, a + 2).Text = power
            doc.Range(a, a + 1).Font.Superscript = True
            r = doc.Range(a + 1, doc.Content.End)


def build(body, title_doc, out, autor, opiekun, pdf):
    word = win32.DispatchEx("Word.Application")
    word.Visible = False
    word.DisplayAlerts = 0
    try:
        tmp = Path(tempfile.mkdtemp())
        src = tmp / "tytul.doc"
        shutil.copy2(title_doc, src)
        doc = word.Documents.Open(str(src))
        doc.SaveAs2(str(out), WD["docx"], CompatibilityMode=15)
        doc.SetCompatibilityMode(15)    # inaczej zostaje tryb Worda 2003 i zapis zamienia równania na obrazki

        replace_all(doc, "<Tytuł pracy w języku tekstu pracy>", TITLE_PL)
        replace_all(doc, "<Tytuł pracy w języku polskim albo angielskim>", TITLE_EN)
        replace_all(doc, "<nazwa kierunku>", FIELD)
        replace_all(doc, "<rok kalendarzowy>", "2026")
        replace_all(doc, "Wydział Informatyki", FACULTY)
        replace_all(doc, "Projekt dyplomowy", THESIS_KIND)
        if autor:
            replace_all(doc, "<imiona i nazwisko dyplomantów>", autor)
            if "," not in autor:
                replace_all(doc, "Autorzy:", "Autor:")
        if opiekun:
            replace_all(doc, "<stopień lub tytuł naukowy imiona i nazwisko>", opiekun)

        fit_title(doc)
        setup_styles(doc)
        end = doc.Content
        end.Collapse(0)
        end.InsertBreak(WD["page_break"])           # pusta strona za tytułową (jak w szablonie)
        end = doc.Content
        end.Collapse(0)
        end.InsertBreak(WD["sect_next"])
        start = doc.Content.End - 1
        end = doc.Content
        end.Collapse(0)
        end.InsertFile(str(Path(body).resolve()))
        body_range = doc.Range(start, doc.Content.End)
        body_range.LanguageID = WD["pl"]

        paras = list(body_range.Paragraphs)
        # 1) wycięcie elementów roboczych szkicu
        first_real = next(i for i, p in enumerate(paras) if p.OutlineLevel == 2)
        for p in paras[:first_real]:
            p.Range.Delete()
        paras = paras[first_real:]
        for i, p in enumerate(paras):
            t = text(p)
            if t.startswith("Lista spisana z pamięci"):
                p.Range.Delete()
            elif p.OutlineLevel == 3 and t.endswith("Do zrobienia"):
                doc.Range(p.Range.Start, doc.Content.End).Delete()
                break
        # miejsce na spis treści (przed rozdziałem 1) i spisy rysunków/tabel (na końcu)
        ch1 = next(p for p in doc.Range(start, doc.Content.End).Paragraphs
                   if p.OutlineLevel == 2 and re.match(r"^1\.\s", text(p)))
        doc.Range(ch1.Range.Start, ch1.Range.Start).InsertBefore("Spis treści\r\r")
        tail = doc.Content
        tail.InsertParagraphAfter()
        tail = doc.Content
        tail.Collapse(0)
        tail.InsertAfter("Spis rysunków\r\rSpis tabel\r")
        paras = list(doc.Range(start, doc.Content.End).Paragraphs)
        tail_names = ("Spis rysunków", "Spis tabel")
        tail_start = next(i for i, p in enumerate(paras) if text(p) == tail_names[0])
        for p in paras[tail_start - (0 if text(paras[tail_start - 1]) else 1):]:
            p.Range.ListFormat.RemoveNumbers()
            p.Style = doc.Styles("Tekst pracy")
            p.Format.OutlineLevel = 10
        for p in paras[tail_start:]:
            p.Format.OutlineLevel = 2      # nagłówek „Spis …” i pusty akapit pod nim (miejsce na pole)
        toc_slots = []

        # 2) nagłówki, akapity, rysunki, równania
        chapters, in_abstract, prev_img = [], False, False
        for p in paras:
            t = text(p)
            lvl = p.OutlineLevel
            if p.Range.Information(WD["in_table"]):
                continue
            if lvl == 2 and not t:          # pusty akapit po „Spis …”: tu wejdzie pole spisu
                p.Style = doc.Styles("Tekst pracy")
                p.Format.OutlineLevel = 10
                toc_slots.append(p)
                continue
            if lvl == 2:
                in_abstract = t == "Abstract"
                m = re.match(r"^(\d+)\.\s+(.*)$", t)
                a = re.match(r"^Załącznik ([A-Z])\.\s+(.*)$", t)
                if m:
                    chapter_heading(doc, p, f"Rozdział {m.group(1)}", m.group(2))
                elif a:
                    chapter_heading(doc, p, f"Załącznik {a.group(1)}", a.group(2))
                elif t in UNNUMBERED:
                    p.Style = doc.Styles("Rozdział bez numeru")
                else:
                    p.Style = doc.Styles(WD["heading1"])
                chapters.append(p)
                prev_img = False
                continue
            if lvl == 3:
                p.Style = doc.Styles(WD["heading2"])
                prev_img = False
                continue
            if in_abstract:
                p.Range.LanguageID = WD["en"]
            if p.Range.InlineShapes.Count:
                p.Style = doc.Styles("Rysunek")
                for s in p.Range.InlineShapes:
                    s.LockAspectRatio = True
                    if s.Width > 15.5 * CM:
                        s.Width = 15.5 * CM
                prev_img = True
                continue
            cap = re.match(r"^Rys\. (\d+\.\d+)\.\s+(.*)$", t)
            if cap and prev_img:
                set_para_text(doc, p, f"Rysunek {cap.group(1)}: {cap.group(2)}")
                p.Style = doc.Styles("Podpis rysunku")
                p.Range.Font.Italic = False
                prev_img = False
                continue
            prev_img = False
            eq = next((v for k, v in EQUATIONS.items() if t.startswith(k)), None)
            if eq:
                p.Style = doc.Styles("Rysunek")
                p.Format.KeepWithNext = False
                p.Format.SpaceAfter = 10
                r = set_para_text(doc, p, eq)
                r.Font.Name = "Cambria Math"
                doc.OMaths.Add(r)
                p.Range.OMaths(1).BuildUp()
                continue
            if p.Style.NameLocal in ("Akapit z listą", "List Paragraph") or p.Range.ListFormat.ListType:
                continue
            p.Style = doc.Styles("Tekst pracy")

        # 3) tabele: podpis nad tabelą, linie poziome
        chap_no = {}
        for t in doc.Tables:
            r = t.Range
            after = doc.Range(r.End, r.End).Paragraphs(1)
            cap_text = None
            m = re.match(r"^Tabela (\d+\.\d+)\.\s+(.*?)\.?$", text(after))
            if m:
                cap_text = f"Tabela {m.group(1)}: {m.group(2)}"
                after.Range.Delete()
            else:
                head = [text(c) for c in t.Rows(1).Cells]
                key = next((k for k in TABLE_CAPTIONS if k.split("|") == head[:len(k.split("|"))]), None)
                ch = next((c for c in reversed(chapters) if c.Range.Start < r.Start), None)
                num = re.search(r"Rozdział (\d+)", ch.Range.Text).group(1) if ch else "?"
                chap_no[num] = chap_no.get(num, 0) + 1
                cap_text = f"Tabela {num}.{chap_no[num]}: {TABLE_CAPTIONS.get(key, 'TODO: podpis')}"
            before = doc.Range(r.Start - 1, r.Start - 1).Paragraphs(1)
            doc.Range(before.Range.End - 1, before.Range.End - 1).InsertAfter("\r" + cap_text)
            capp = doc.Range(t.Range.Start - 1, t.Range.Start - 1).Paragraphs(1)
            capp.Style = doc.Styles("Podpis tabeli")
            t.Range.Style = doc.Styles("Tekst pracy")
            pf = t.Range.ParagraphFormat
            pf.FirstLineIndent, pf.Alignment, pf.SpaceAfter = 0, WD["left"], 0
            pf.LineSpacingRule, pf.LineSpacing = WD["line_multiple"], 12
            t.Range.Font.Size = 10
            t.Borders.Enable = False
            t.PreferredWidthType, t.PreferredWidth = 2, 100
            t.Rows.Alignment = WD["center"]
            t.TopPadding = t.BottomPadding = 2
            t.Rows(1).Range.Font.Bold = True
            t.Rows(1).HeadingFormat = True
            t.Rows(1).Borders(WD["top"]).LineStyle, t.Rows(1).Borders(WD["top"]).LineWidth = 1, 8
            t.Rows(1).Borders(WD["bottom"]).LineStyle, t.Rows(1).Borders(WD["bottom"]).LineWidth = 1, 4
            last = t.Rows(t.Rows.Count)
            last.Borders(WD["bottom"]).LineStyle, last.Borders(WD["bottom"]).LineWidth = 1, 8
            t.Rows.AllowBreakAcrossPages = False      # krótkie tabele: w całości na jednej stronie
            t.Range.ParagraphFormat.KeepWithNext = True
            last.Range.ParagraphFormat.KeepWithNext = False
            # odstęp pod tabelą
            nxt = doc.Range(t.Range.End, t.Range.End).Paragraphs(1)
            nxt.SpaceBefore = 10

        subscripts(doc, start)

        # 4) bibliografia w stylu [n]
        bib = next((c for c in chapters if text(c) == "Bibliografia"), None)
        if bib:
            items = []
            p = bib.Next()
            while p is not None and p.Range.ListFormat.ListType:
                items.append(p)
                p = p.Next()
            for n, it in enumerate(items, 1):
                it.Range.ListFormat.RemoveNumbers()
                it.Range.InsertBefore(f"[{n}]\t")
                it.Style = doc.Styles("Tekst pracy")
                it.Format.FirstLineIndent = -1.0 * CM
                it.Format.LeftIndent = 1.0 * CM
                it.Format.TabStops.ClearAll()
                it.Format.TabStops.Add(1.0 * CM)
                it.Format.Alignment = WD["left"]
                it.Format.SpaceAfter = 3

        # 5) pola spisów: treści, rysunków, tabel
        doc.TablesOfContents.Add(Range=toc_slots[0].Range, UseHeadingStyles=True, UpperHeadingLevel=1,
                                 LowerHeadingLevel=2, UseHyperlinks=True, UseOutlineLevels=False)
        for slot, style in zip(toc_slots[1:], ("Podpis rysunku", "Podpis tabeli")):
            r = slot.Range
            r.MoveEnd(1, -1)
            doc.Fields.Add(r, -1, rf'TOC \h \z \t "{style};2"', False)

        # 6) każdy rozdział w osobnej sekcji (inna pierwsza strona: numer na dole)
        heads = [p for p in doc.Range(start, doc.Content.End).Paragraphs
                 if text(p) and p.Style.NameLocal in (doc.Styles(WD["heading1"]).NameLocal, "Rozdział bez numeru")]
        for c in heads:
            if c.Range.Start <= start + 2:
                continue
            r = doc.Range(c.Range.Start, c.Range.Start)
            r.InsertBreak(WD["sect_next"])
            brk = c.Previous()
            brk.Style = doc.Styles("Tekst pracy")
            brk.Format.SpaceAfter = 0

        ps = doc.PageSetup
        ps.OddAndEvenPagesHeaderFooter = True
        for s in list(doc.Sections)[1:]:
            p = s.PageSetup
            p.PaperSize = 7   # A4
            p.MirrorMargins = True
            p.TopMargin = p.BottomMargin = 2.5 * CM
            p.LeftMargin = p.RightMargin = 2.0 * CM
            p.Gutter = 1.0 * CM
            p.HeaderDistance = p.FooterDistance = 1.25 * CM
            p.DifferentFirstPageHeaderFooter = True
        s1 = doc.Sections(1)
        for k in (1, 2, 3):
            s1.Headers(k).Range.Text = ""
            s1.Footers(k).Range.Text = ""
        s2 = doc.Sections(2)
        for k in (1, 2, 3):
            s2.Headers(k).LinkToPrevious = False
            s2.Footers(k).LinkToPrevious = False
            s2.Headers(k).Range.Text = ""
            s2.Footers(k).Range.Text = ""
        for k, align in ((WD["hdr_primary"], WD["right"]), (WD["hdr_even"], WD["left"])):
            hr = s2.Headers(k).Range
            hr.Fields.Add(hr, WD["field_page"])
            hr = s2.Headers(k).Range
            hr.ParagraphFormat.Alignment = align
            hr.Font.Bold = True
            b = hr.ParagraphFormat.Borders(WD["bottom"])
            b.LineStyle, b.LineWidth = 1, 4
        fr = s2.Footers(WD["hdr_first"]).Range
        fr.Fields.Add(fr, WD["field_page"])
        s2.Footers(WD["hdr_first"]).Range.ParagraphFormat.Alignment = WD["center"]
        for s in list(doc.Sections)[2:]:
            for k in (1, 2, 3):
                s.Headers(k).LinkToPrevious = True
                s.Footers(k).LinkToPrevious = True

        # 7) odwołania kodu, aktualizacja spisów
        f = doc.Content.Find
        f.ClearFormatting()
        f.Font.Name = "Consolas"
        f.Replacement.ClearFormatting()
        f.Replacement.Font.Size = 10.5
        f.Execute("", False, False, False, False, False, True, 0, True, "", 2)
        doc.AutoHyphenation = True
        doc.Repaginate()
        for fld in doc.Fields:
            if fld.Type == 13:   # wdFieldTOC
                fld.Update()
        toc1 = doc.TablesOfContents(1).Range
        for old, new in (("Rozdział ", ""), ("Załącznik ", "")):
            fnd = toc1.Find
            fnd.Execute(old, True, False, False, False, False, True, 0, False, new, 2)
            toc1 = doc.TablesOfContents(1).Range
        doc.Save()
        if pdf:
            doc.ExportAsFixedFormat(str(Path(pdf).resolve()), WD["pdf"])
        doc.Close(False)
        print("zapisano", out)
    finally:
        word.Quit(0)


def main():
    here = Path(__file__).resolve().parent
    ap = argparse.ArgumentParser()
    ap.add_argument("--body", required=True, help="eksport szkicu do .docx (menu dokumentu -> Export -> Word)")
    ap.add_argument("--title", required=True, help="strona_tytulowa_pracy_inżynierskiej.doc")
    ap.add_argument("--out", default=str(here / "praca_inzynierska.docx"))
    ap.add_argument("--autor", default=AUTHOR)
    ap.add_argument("--opiekun", default=SUPERVISOR)
    ap.add_argument("--pdf")
    a = ap.parse_args()
    build(a.body, a.title, Path(a.out).resolve(), a.autor, a.opiekun, a.pdf)


if __name__ == "__main__":
    main()
