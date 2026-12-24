"""Every accepted format, plus the damaged and hostile files people really upload."""

import io
import zipfile
from dataclasses import replace

import numpy as np
import pytest
from openpyxl import Workbook
from PIL import Image
from rapidfuzz import fuzz

import samples as S
from app.errors import PermanentError, UnsupportedFile
from app.extract.rules import extract
from app.extract.segment import split
from app.ingest import ocr, pdf, sheet
from app.ingest.layout import page_text
from app.ingest.sniff import sniff

T = S.make(3, style=0)


@pytest.mark.parametrize(
    "make, kind",
    [
        (lambda: S.pdf(T), "pdf"),
        (lambda: S.image_bytes([Image.new("RGB", (9, 9))], "PNG"), "image"),
        (lambda: S.image_bytes([Image.new("RGB", (9, 9))], "JPEG"), "image"),
        (lambda: S.image_bytes([Image.new("RGB", (9, 9))], "TIFF"), "image"),
        (lambda: S.register_xlsx([T]), "xlsx"),
        (lambda: S.register_xls([T]), "xls"),
    ],
)
def test_type_comes_from_content_not_from_the_name(on_disk, make, kind):
    assert sniff(on_disk(make()), "misleading.csv") == kind


@pytest.mark.parametrize(
    "data, name",
    [(b"", "a.pdf"), (b"MZ\x90\x00 program", "a.pdf"), (b"<html></html>", "a.html"), (b"\x00\x01\x02", "a.csv")],
)
def test_unsupported_files_are_refused(on_disk, data, name):
    with pytest.raises(UnsupportedFile):
        sniff(on_disk(data), name)


def test_zip_that_is_not_a_workbook_and_zip_bomb_are_refused(on_disk):
    plain, bomb = io.BytesIO(), io.BytesIO()
    with zipfile.ZipFile(plain, "w") as z:
        z.writestr("hello.txt", "hi")
    with zipfile.ZipFile(bomb, "w", zipfile.ZIP_DEFLATED) as z:
        z.writestr("xl/workbook.xml", b"0" * 30_000_000)
    for n, data in enumerate((plain, bomb)):
        with pytest.raises(UnsupportedFile):
            sniff(on_disk(data.getvalue(), str(n)), "a.xlsx")


def test_digital_pdf_text_has_positions(on_disk):
    with pdf.open_pdf(on_disk(S.pdf(T))) as doc:
        page = pdf.read_digital(doc[0], 1)
    assert page.method == "digital"
    assert T.invoice_number in page_text(page)
    title = next(w for w in page.words if w.text == "INVOICE")
    assert title.x0 > 0.7 and title.y1 < 0.1  # top right, as drawn


def test_rotated_pdf_page_is_read_upright(on_disk):
    import pypdfium2 as pdfium

    book = pdfium.PdfDocument(S.pdf(T))
    book[0].set_rotation(90)
    out = io.BytesIO()
    book.save(out)
    with pdf.open_pdf(on_disk(out.getvalue())) as doc:
        page = pdf.read_digital(doc[0], 1)
    title = next(w for w in page.words if w.text == "INVOICE")
    assert title.x0 > 0.85 and title.y1 > 0.7  # turned clockwise, the top right corner is at the bottom right


def test_scanned_pdf_page_has_no_text_layer(on_disk):
    with pdf.open_pdf(on_disk(S.scanned_pdf(S.pictures(S.pdf(T))))) as doc:
        assert pdf.read_digital(doc[0], 1) is None


@pytest.mark.parametrize("cut", [0.5, 0.05])
def test_truncated_pdf_never_crashes(on_disk, cut):
    data = S.pdf(T)
    path = on_disk(data[: int(len(data) * cut)])
    try:
        assert pdf.page_count(path) >= 0
    except PermanentError as e:
        assert "damaged" in str(e)


def test_password_protected_pdf_says_so(on_disk):
    from reportlab.lib.pdfencrypt import StandardEncryption
    from reportlab.pdfgen.canvas import Canvas

    out = io.BytesIO()
    c = Canvas(out, encrypt=StandardEncryption("secret"))
    c.drawString(50, 700, "hidden")
    c.save()
    with pytest.raises(PermanentError, match="password"):
        pdf.page_count(on_disk(out.getvalue()))


def words(page) -> str:
    return page_text(page).lower()


def test_ocr_reads_an_office_scan():
    page, _ = ocr.read_image(S.degrade(S.pictures(S.pdf(T))[0], 1, level=1), 1)
    assert page.confidence > 0.8
    assert T.invoice_number.lower() in words(page)


def test_ocr_reads_a_tilted_blurred_shaded_photo():
    page, _ = ocr.read_image(S.degrade(S.pictures(S.pdf(T), 150)[0], 2, level=2), 1)
    assert fuzz.partial_ratio(T.customer_name.lower(), words(page)) > 85
    assert f"{T.total:,.2f}" in words(page)


@pytest.mark.parametrize("turn", [90, 180])
def test_ocr_turns_a_sideways_scan_upright(turn):
    page, picture = ocr.read_image(S.pictures(S.pdf(T))[0].rotate(turn, expand=True), 1)
    assert T.invoice_number.lower() in words(page)
    assert picture.height > picture.width


def test_blank_page_gives_no_words_and_no_error():
    page, _ = ocr.read_image(Image.new("RGB", (1200, 1600), "white"), 1)
    assert page.words == []


def test_multi_page_tiff(on_disk):
    path = on_disk(
        S.image_bytes([Image.new("RGB", (40, 40)), Image.new("RGB", (50, 50)), Image.new("RGB", (60, 60))], "TIFF")
    )
    assert ocr.frame_count(path) == 3
    assert [f.width for f in ocr.frames(path, 1, 3)] == [50, 60]


def test_damaged_and_oversized_images(on_disk, config):
    noise = S.image_bytes([Image.fromarray(np.random.default_rng(1).integers(0, 255, (300, 300, 3), np.uint8))], "JPEG")
    with pytest.raises(PermanentError, match="damaged"):
        list(ocr.frames(on_disk(noise[: len(noise) // 3], "cut.jpg")))
    config(max_image_pixels=1000)
    with pytest.raises(PermanentError, match="too large"):
        list(ocr.frames(on_disk(noise, "big.jpg")))


def test_workbook_with_several_sheets(on_disk):
    book = Workbook()
    book.active.title = "One"
    book.active.append(["a", 1, 0.1 + 0.2, None, True])
    book.create_sheet("Two").append(["b"])
    hidden = book.create_sheet("Hidden")
    hidden.append(["secret"])
    hidden.sheet_state = "hidden"
    book.create_sheet("Empty")
    out = io.BytesIO()
    book.save(out)
    sheets = sheet.read_sheets(on_disk(out.getvalue()), "xlsx")
    assert [s.name for s in sheets] == ["One", "Two"]
    assert sheets[0].rows == [["a", "1", "0.3", "", "TRUE"]]


def test_formula_without_a_saved_result_is_reported(on_disk):
    book = Workbook()
    book.active.append([2, 3, "=A1*B1"])
    out = io.BytesIO()
    book.save(out)
    assert "1 formula" in sheet.read_sheets(on_disk(out.getvalue()), "xlsx")[0].warnings[0]


def test_old_xls_keeps_real_dates(on_disk):
    rows = sheet.read_sheets(on_disk(S.register_xls([T])), "xls")[0].rows
    assert rows[1][1] == T.invoice_date.isoformat()


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "cp1252"])
@pytest.mark.parametrize("sep", [",", ";", "\t"])
def test_csv_encodings_and_separators(on_disk, encoding, sep):
    text = "\n".join(sep.join(r) for r in [["Name", "City"], ["Müller Söhne", "Köln"], ["Café Olé", "Málaga"]])
    rows = sheet.read_sheets(on_disk(text.encode(encoding)), "csv")[0].rows
    assert rows[1] == ["Müller Söhne", "Köln"]


@pytest.mark.parametrize("kind", ["xlsx", "xls"])
def test_damaged_spreadsheets(on_disk, kind):
    data = S.register_xlsx([T]) if kind == "xlsx" else S.register_xls([T])
    with pytest.raises(PermanentError):
        sheet.read_sheets(on_disk(data[: len(data) // 2]), kind)


def test_row_limit(on_disk, config):
    config(max_sheet_rows=5)
    with pytest.raises(PermanentError, match="more than 5 rows"):
        sheet.read_sheets(on_disk(b"a,b\n" * 6), "csv")


@pytest.mark.parametrize(("dpi", "seed", "level"), [(200, 5, 1), (150, 6, 2)])
def test_tilted_tables_keep_their_rows_and_narrow_columns(dpi, seed, level):
    truth = S.make(240, style=0, lines=5)
    page, _ = ocr.read_image(S.degrade(S.pictures(S.pdf(truth), dpi)[0], seed, level=level), 1)
    items = extract(split([page])[0]).items
    assert len(items) == 5 and all(i.unit_price and i.amount for i in items)
    # OCR may still lose or misread a digit on a poor picture; the checks in validate.py are there to catch it.
    want = [(i["quantity"], i["amount"]) for i in truth.items]
    assert sum((i.quantity, i.amount) in want for i in items) >= (4 if level == 1 else 3)


def test_ocr_keeps_the_ampersand_in_a_name():
    truth = replace(S.make(3101, style=0), customer_name="Harrow & Finch Holdings")
    page, _ = ocr.read_image(S.pictures(S.pdf(truth))[0], 1)
    assert "Harrow & Finch Holdings" in page_text(page)


def test_xml_entities_in_a_workbook_are_refused(on_disk):
    """The "billion laughs" trick: a small file whose text grows without end when read."""
    out = io.BytesIO()
    with zipfile.ZipFile(io.BytesIO(S.register_xlsx([S.make(1)]))) as good, zipfile.ZipFile(out, "w") as bad:
        for name in good.namelist():
            data = good.read(name)
            if name == "xl/worksheets/sheet1.xml":
                data = b'<!DOCTYPE x [<!ENTITY a "aaaaaaaaaa"><!ENTITY b "&a;&a;&a;&a;">]>' + data.replace(
                    b"<sheetData>", b'<sheetData><row><c t="inlineStr"><is><t>&b;</t></is></c></row>'
                )
            bad.writestr(name, data)
    with pytest.raises(PermanentError):
        list(sheet.read_sheets(on_disk(out.getvalue(), "x.xlsx"), "xlsx"))
