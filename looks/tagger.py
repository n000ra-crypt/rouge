"""Picture tags with the WD EVA02 Large v3 tagger (SmilingWolf), on the graphics card.

Tags cover clothing and colours, hair, body pose, camera angle, setting, objects (about 8,100
"general" tags) plus 4 content ratings. Anime character names are left out (photos).
Stored per picture as pairs (tag number uint16, sureness 0..255 uint8) for every tag at or above
KEEP; tag numbers index TAG_NAMES (the model's own order).
"""
import csv
import os

import numpy as np
import torch

import deep_store as D

HERE = os.path.dirname(os.path.abspath(__file__))
MODEL_DIR = os.path.join(HERE, "model", "wd-eva02-large-tagger-v3")
KEEP = 0.20                     # store tags at least this sure (search decides its own cut-off)
SIZE = 448


def tag_list():
    """[(name, category)] in the model's output order. category 0 = general, 9 = rating, 4 = character."""
    with open(os.path.join(MODEL_DIR, "selected_tags.csv"), encoding="utf-8") as f:
        return [(r["name"], int(r["category"])) for r in csv.DictReader(f)]


TAGS = tag_list()
TAG_NAMES = [n for n, _ in TAGS]
USEFUL = np.array([c != 4 for _, c in TAGS])          # not anime characters


class Tagger:
    def __init__(self, device=D.CARD, kind=D.KIND):
        import timm
        self.device, self.kind = device, getattr(torch, kind)
        self.model = timm.create_model("local-dir:" + MODEL_DIR, pretrained=True).eval()
        self.model = self.model.to(device, self.kind)
        cfg = self.model.pretrained_cfg
        self.mean = torch.tensor(cfg.get("mean", (0.5, 0.5, 0.5))).view(1, 3, 1, 1)
        self.std = torch.tensor(cfg.get("std", (0.5, 0.5, 0.5))).view(1, 3, 1, 1)

    @staticmethod
    def _square(im):
        """Pad to a white square (how the tagger was trained), then SIZE x SIZE."""
        from PIL import Image
        w, h = im.size
        s = max(w, h)
        canvas = Image.new("RGB", (s, s), (255, 255, 255))
        canvas.paste(im, ((s - w) // 2, (s - h) // 2))
        return canvas.resize((SIZE, SIZE), Image.BICUBIC)

    @torch.no_grad()
    def probs(self, images):
        """images: PIL RGB pictures -> (n, len(TAGS)) float32 sureness 0..1."""
        if not images:
            return np.zeros((0, len(TAGS)), np.float32)
        arr = np.stack([np.asarray(self._square(im), np.float32) / 255 for im in images])
        x = torch.from_numpy(arr).permute(0, 3, 1, 2)
        x = ((x - self.mean) / self.std)[:, [2, 1, 0]].contiguous()         # the WD taggers take BGR
        with D.TURN:
            p = torch.sigmoid(self.model(x.to(self.device, self.kind)).float())
            return p.cpu().numpy()


def pack(p):
    """One picture's sureness row -> bytes of (uint16 tag number, uint8 sureness) pairs."""
    idx = np.nonzero((p >= KEEP) & USEFUL)[0]
    out = np.zeros(len(idx), dtype=[("t", "<u2"), ("p", "u1")])
    out["t"], out["p"] = idx, np.round(p[idx] * 255)
    return out.tobytes()


def unpack(blob):
    a = np.frombuffer(blob, dtype=[("t", "<u2"), ("p", "u1")])
    return a["t"].astype(np.int32), a["p"].astype(np.float32) / 255
