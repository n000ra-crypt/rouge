r"""Rouge Looks - faces: find the faces in a picture and read their expression.

Used by looks_index.py (all sets, in the background) and looks_server.py (one set, live).
For every face big enough to read it stores:
  * emotions   8 chances (AffectNet: anger, contempt, disgust, fear, happiness, neutral,
               sadness, surprise) + valence (how positive) + arousal (how intense)
               model: HSEmotion enet_b0_8_va_mtl (github.com/HSE-asavchenko/face-emotion-recognition)
  * movements  MediaPipe's 52 face blendshapes (smile, blink, jaw open, pucker, brow raise, eye
               direction...) + head angle (yaw = turn, pitch = up/down, roll = tilt)
  * a close-up crop, so the indexer can also fingerprint the face itself with SigLIP
               (for words no measurement covers: "tongue out", "blushing", "tears"...)
Faces are found with face_yolov8m (the ComfyUI Impact Pack face detector).

TRAITS turns those numbers into searchable words (0..1 each); WORDS maps what people type to
traits. Model files live in model\faces\. Prints nothing.
"""
import math
import os

import numpy as np
from PIL import Image

import deep_store as D

HERE = os.path.dirname(os.path.abspath(__file__))
FACE_DIR = os.path.join(HERE, "model", "faces")
EMOTIONS = ["anger", "contempt", "disgust", "fear", "happiness", "neutral", "sadness", "surprise"]
BLENDSHAPES = [   # MediaPipe face_landmarker order (52)
    "_neutral", "browDownLeft", "browDownRight", "browInnerUp", "browOuterUpLeft", "browOuterUpRight",
    "cheekPuff", "cheekSquintLeft", "cheekSquintRight", "eyeBlinkLeft", "eyeBlinkRight",
    "eyeLookDownLeft", "eyeLookDownRight", "eyeLookInLeft", "eyeLookInRight", "eyeLookOutLeft",
    "eyeLookOutRight", "eyeLookUpLeft", "eyeLookUpRight", "eyeSquintLeft", "eyeSquintRight",
    "eyeWideLeft", "eyeWideRight", "jawForward", "jawLeft", "jawOpen", "jawRight", "mouthClose",
    "mouthDimpleLeft", "mouthDimpleRight", "mouthFrownLeft", "mouthFrownRight", "mouthFunnel",
    "mouthLeft", "mouthLowerDownLeft", "mouthLowerDownRight", "mouthPressLeft", "mouthPressRight",
    "mouthPucker", "mouthRight", "mouthRollLower", "mouthRollUpper", "mouthShrugLower",
    "mouthShrugUpper", "mouthSmileLeft", "mouthSmileRight", "mouthStretchLeft", "mouthStretchRight",
    "mouthUpperUpLeft", "mouthUpperUpRight", "noseSneerLeft", "noseSneerRight"]
BS = {n: i for i, n in enumerate(BLENDSHAPES)}
MIN_FACE = 28             # smallest face (pixels, short side) worth reading
MEAN, STD = np.array([0.485, 0.456, 0.406], np.float32), np.array([0.229, 0.224, 0.225], np.float32)


def _choose_on_processor():
    """Apple's graphics get the face finder's last step wrong, choosing the good boxes out of thousands: the processor does that one."""
    from ultralytics.utils import nms
    choose = nms.non_max_suppression
    if choose.__name__ != "on_processor":
        def on_processor(found, *a, **k):
            return choose((found[0] if isinstance(found, (list, tuple)) else found).cpu(), *a, **k)
        nms.non_max_suppression = on_processor


class FaceReader:
    """Loads the three models once. device: the graphics card (indexer, live checks) or "cpu"."""

    def __init__(self, device=D.CARD):
        import onnxruntime as ort
        from ultralytics import YOLO
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision
        self.device = device
        if device == "mps":
            _choose_on_processor()
        self.yolo = YOLO(os.path.join(FACE_DIR, "face_yolov8m.pt"))
        prov = (["CUDAExecutionProvider", "CPUExecutionProvider"] if device == "cuda"
                else ["CPUExecutionProvider"])
        try:
            self.emo = ort.InferenceSession(os.path.join(FACE_DIR, "enet_b0_8_va_mtl.onnx"), providers=prov)
        except Exception:  # noqa: BLE001 - no CUDA runtime for onnx: the processor is fast enough
            self.emo = ort.InferenceSession(os.path.join(FACE_DIR, "enet_b0_8_va_mtl.onnx"),
                                            providers=["CPUExecutionProvider"])
        self._mp, self._vision = mp, vision
        self._lm = vision.FaceLandmarker.create_from_options(vision.FaceLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=os.path.join(FACE_DIR, "face_landmarker.task")),
            output_face_blendshapes=True, output_facial_transformation_matrixes=True, num_faces=1,
            min_face_detection_confidence=0.3, min_face_presence_confidence=0.3))

    # ------------------------------------------------------------------ steps
    def _boxes(self, images):
        with D.TURN:
            res = self.yolo.predict(images, conf=0.40, imgsz=640, verbose=False,
                                    device=0 if self.device == "cuda" else self.device, half=self.device == "cuda")
        out = []
        for r in res:
            out.append([tuple(float(v) for v in b) for b in r.boxes.xyxy.cpu().numpy()])
        return out

    @staticmethod
    def _square(im, box, grow):
        x1, y1, x2, y2 = box
        cx, cy, s = (x1 + x2) / 2, (y1 + y2) / 2, max(x2 - x1, y2 - y1) * grow
        return im.crop((int(cx - s / 2), int(cy - s / 2), int(cx + s / 2), int(cy + s / 2)))

    def _emotions(self, crops):
        if not crops:
            return np.zeros((0, 10), np.float32)
        x = np.stack([((np.asarray(c.resize((224, 224), Image.BILINEAR), np.float32) / 255 - MEAN) / STD)
                      .transpose(2, 0, 1) for c in crops]).astype(np.float32)
        y = self.emo.run(None, {"input": x})[0]
        e = np.exp(y[:, :8] - y[:, :8].max(1, keepdims=True))
        return np.concatenate([e / e.sum(1, keepdims=True), np.tanh(y[:, 8:10])], 1)   # probs, valence, arousal

    def _movements(self, crop):
        """52 blendshapes + (yaw, pitch, roll) in degrees, or (None, None) if MediaPipe can't read it."""
        c = crop.resize((320, 320), Image.BILINEAR) if min(crop.size) < 320 else crop
        img = self._mp.Image(image_format=self._mp.ImageFormat.SRGB, data=np.asarray(c.convert("RGB")))
        r = self._lm.detect(img)
        if not r.face_blendshapes:
            return None, None
        bs = np.array([b.score for b in r.face_blendshapes[0]], np.float32)
        m = np.array(r.facial_transformation_matrixes[0])[:3, :3]
        yaw = math.degrees(math.asin(max(-1.0, min(1.0, -m[2, 0]))))
        pitch = math.degrees(math.atan2(m[2, 1], m[2, 2]))
        roll = math.degrees(math.atan2(m[1, 0], m[0, 0]))
        return bs, (yaw, pitch, roll)

    # ------------------------------------------------------------------ public
    def read(self, images, max_faces=4):
        """For each PIL image: a list of faces (biggest first), each a dict with
        box (x1,y1,x2,y2 as 0..1), px, emo (8), val, aro, bs (52 or None), pose (3 or None), crop."""
        images = [im.convert("RGB") for im in images]
        all_boxes = self._boxes(images) if images else []
        out = []
        for im, boxes in zip(images, all_boxes):
            W, H = im.size
            boxes = sorted(boxes, key=lambda b: -(b[2] - b[0]) * (b[3] - b[1]))[:max_faces]
            boxes = [b for b in boxes if min(b[2] - b[0], b[3] - b[1]) >= MIN_FACE]
            tight = [self._square(im, b, 1.15) for b in boxes]
            emo = self._emotions(tight)
            faces = []
            for k, b in enumerate(boxes):
                wide = self._square(im, b, 1.8)
                bs, pose = self._movements(wide)
                faces.append({"box": (b[0] / W, b[1] / H, b[2] / W, b[3] / H),
                              "px": int(min(b[2] - b[0], b[3] - b[1])),
                              "emo": emo[k, :8], "val": float(emo[k, 8]), "aro": float(emo[k, 9]),
                              "bs": bs, "pose": pose, "crop": self._square(im, b, 1.35)})
            out.append(faces)
        return out


# ---------------------------------------------------------------------- traits
def _c(x, lo, hi):
    """0 below lo, 1 above hi, straight line between (NaN stays NaN = not measured)."""
    return np.clip((x - lo) / (hi - lo), 0.0, 1.0)


def traits(emo, val, aro, bs, pose):
    """Searchable traits, each 0..1. Works on one face or on many at once (arrays with the face
    count in front). bs/pose may be None or NaN where MediaPipe couldn't read the face: the traits
    that need them come out 0."""
    emo = np.asarray(emo, np.float32)
    lead = emo.shape[:-1]
    val, aro = np.asarray(val, np.float32), np.asarray(aro, np.float32)
    bs = np.full(lead + (52,), np.nan, np.float32) if bs is None else np.asarray(bs, np.float32)
    pose = np.full(lead + (3,), np.nan, np.float32) if pose is None else np.asarray(pose, np.float32)
    e = {n: emo[..., i] for i, n in enumerate(EMOTIONS)}
    b = lambda n: bs[..., BS[n]]                           # noqa: E731
    both = lambda x, y: (b(x) + b(y)) / 2                  # noqa: E731
    t = {"happy": e["happiness"], "sad": e["sadness"], "angry": e["anger"], "scared": e["fear"],
         "disgusted": e["disgust"], "contempt": e["contempt"], "neutral": e["neutral"],
         "surprised": e["surprise"], "positive": _c(val, 0.1, 0.6), "negative": _c(-val, 0.1, 0.5),
         "intense": _c(aro, 0.3, 0.8), "calm": _c(-aro, -0.1, 0.4)}
    smile = both("mouthSmileLeft", "mouthSmileRight")
    jaw = b("jawOpen")
    blink_l, blink_r = b("eyeBlinkLeft"), b("eyeBlinkRight")
    blink = _c((blink_l + blink_r) / 2, 0.38, 0.58)
    open_eyes = 1 - np.nan_to_num(blink)
    eye_h = both("eyeLookOutLeft", "eyeLookInRight") - both("eyeLookInLeft", "eyeLookOutRight")
    eye_v = both("eyeLookUpLeft", "eyeLookUpRight") - both("eyeLookDownLeft", "eyeLookDownRight")
    brows = (b("browInnerUp") + both("browOuterUpLeft", "browOuterUpRight")) / 2
    t.update({
        "smiling": np.fmax(_c(smile, 0.25, 0.6), e["happiness"] * 0.9),   # fmax: emotion alone if unmeasured
        "laughing": np.minimum(np.fmax(_c(smile, 0.2, 0.5), e["happiness"]), _c(jaw, 0.15, 0.4)),
        "big smile": _c(smile, 0.45, 0.8),
        "mouth open": _c(jaw, 0.2, 0.5),
        "mouth closed": 1 - _c(jaw, 0.05, 0.2),
        "eyes closed": blink,
        "wink": _c(np.abs(blink_l - blink_r), 0.3, 0.55) * _c(np.maximum(blink_l, blink_r), 0.5, 0.7),
        "eyes wide": _c(both("eyeWideLeft", "eyeWideRight"), 0.2, 0.5),
        "squint": _c(both("eyeSquintLeft", "eyeSquintRight"), 0.45, 0.75),
        # MediaPipe reads relaxed closed lips as a light pucker: only strong ones count
        "pout": _c(np.maximum(b("mouthPucker"), b("mouthFunnel")), 0.85, 0.97) * (1 - _c(smile, 0.2, 0.4)),
        "lip bite": _c(b("mouthRollLower"), 0.25, 0.55) * (1 - _c(jaw, 0.25, 0.5)),
        "frown": np.maximum(_c(both("mouthFrownLeft", "mouthFrownRight"), 0.2, 0.45),
                            _c(both("browDownLeft", "browDownRight"), 0.4, 0.7)),
        "brows raised": _c(brows, 0.7, 0.9),             # resting brows often read 0.3-0.7
        "puffed cheeks": _c(b("cheekPuff"), 0.25, 0.55),
        "sneer": _c(both("noseSneerLeft", "noseSneerRight"), 0.3, 0.6),
        "smirk": _c(np.abs(b("mouthSmileLeft") - b("mouthSmileRight")), 0.15, 0.4) * _c(smile, 0.1, 0.3),
        "eyes looking up": _c(eye_v, 0.3, 0.6) * open_eyes,
        "eyes looking down": _c(-eye_v, 0.45, 0.7) * open_eyes,
        "eyes looking sideways": _c(np.abs(eye_h), 0.5, 0.8) * open_eyes,
        # not searchable (leading _): the face's shape backing up an emotion reading, for ranking
        "_brows down": _c(both("browDownLeft", "browDownRight"), 0.03, 0.30),
        "_mouth down": _c(both("mouthFrownLeft", "mouthFrownRight"), 0.03, 0.25),
        "_open face": np.fmax(np.fmax(_c(brows, 0.55, 0.85), _c(jaw, 0.1, 0.4)),
                              _c(both("eyeWideLeft", "eyeWideRight"), 0.1, 0.4)),
    })
    yaw, pitch, roll = pose[..., 0], pose[..., 1], pose[..., 2]      # pitch < 0: chin up
    # where the eyes point = head turn + eye turn (eyes turned fully ~ 40 degrees). People often
    # turn the head and keep the eyes on the lens: that still counts as eye contact.
    gaze_h, gaze_v = yaw + 40 * eye_h, -pitch + 35 * eye_v
    at = (1 - _c(np.abs(gaze_h), 14, 26)) * (1 - _c(np.abs(gaze_v), 14, 26)) * open_eyes
    t.update({
        "facing camera": (1 - _c(np.abs(yaw), 12, 30)) * (1 - _c(np.abs(pitch), 15, 30)),
        "head turned": _c(np.abs(yaw), 22, 40), "profile": _c(np.abs(yaw), 50, 70),
        "head tilted": _c(np.abs(roll), 18, 32),
        "looking up": _c(-pitch, 15, 28), "looking down": _c(pitch, 12, 25),
        "looking at camera": at,
        "looking away": (1 - at) * open_eyes,
        "over the shoulder": at * _c(np.abs(yaw), 25, 40),
    })
    t = {k: np.nan_to_num(np.asarray(v, np.float32), nan=0.0) for k, v in t.items()}
    return {k: float(v) for k, v in t.items()} if not lead else t


# what people type -> trait (longest phrases are matched first)
WORDS = {
    "smiling": "smiling", "smile": "smiling", "smiles": "smiling", "grinning": "big smile", "grin": "big smile",
    "big smile": "big smile", "beaming": "big smile", "laughing": "laughing", "laugh": "laughing",
    "laughs": "laughing", "giggling": "laughing", "happy": "happy", "joyful": "happy", "cheerful": "happy",
    "sad": "sad", "unhappy": "sad", "upset": "sad", "angry": "angry", "mad": "angry", "furious": "angry",
    "annoyed": "angry", "scared": "scared", "afraid": "scared", "frightened": "scared", "fearful": "scared",
    "disgusted": "disgusted", "grossed out": "disgusted", "contempt": "contempt", "smug": "smirk",
    "smirk": "smirk", "smirking": "smirk", "neutral": "neutral", "serious": "neutral",
    "expressionless": "neutral", "straight face": "neutral", "blank stare": "neutral",
    "surprised": "surprised", "shocked": "surprised", "astonished": "surprised", "amazed": "surprised",
    "mouth open": "mouth open", "open mouth": "mouth open", "mouth wide open": "mouth open",
    "mouth closed": "mouth closed", "closed mouth": "mouth closed",
    "eyes closed": "eyes closed", "closed eyes": "eyes closed", "eyes shut": "eyes closed",
    "wink": "wink", "winking": "wink", "eyes wide": "eyes wide", "wide eyed": "eyes wide",
    "wide eyes": "eyes wide", "squinting": "squint", "squint": "squint",
    "pout": "pout", "pouting": "pout", "duck face": "pout", "kissy face": "pout", "blowing a kiss": "pout",
    "lip bite": "lip bite", "biting lip": "lip bite", "biting her lip": "lip bite", "lip biting": "lip bite",
    "frown": "frown", "frowning": "frown", "brows raised": "brows raised", "raised eyebrows": "brows raised",
    "eyebrows raised": "brows raised", "puffed cheeks": "puffed cheeks", "sneer": "sneer", "sneering": "sneer",
    "looking at camera": "looking at camera", "looking at the camera": "looking at camera",
    "eye contact": "looking at camera", "looking at viewer": "looking at camera",
    "looking at you": "looking at camera", "staring": "looking at camera",
    "over the shoulder": "over the shoulder", "looking over shoulder": "over the shoulder",
    "looking over her shoulder": "over the shoulder",
    "looking away": "looking away", "looking off camera": "looking away",
    "looking up": "looking up", "looking down": "looking down", "eyes up": "eyes looking up",
    "eyes looking up": "eyes looking up", "eyes down": "eyes looking down",
    "looking sideways": "eyes looking sideways", "side glance": "eyes looking sideways",
    "facing camera": "facing camera", "facing the camera": "facing camera", "head turned": "head turned",
    "profile": "profile", "side profile": "profile", "head tilted": "head tilted", "tilted head": "head tilted",
    "positive": "positive", "excited": "intense", "intense": "intense", "calm": "calm", "relaxed": "calm",
}
# face words no measurement covers: matched against the face close-ups' fingerprints instead
FACE_PHRASES = ["tongue out", "sticking tongue out", "licking lips", "blushing", "crying", "tears",
                "showing teeth", "teeth", "yawning", "sleepy", "shy", "embarrassed", "playful",
                "flirty", "seductive", "sultry", "bored", "pained", "grimace", "moaning", "orgasm face",
                "ahegao", "makeup", "red lipstick", "freckles", "glasses", "bangs", "messy hair"]


def split_query(q):
    """'laughing looking at camera red dress' -> (['laughing', 'looking at camera'], [], 'red dress').
    Returns (traits, face phrases, the rest for the whole-picture search)."""
    words = " " + " ".join(q.lower().replace(",", " ").split()) + " "
    found_t, found_p = [], []
    for phrase in sorted(list(WORDS) + FACE_PHRASES, key=len, reverse=True):
        key = f" {phrase} "
        if key in words:
            words = words.replace(key, " ", 1)
            if phrase in WORDS:
                if WORDS[phrase] not in found_t:
                    found_t.append(WORDS[phrase])
            elif phrase not in found_p:
                found_p.append(phrase)
    rest = " ".join(w for w in words.split() if w not in ("and", "with", "while", "her", "his", "a", "the"))
    return found_t, found_p, rest


# ---------------------------------------------------------------------- storage
RAW_LEN = 8 + 2 + 52 + 3 + 4 + 1          # emo, val/aro, blendshapes, pose, box, face size (px)


def pack(face):
    """One face reading -> 70 half-size numbers (NaN where MediaPipe couldn't read the face)."""
    v = np.full(RAW_LEN, np.nan, np.float32)
    v[:8] = face["emo"]
    v[8:10] = face["val"], face["aro"]
    if face["bs"] is not None:
        v[10:62] = face["bs"]
    if face["pose"] is not None:
        v[62:65] = face["pose"]
    v[65:69] = face["box"]
    v[69] = min(face["px"], 60000)
    return v.astype(np.float16).tobytes()


def unpack(blob):
    v = np.frombuffer(blob, np.float16).astype(np.float32)
    bs = None if np.isnan(v[10]) else v[10:62]
    pose = None if np.isnan(v[62]) else tuple(float(x) for x in v[62:65])
    return {"emo": v[:8], "val": float(v[8]), "aro": float(v[9]), "bs": bs, "pose": pose,
            "box": tuple(v[65:69]), "px": float(v[69])}


_FULL = traits(np.full(8, 0.1), 0.0, 0.0, None, None)
TRAIT_NAMES = list(_FULL)                 # fixed order for the helper's table of traits
TRAIT_AT = {n: i for i, n in enumerate(TRAIT_NAMES)}


def trait_table(blobs):
    """Stored readings -> (uint8 table: one row per face, one column per TRAIT_NAMES; face sizes)."""
    if not blobs:
        return np.zeros((0, len(TRAIT_NAMES)), np.uint8), np.zeros(0, np.float32)
    v = np.frombuffer(b"".join(blobs), np.float16).reshape(len(blobs), RAW_LEN).astype(np.float32)
    t = traits(v[:, :8], v[:, 8], v[:, 9], v[:, 10:62], v[:, 62:65])
    table = np.stack([np.rint(255 * t[n]) for n in TRAIT_NAMES], 1).astype(np.uint8)
    return table, v[:, 69]


# the face's shape that should agree with an emotion reading (0..1 trait), for ranking only
BACKED_BY = {"angry": "_brows down", "sad": "_mouth down", "surprised": "_open face", "scared": "_open face"}


def reliability(px):
    """How far an expression reading on a face this many pixels wide can be trusted (0.45..1).
    Faces from the small preview pictures are mostly 30-60 px, where the emotion reader guesses."""
    px = np.asarray(px, np.float32)
    return (0.45 + 0.55 * np.clip((px - 32) / (110 - 32), 0, 1)
            + 0.05 * np.clip((px - 110) / 290, 0, 1))     # past that, bigger still wins ties


def rank_rows(rows, wanted, px):
    """Like score_rows, but for ordering: weighted by face size and, for emotions, by whether the
    face's shape agrees. Never decides what matches, only which matches come first."""
    sc = score_rows(rows, wanted) * reliability(px)
    for w in wanted:
        if w in BACKED_BY and BACKED_BY[w] in TRAIT_AT:
            sc = sc * (0.55 + 0.45 * rows[:, TRAIT_AT[BACKED_BY[w]]].astype(np.float32) / 255)
    return sc


def score_rows(rows, wanted):
    """rows: (n, len(TRAIT_NAMES)) uint8; wanted: trait names. All must hold: score = the weakest one."""
    cols = [TRAIT_AT[w] for w in wanted if w in TRAIT_AT]
    if not cols:
        return np.zeros(len(rows), np.float32)
    return rows[:, cols].min(axis=1).astype(np.float32) / 255
