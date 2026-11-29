"""Render the demo GIF from a recorded E2E transcript.

Default source is the LIVE HSK testnet run (docs/TESTNET_TRANSCRIPT.txt) because that is the
version a judge can re-check on-chain; docs/DEMO_TRANSCRIPT.txt (anvil) renders the same way:

    .venv/bin/python scripts/gen_demo_gif.py                      # testnet
    .venv/bin/python scripts/gen_demo_gif.py docs/DEMO_TRANSCRIPT.txt anvil_demo.gif

Frames are curated excerpts so the story reads in ~40 seconds. Long hex is collapsed for
legibility -- the transcript files keep the exact values.
"""
import re, sys, textwrap
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont

ROOT = Path(__file__).resolve().parents[1]
src = sys.argv[1] if len(sys.argv) > 1 else "docs/TESTNET_TRANSCRIPT.txt"
out_name = sys.argv[2] if len(sys.argv) > 2 else "tickrail_demo.gif"
TXT = (ROOT / src).read_text()
lines = [l.rstrip() for l in TXT.splitlines() if l.strip()]


def short(s: str) -> str:
    """Collapse 40+ char hex blobs to 0x1234abcd…ef01 so frames stay readable."""
    def repl(m):
        v = m.group(0)
        return v if len(v) <= 20 else v[:12] + "…" + v[-6:]
    return re.sub(r"0x[0-9a-fA-F]{20,}|\b[0-9a-fA-F]{40,}\b", repl, s)


def find(pred, default="—"):
    for l in lines:
        if pred(l):
            return l
    return default


def picks(prefix):
    return [l for l in lines if l.startswith(prefix)]

network   = find(lambda l: l.startswith("NETWORK"))
relayer   = find(lambda l: l.startswith("RELAYER"))
registry  = find(lambda l: l.startswith("REGISTRY"))
token     = find(lambda l: l.startswith("TOKEN"))
expl_link = find(lambda l: l.strip().startswith("https://"))
pre402    = find(lambda l: l.startswith("PRE-PAY"))
open_     = find(lambda l: l.startswith("OPEN"))
flow      = find(lambda l: l.strip().startswith("hsp flow_id="))
appr_sign = find(lambda l: l.startswith("[approve:sign]"))
appr_sub  = find(lambda l: l.startswith("[approve:submit]"))
ticks     = picks("TICK ")
paid      = picks("PAID REQUEST")
audit     = find(lambda l: l.startswith("AUDIT"))
audit2    = find(lambda l: l.strip().startswith("token events"))
audit3    = find(lambda l: l.strip().startswith("payer_bal"))
attacks   = picks("ATTACK") + [l for l in lines if l.startswith("SELLER replay")]
recon     = find(lambda l: l.startswith("SELLER RECONCILE"))
summary   = find(lambda l: "E2E SUMMARY" in l)

LIVE = "testnet" in src.lower()
BANNER = ("Tickrail — metered A2A settlement · LIVE on HSK Chain Testnet (133)"
          if LIVE else "Tickrail — metered A2A settlement · local anvil run")

W, H = 960, 600
BG = (10, 12, 16)
FG = (214, 226, 238)
DIM = (120, 134, 148)
ACC = (96, 205, 160)
WARN = (240, 120, 110)

try:
    font = ImageFont.load_default(size=17)
    font_big = ImageFont.load_default(size=30)
    font_small = ImageFont.load_default(size=14)
except TypeError:  # older Pillow
    font = ImageFont.load_default()
    font_big = font
    font_small = font


def frame(title, body_lines, accent=ACC, hold=3.0):
    img = Image.new("RGB", (W, H), BG)
    d = ImageDraw.Draw(img)
    d.rectangle([0, 0, W, 4], fill=accent)
    d.text((36, 28), BANNER, font=font_small, fill=DIM)
    d.text((36, 58), title, font=font_big, fill=FG)
    y = 130
    for ln, col in body_lines:
        for seg in textwrap.wrap(short(ln), width=92) or [""]:
            d.text((36, y), seg, font=font, fill=col)
            y += 26
        y += 6
    d.text((36, H - 34), "HSK Chain Horizon Hackathon · Seoul · Track 2 (HSP Agentic Payments)",
           font=font_small, fill=DIM)
    return img, hold


frames = []
if LIVE:
    frames.append(frame("0 · This run is on a real chain", [
        (network, FG),
        (relayer, DIM),
        (registry, ACC),
        (token, ACC),
        (expl_link, DIM),
        ("both contracts verified & source-readable on the explorer", FG),
    ], accent=(120, 160, 240), hold=4.0))

frames.append(frame("1 · Negotiate over A2A, no money moves", [
    ("buyer asks seller /terms: $0.10 per tick, cumulative cap $0.35, payee = seller", FG),
    ("first request before payment ->", DIM),
    (pre402, WARN),
], accent=WARN))

frames.append(frame("2 · One reusable mandate, twin on-chain", [
    ("createMeter(payer, payee, token, cap) -> the chain holds the terms", FG),
    ("HSP create_order(reusable cart)       -> one flow_id for many ticks", FG),
    (open_, DIM),
    (flow, DIM),
]))

frames.append(frame("3 · Tick lifecycle — the official HSP sequence", [
    ("prepare_payment -> balance gate (guide §5) -> EIP-712 sign", FG),
    (appr_sign, ACC),
    ("finalize_payment -> submit_payment -> poll query_payment", FG),
    (appr_sub, ACC),
    ("poll stops ONLY at payment-finalized; payment-safe is not terminal", DIM),
]))

for i, t in enumerate(ticks[:3]):
    frames.append(frame(f"4 · Tick {i+1} verified and settled", [
        (t, ACC),
        (paid[i] if i < len(paid) else "", FG),
        ("seller serves ONLY after reading the settled tick back from chain", DIM),
    ], hold=2.4))

frames.append(frame("5 · Three-way audit reconciles", [
    (audit, ACC),
    (audit2, ACC),
    (audit3, ACC),
    ("chain events == registry ledger == token balances", FG),
]))

frames.append(frame("6 · Attack suite — rejected by the chain itself",
                    [(a, WARN) for a in attacks], accent=WARN))

frames.append(frame("7 · Seller reconcile & summary", [
    (recon, FG),
    (summary[:200], ACC),
    ("HSP broadcasts. The chain guarantees.", FG),
], hold=5.0))

imgs, durs = zip(*[(im, h) for im, h in frames])
out = ROOT / "docs" / out_name
imgs[0].save(out, save_all=True, append_images=imgs[1:],
             duration=[int(d * 1000) for d in durs], loop=0)
print("wrote", out, len(imgs), "frames", out.stat().st_size, "bytes")
