"""On a Mac, once while picture search is set up: which way of using Apple's graphics gives the right answers?

Some sums come out wrong there, without any error, depending on the Mac and its macOS. So both picture models look at two drawn
pictures, on the processor and then on the graphics, and the fastest way that agrees with the processor goes into card.txt
(deep_store.py reads it). When none does, the processor does the work: slower, but right.
"""
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import torch  # noqa: E402
from PIL import Image, ImageDraw  # noqa: E402
from transformers import AutoModel, AutoProcessor  # noqa: E402
import deep_store as D  # noqa: E402
import tagger as T  # noqa: E402

FOLDER = os.path.join(HERE, "model", "siglip2-large-patch16-384")
WAYS = (("mps", "float16"), ("mps", "float32"))        # the fastest first


def drawn():
    """Two pictures that have nothing in common."""
    a, b = Image.new("RGB", (400, 400), "white"), Image.new("RGB", (400, 400), "navy")
    ImageDraw.Draw(a).ellipse((60, 60, 340, 340), fill="red")
    for x in range(0, 400, 50):
        ImageDraw.Draw(b).rectangle((x, 0, x + 20, 400), fill="yellow")
    return [a, b]


def answers(images, card, kind, **how):
    """(fingerprints, tags) of these pictures."""
    model = AutoModel.from_pretrained(FOLDER, dtype=torch.float16, **how)
    model.text_model = None
    model = model.to(card, getattr(torch, kind)).eval()
    asked = AutoProcessor.from_pretrained(FOLDER, backend="torchvision")(images=images, return_tensors="pt")
    with torch.no_grad():
        v = model.get_image_features(**asked.to(card, getattr(torch, kind)))
    v = getattr(v, "pooler_output", v).float().cpu()
    del model
    return v / v.norm(dim=-1, keepdim=True), torch.from_numpy(T.Tagger(card, kind).probs(images))


def apart(want, got):
    """(how alike the fingerprints are, 1 = the same; how far apart the tags are, 0 = the same)."""
    return (want[0] * got[0]).sum(1).min().item(), (want[1] - got[1]).abs().max().item()


def right(alike, off):
    return alike > .99 and off < .1                    # not a number is never right


def main():
    images = drawn()
    want = answers(images, "cpu", "float32")
    for card, kind in WAYS:
        try:
            how = apart(want, answers(images, card, kind))
        except Exception as e:  # noqa: BLE001
            print(f"{card} {kind}: {type(e).__name__}: {e}", flush=True)
            continue
        print(f"{card} {kind}: fingerprints {how[0]:.4f} alike, tags {how[1]:.3f} apart", flush=True)
        if right(*how):
            break
    else:
        card, kind = "cpu", "float32"
    with open(D.CARD_FILE, "w", encoding="utf-8") as f:
        f.write(f"{card} {kind}\n")
    print(f"chosen: {card} {kind}", flush=True)


if __name__ == "__main__":
    main()
