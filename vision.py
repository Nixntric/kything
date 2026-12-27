"""Screenshot -> boxes around everything that looks clickable, for windows whose
accessibility tree has nothing to offer (games, canvas apps).

Model: OmniParser v2's interactable-region detector (a YOLO11m by Microsoft,
AGPL-3.0), as an ONNX export. It is NOT part of this repo: install.sh offers to
download it into ~/.local/share/kything/models. Runs on the CPU with
onnxruntime (needs .venv-magnet, see install.sh).
"""
import os

import numpy as np
import onnxruntime as ort
from PIL import Image

MODEL = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")),
                     "kything", "models", "omniparser-v2-icon-detect.onnx")
SIZE = 640          # the export's fixed input size
SCORE = 0.08        # OmniParser's demo uses 0.05; a bit higher drops most junk boxes
IOU = 0.4           # overlap above which the weaker of two boxes is dropped
TILE_ABOVE = 1.6    # source side longer than SIZE * this -> also look at it in tiles


def nms(boxes, scores, iou):
    order = scores.argsort()[::-1]
    keep = []
    while order.size:
        i = order[0]
        keep.append(i)
        x1 = np.maximum(boxes[i, 0], boxes[order[1:], 0])
        y1 = np.maximum(boxes[i, 1], boxes[order[1:], 1])
        x2 = np.minimum(boxes[i, 2], boxes[order[1:], 2])
        y2 = np.minimum(boxes[i, 3], boxes[order[1:], 3])
        inter = np.clip(x2 - x1, 0, None) * np.clip(y2 - y1, 0, None)
        area = (boxes[:, 2] - boxes[:, 0]) * (boxes[:, 3] - boxes[:, 1])
        union = area[i] + area[order[1:]] - inter
        order = order[1:][inter / np.maximum(union, 1e-6) < iou]
    return keep


class Detector:
    def __init__(self, model=MODEL):
        if not os.path.exists(model):
            raise FileNotFoundError(f"{model} (run install.sh to download it)")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = max(1, (os.cpu_count() or 4) // 2)
        self.session = ort.InferenceSession(model, opts, providers=["CPUExecutionProvider"])
        self.input = self.session.get_inputs()[0].name

    def _run(self, img):
        """Boxes (x1, y1, x2, y2) and scores for one PIL image, in its own pixels."""
        w, h = img.size
        scale = SIZE / max(w, h)
        nw, nh = max(1, round(w * scale)), max(1, round(h * scale))
        canvas = Image.new("RGB", (SIZE, SIZE), (114, 114, 114))   # letterbox
        canvas.paste(img.resize((nw, nh), Image.BILINEAR), (0, 0))
        x = np.asarray(canvas, np.float32).transpose(2, 0, 1)[None] / 255.0
        out = self.session.run(None, {self.input: x})[0][0]        # (5, 8400)
        cx, cy, bw, bh, score = out
        sel = score >= SCORE
        cx, cy, bw, bh, score = cx[sel], cy[sel], bw[sel], bh[sel], score[sel]
        boxes = np.stack([cx - bw / 2, cy - bh / 2, cx + bw / 2, cy + bh / 2], 1) / scale
        return boxes, score

    def detect(self, path, out_size=None):
        """[(x, y, w, h), ...] in the screenshot's pixels, or scaled to out_size (w, h):
        the shell's screenshots are in device pixels, window positions are logical."""
        img = Image.open(path).convert("RGB")
        w, h = img.size
        fx, fy = (out_size[0] / w, out_size[1] / h) if out_size else (1.0, 1.0)
        boxes = [self._run(img)]
        if max(w, h) > SIZE * TILE_ABOVE:
            # small icons vanish when a big window is shrunk to 640 px: add 2x2 tiles
            # (overlapping, so nothing is lost on a seam)
            tw, th = int(w * 0.55), int(h * 0.55)
            for ox in (0, w - tw):
                for oy in (0, h - th):
                    b, s = self._run(img.crop((ox, oy, ox + tw, oy + th)))
                    boxes.append((b + [ox, oy, ox, oy], s))
        all_boxes = np.concatenate([b for b, _ in boxes]) if boxes else np.zeros((0, 4))
        all_scores = np.concatenate([s for _, s in boxes]) if boxes else np.zeros(0)
        if not len(all_scores):
            return []
        keep = nms(all_boxes, all_scores, IOU)
        out = []
        for i in keep:
            x1, y1, x2, y2 = all_boxes[i]
            x1, y1 = max(0, x1), max(0, y1)
            x2, y2 = min(w, x2), min(h, y2)
            if x2 - x1 >= 4 and y2 - y1 >= 4:
                out.append((int(x1 * fx), int(y1 * fy), int((x2 - x1) * fx), int((y2 - y1) * fy)))
        return out
