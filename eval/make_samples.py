"""Writes the files behind "Try sample files". Faults are planted so there is something to find."""

import sys
from copy import deepcopy
from decimal import Decimal
from pathlib import Path

import samples as S


def main(folder: str) -> None:
    out = Path(folder)
    out.mkdir(parents=True, exist_ok=True)
    invoices = [S.make(n, lines=2 + n % 5) for n in range(201, 213)]

    bundle = deepcopy(invoices)
    bundle[4].total += Decimal("90.00")  # printed total does not match its own lines
    (out / "invoice-bundle.pdf").write_bytes(S.pdf(*bundle, bundle[1]))  # the second invoice was filed twice

    register = deepcopy(invoices)
    register[2].total += Decimal("100.00")  # keyed wrongly
    register[6].invoice_number = register[6].invoice_number[:-2] + register[6].invoice_number[:-3:-1]  # digits swapped
    del register[9]  # never entered
    (out / "purchase-register.xlsx").write_bytes(
        S.register_xlsx([*register, S.make(230)])
    )  # one with no paper behind it

    copies = deepcopy(invoices[:4])
    line = copies[0].items[2]  # half the quantity at twice the price: every total still agrees
    line["quantity"], line["unit_price"] = line["quantity"] // 2, line["unit_price"] * 2
    (out / "supplier-copies.pdf").write_bytes(S.pdf(*copies, S.make(231)))
    scan = [S.degrade(p, 5, level=1) for p in S.pictures(S.pdf(S.make(240, style=0, lines=5)))]
    (out / "scanned-invoice.pdf").write_bytes(S.scanned_pdf(scan))
    photo = S.degrade(S.pictures(S.pdf(S.make(241, style=2, lines=4)), 150)[0], 6, level=2)
    (out / "phone-photo.jpg").write_bytes(S.image_bytes([photo], "JPEG", quality=80))


if __name__ == "__main__":
    main(sys.argv[1])
