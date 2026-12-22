# Picture search (optional)

Lets Rouge search by look ("red dress") and by face expression ("smiling"). Rouge works without it.
It needs an NVIDIA graphics card, about 5 GB of memory while it runs, and Python 3.13 (what it is made and tested with).

## Set up

1. Install PyTorch with CUDA (<https://pytorch.org>), then `pip install -r looks/requirements.txt`.
2. Put these models in `looks/model/`. They aren't part of this repository and have their own licences:

   | Folder | What goes in it |
   | --- | --- |
   | `siglip2-large-patch16-384/` | all files of `google/siglip2-large-patch16-384` (Hugging Face) |
   | `wd-eva02-large-tagger-v3/` | `config.json`, `model.safetensors`, `selected_tags.csv` of `SmilingWolf/wd-eva02-large-tagger-v3` (Hugging Face) |
   | `faces/` | `face_yolov8m.pt` (ADetailer), `face_landmarker.task` (MediaPipe), `enet_b0_8_va_mtl.onnx` (HSEmotion) |

3. If the Python to use isn't the normal one, write the full path of its `pythonw.exe` in `looks/python.txt`.
4. Run `python looks/looks_index.py` once Rouge has collected some sets. It reads the small preview pictures, keeps only
   numbers about them, and can be stopped and started again at any time. Run it now and then for new sets.
   Add `--thumb-faces` to read faces as well, which searches like "smiling" over the whole library need.

`Start Rouge hidden.vbs` and the tray icon start the helper together with Rouge.

## Files

| File | What it does |
| --- | --- |
| `looks_index.py` | Gives every set's previews a fingerprint |
| `looks_server.py` | Answers searches, on this PC only (port 8643) |
| `model_reader.py`, `deep_store.py`, `picture_net.py` | Read every picture of a person's sets when a search needs them |
| `faces.py` | Finds faces and reads their expression. It doesn't recognise people |
| `tagger.py` | Clothing, colours, hair, setting |
