"""One-off structural analysis of a sample PDF: text-layer health, fonts, links, tables."""
import sys, collections, unicodedata
import pymupdf

path = sys.argv[1]
doc = pymupdf.open(path)
print(f"pages={doc.page_count} metadata={doc.metadata}")
print(f"is_encrypted={doc.is_encrypted} needs_pass={doc.needs_pass}")
print(f"toc entries={len(doc.get_toc())}")

fonts = collections.Counter()
sizes = collections.Counter()
flags_seen = collections.Counter()
bad_chars = collections.Counter()
total_chars = 0
links = []
for pno in range(doc.page_count):
    page = doc[pno]
    for l in page.get_links():
        if l.get("uri"):
            links.append((pno, l["uri"], l["from"]))
    d = page.get_text("dict")
    for block in d["blocks"]:
        if block["type"] != 0:
            continue
        for line in block["lines"]:
            for span in line["spans"]:
                fonts[(span["font"], round(span["size"], 1), span["flags"])] += len(span["text"])
                sizes[round(span["size"], 1)] += len(span["text"])
                flags_seen[span["flags"]] += 1
                for ch in span["text"]:
                    total_chars += 1
                    cat = unicodedata.category(ch)
                    if ch == "\ufffd" or (cat.startswith("C") and ch not in "\t\n\r"):
                        bad_chars[repr(ch)] += 1

print(f"\n--- text layer: {total_chars} chars, suspicious={sum(bad_chars.values())} ---")
print("bad chars:", bad_chars.most_common(10))
print(f"\n--- fonts ({len(fonts)}) ---")
for (f, s, fl), n in fonts.most_common(20):
    print(f"  {f:35s} size={s:5.1f} flags={fl:3d} chars={n}")
print(f"\n--- size histogram ---")
for s, n in sorted(sizes.items()):
    print(f"  {s:6.1f} -> {n} chars")
print(f"\n--- links ({len(links)}) ---")
for pno, uri, rect in links[:20]:
    print(f"  p{pno}: {uri}")

print(f"\n--- page geometry ---")
for pno in range(min(3, doc.page_count)):
    p = doc[pno]
    print(f"  p{pno} rect={p.rect} rotation={p.rotation}")

print(f"\n--- images ---")
for pno in range(doc.page_count):
    imgs = doc[pno].get_images(full=True)
    if imgs:
        print(f"  p{pno}: {len(imgs)} image(s) {[(i[2], i[3]) for i in imgs]}")

print(f"\n--- page 0 text preview ---")
print(doc[0].get_text()[:1500])
