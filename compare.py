"""Compare a unit catalog with a supplier's pack price list (semicolon CSV)."""

import argparse
import csv
import os
import re
from collections import Counter, defaultdict
from dataclasses import dataclass
from pathlib import Path
from tempfile import NamedTemporaryFile


COLUMNS = (
    "Артикул", "Название", "Статус", "Цена была, ₽/шт", "Цена стала, ₽/шт",
    "Было, шт", "Стало, шт", "Доступен для публикации", "Строки каталога",
    "Строки прайса", "Примечание",
)


@dataclass(frozen=True)
class Offer:
    name: str
    pack_kopecks: int
    pack_size: int
    packs: int

    @property
    def unit_kopecks(self):
        whole, remainder = divmod(self.pack_kopecks, self.pack_size)
        return whole + int(2 * remainder >= self.pack_size)

    @property
    def units(self):
        return self.packs * self.pack_size


@dataclass
class SourceRow:
    line: int
    offer: Offer | None
    name: str
    error: str = ""


def price_kopecks(value):
    if not value:
        raise ValueError("пустая цена")
    value = value.replace(",", ".")
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
        raise ValueError(f"некорректная цена «{value}»")
    rubles, _, cents = value.partition(".")
    return 100 * int(rubles) + int(cents.ljust(2, "0"))


def count(value, label):
    if not re.fullmatch(r"[0-9]+", value):
        raise ValueError(f"{label}: требуется целое неотрицательное число")
    return int(value)


def parse_offer(fields, supplier):
    expected = 5 if supplier else 3
    if len(fields) != expected:
        raise ValueError(f"ожидалось {expected} полей, получено {len(fields)}")
    if not fields[0]:
        raise ValueError("пустой артикул")
    if supplier:
        _, name, price, size, stock = fields
    else:
        _, price, stock = fields
        name, size = "", "1"
    pack_size = count(size, "размер упаковки")
    if pack_size == 0:
        raise ValueError("нулевой размер упаковки")
    return Offer(name, price_kopecks(price), pack_size, count(stock, "остаток"))


def read_rows(path, supplier):
    rows = defaultdict(list)
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.reader(stream, delimiter=";", strict=True)
        try:
            while True:
                line = reader.line_num + 1
                fields = next(reader, None)
                if fields is None:
                    break
                if not fields or (len(fields) == 1 and not fields[0].strip()):
                    continue
                fields = [field.strip() for field in fields]
                # Keep unidentified rows apart across both files.
                key = fields[0].upper() or (supplier, line)
                name = fields[1] if supplier and len(fields) >= 2 else ""
                try:
                    row = SourceRow(line, parse_offer(fields, supplier), name)
                except ValueError as exc:
                    row = SourceRow(line, None, name, str(exc))
                rows[key].append(row)
        except csv.Error as exc:
            raise ValueError(f"{path}, строка {line}: {exc}") from exc
    return rows


def rubles(kopecks):
    return f"{kopecks // 100}.{kopecks % 100:02d}"


def resolve(rows, source):
    variants = defaultdict(list)
    errors = []
    notes = []
    for row in rows:
        if row.error:
            errors.append(f"{source}, стр. {row.line}: {row.error}")
        else:
            variants[row.offer].append(str(row.line))
    for offer, lines in variants.items():
        where = ", ".join(lines)
        if len(lines) > 1:
            notes.append(f"{source}, стр. {where}: одинаковый дубль учтён один раз")
        if len(variants) > 1:
            errors.append(
                f"{source}, стр. {where}: конфликт "
                f"({offer.name or 'каталог'}, {rubles(offer.pack_kopecks)} ₽, "
                f"{offer.pack_size} шт. в уп., остаток {offer.packs} уп.)"
            )
    resolved = None if errors else next(iter(variants), None)
    return resolved, errors, notes


def compare(catalog, supplier):
    for key in dict.fromkeys([*catalog, *supplier]):
        old_rows, new_rows = catalog.get(key, []), supplier.get(key, [])
        old, old_errors, old_notes = resolve(old_rows, "каталог")
        new, new_errors, new_notes = resolve(new_rows, "прайс")
        issues = old_errors + new_errors
        notes = issues + old_notes + new_notes
        publish = "нет"
        if issues:
            status = "На проверку"
        elif new is None:
            status = "Нет в прайсе"
            notes.append("Поставщик не указал остаток")
            publish = "неизвестно"
        else:
            if old is None:
                status = "Новая"
            else:
                changed = []
                if old.unit_kopecks != new.unit_kopecks:
                    changed.append("цена")
                if old.units != new.units:
                    changed.append("остаток")
                status = "Изменено: " + ", ".join(changed) if changed else "Без изменений"
            if new.units:
                publish = "да"
            else:
                notes.append("Нулевой остаток")
        names = {row.name for row in new_rows}
        name = names.pop() if len(names) == 1 else ""
        yield (
            key if isinstance(key, str) else "", name, status,
            rubles(old.unit_kopecks) if old else "", rubles(new.unit_kopecks) if new else "",
            old.units if old else "", new.units if new else "", publish,
            ", ".join(str(row.line) for row in old_rows),
            ", ".join(str(row.line) for row in new_rows), " | ".join(notes),
        )


def write_report(path, rows):
    counts = Counter()
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", dir=path.parent, delete=False,
                                encoding="utf-8-sig", newline="") as stream:
            temporary = Path(stream.name)
            writer = csv.writer(stream, delimiter=";", lineterminator="\n")
            writer.writerow(COLUMNS)
            for row in rows:
                writer.writerow(row)
                counts[row[2]] += 1
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("catalog", type=Path, help="current catalog CSV")
    parser.add_argument("supplier", type=Path, help="supplier price list CSV")
    parser.add_argument("--output", type=Path, default=Path("report.csv"), help="output CSV")
    args = parser.parse_args()
    try:
        if args.output.resolve() in (args.catalog.resolve(), args.supplier.resolve()):
            raise ValueError("выберите для отчёта путь, отличный от входных файлов")
        catalog = read_rows(args.catalog, supplier=False)
        supplier = read_rows(args.supplier, supplier=True)
        counts = write_report(args.output, compare(catalog, supplier))
    except (OSError, ValueError) as exc:
        parser.exit(2, f"{parser.prog}: {exc}\n")
    print(f"Строк в отчёте: {sum(counts.values())}")
    for status, total in counts.items():
        print(f"  {status} — {total}")
    print(f"Файл: {args.output}")


if __name__ == "__main__":
    main()
