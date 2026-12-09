#!/usr/bin/env python3
"""
Buduje galerię Pracowni JUKA.

Czyta zdjęcia z folderów wzory/ i produkty/, robi z nich miniatury i duże wersje
(WebP) oraz plik manifest.json, który czyta strona. Wynik trafia do _site/.

Nazwa pliku = podpis zdjęcia (bez rozszerzenia). Numer na początku
("01 Leśna łąka.jpg") ustala kolejność i nie jest pokazywany.
Opcjonalny plik opisy.json w głównym katalogu pozwala nadpisać podpis,
dodać tagi albo ukryć zdjęcie bez usuwania pliku.
"""
import hashlib
import json
import re
import shutil
import subprocess
import sys
import unicodedata
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image, ImageOps

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "_site"

# folder -> sposób sortowania: "name" (alfabetycznie) albo "date" (najnowsze pierwsze)
COLLECTIONS = {"wzory": "name", "produkty": "date"}
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".webp"}

THUMB_W = 560     # szerokość miniatury w px
FULL_MAX = 1600   # dłuższy bok dużej wersji w px
THUMB_Q = 78
FULL_Q = 82

ALPHABET = "aąbcćdeęfghijklłmnńoópqrsśtuvwxyzźż"
TECH_NAME = re.compile(
    r"^(img|dsc|dscf|dscn|pxl|wp|photo|image|obraz|zdjecie|zdjęcie|screenshot|"
    r"signal|whatsapp|received|mvimg)[\s_\-.]*\d",
    re.I,
)


def warn(msg):
    print(f"::warning::{msg}")


def strip_image_exts(stem):
    """'Mglisty las.jpeg' (zostało po podwójnym rozszerzeniu) -> 'Mglisty las'."""
    while Path(stem).suffix.lower() in IMAGE_EXTS | {".tif", ".tiff"}:
        stem = Path(stem).stem
    return stem


def sort_key(text):
    """Kolejność polska (a < ą < b ...) i liczby naturalnie (2 < 10)."""
    key = []
    for tok in re.split(r"(\d+)", text.casefold()):
        if tok.isdigit():
            key.append((0, int(tok)))
        else:
            for ch in tok:
                idx = ALPHABET.find(ch)
                key.append((1, idx) if idx >= 0 else (0, 1000 + ord(ch)))
    return key


def display_name(stem):
    """Podpis ze stem: bez numeru porządkowego, bez podkreśleń; None dla nazw technicznych."""
    name = re.sub(r"^\d{1,3}\s*[-_. ]\s*(?=\S)", "", stem)
    name = re.sub(r"[_\s]+", " ", name).strip()
    if not name or TECH_NAME.match(name) or re.fullmatch(r"[\d\s\-.]+", name):
        return None
    return name[0].upper() + name[1:]


def slugify(text):
    text = text.replace("ł", "l").replace("Ł", "L")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    text = re.sub(r"[^a-zA-Z0-9]+", "-", text).strip("-").lower()
    return text[:60] or "img"


def git_time(path):
    """Czas ostatniej zmiany pliku w gicie (do sortowania produktów)."""
    try:
        out = subprocess.run(
            ["git", "log", "-1", "--format=%ct", "--", str(path)],
            cwd=ROOT, capture_output=True, text=True, check=True,
        ).stdout.strip()
        if out:
            return int(out)
    except Exception:
        pass
    return int(path.stat().st_mtime)


def prepare(im):
    im = ImageOps.exif_transpose(im)  # zdjęcia z telefonu mają obrót w EXIF
    if im.mode in ("RGB", "RGBA"):
        return im
    if im.mode in ("LA", "PA") or "transparency" in im.info:
        return im.convert("RGBA")
    return im.convert("RGB")


def save_webp(im, path, quality):
    path.parent.mkdir(parents=True, exist_ok=True)
    im.save(path, "WEBP", quality=quality, method=5)


def load_overrides():
    f = ROOT / "opisy.json"
    if not f.exists():
        return {}
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
        if not isinstance(data, dict):
            raise ValueError("główny element musi być obiektem { ... }")
        return data
    except Exception as e:
        print(f"::error file=opisy.json::Plik opisy.json jest niepoprawny: {e}")
        sys.exit(1)


def build_collection(folder, mode, overrides):
    src_dir = ROOT / folder
    if not src_dir.is_dir():
        return []
    items = []
    for p in sorted(src_dir.iterdir()):
        if not p.is_file() or p.suffix.lower() not in IMAGE_EXTS:
            continue
        ov = overrides.get(f"{folder}/{p.name}", {})
        if ov.get("hidden"):
            continue
        try:
            raw = p.read_bytes()
            digest = hashlib.sha1(raw).hexdigest()[:8]
            stem = strip_image_exts(p.stem)
            name = ov.get("name") or display_name(stem)
            slug = slugify(re.sub(r"^\d{1,3}\s*[-_. ]\s*(?=\S)", "", stem))
            file_id = f"{slug}-{digest}"

            with Image.open(p) as src:
                im = prepare(src)
                w, h = im.size
                # duża wersja
                full_rel = f"{folder}/f/{file_id}.webp"
                if p.suffix.lower() == ".webp" and max(w, h) <= FULL_MAX:
                    (OUT / full_rel).parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(p, OUT / full_rel)  # bez ponownej kompresji
                    fw, fh = w, h
                else:
                    big = im.copy()
                    big.thumbnail((FULL_MAX, FULL_MAX), Image.LANCZOS)
                    save_webp(big, OUT / full_rel, FULL_Q)
                    fw, fh = big.size
                # miniatura
                thumb_rel = f"{folder}/t/{file_id}.webp"
                small = im.copy()
                if small.width > THUMB_W:
                    small = small.resize(
                        (THUMB_W, round(small.height * THUMB_W / small.width)), Image.LANCZOS
                    )
                save_webp(small, OUT / thumb_rel, THUMB_Q)

            items.append({
                "_sort_name": sort_key(stem),
                "_time": git_time(p) if mode == "date" else 0,
                "id": file_id,
                "name": name,
                "thumb": thumb_rel,
                "full": full_rel,
                "w": fw,
                "h": fh,
                "tags": list(ov.get("tags", [])),
            })
        except Exception as e:
            warn(f"Pominięto {folder}/{p.name}: {e}")

    if mode == "date":
        items.sort(key=lambda i: (-i["_time"], i["_sort_name"]))
    else:
        items.sort(key=lambda i: i["_sort_name"])
    for i in items:
        i.pop("_sort_name")
        i.pop("_time")
    return items


def main():
    if OUT.exists():
        shutil.rmtree(OUT)
    OUT.mkdir(parents=True)
    overrides = load_overrides()

    collections = {}
    for folder, mode in COLLECTIONS.items():
        collections[folder] = build_collection(folder, mode, overrides)
        print(f"{folder}: {len(collections[folder])} zdjęć")

    now = datetime.now(timezone.utc)
    manifest = {"generated": now.isoformat(timespec="seconds"), "collections": collections}
    (OUT / "manifest.json").write_text(
        json.dumps(manifest, ensure_ascii=False, indent=1), encoding="utf-8"
    )
    (OUT / ".nojekyll").write_text("")
    (OUT / "index.html").write_text(
        "<!doctype html><html lang=\"pl\"><meta charset=\"utf-8\">"
        "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
        "<title>Galeria Pracowni JUKA</title>"
        "<body style=\"font:16px/1.5 system-ui,sans-serif;max-width:40rem;margin:3rem auto;padding:0 1rem\">"
        "<h1>Galeria Pracowni JUKA</h1>"
        f"<p>Wzory: {len(collections['wzory'])}. Produkty: {len(collections['produkty'])}.</p>"
        f"<p>Zbudowano: {now:%Y-%m-%d %H:%M} UTC. "
        "Dane dla strony: <a href=\"manifest.json\">manifest.json</a>.</p></body></html>",
        encoding="utf-8",
    )
    total = sum(f.stat().st_size for f in OUT.rglob("*") if f.is_file())
    print(f"Gotowe: {total / 1e6:.1f} MB w {OUT}")


if __name__ == "__main__":
    main()
