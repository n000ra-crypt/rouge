# Picture search (optional)

Lets Rouge search by look ("red dress") and by face expression ("smiling"). Rouge works without it.
It needs an NVIDIA graphics card (Windows, Linux) or a Mac with Apple's own chip and macOS 14 or newer, about 5 GB of memory while it runs, and Python 3.13 (what it is made and tested with).

## Set up

On a Mac and on Linux, Rouge's home page does all of this ("Search by look", at the bottom), and reads new pictures too. On Windows the installer
does. By hand there: `Rouge.exe --get-picture-search` (or `python viper_app.py --get-picture-search`). It gets,
about 7.5 GB in all (8 GB on Linux, 5 GB on a Mac):

- its own copy of Python 3.13, PyTorch (with CUDA for NVIDIA cards) and the libraries in `requirements.txt`, into `looks/python/`
- the models, into `looks/model/` (`search_setup.py` lists every address). They aren't part of this repository and have their own
  licences: `google/siglip2-large-patch16-384`, `SmilingWolf/wd-eva02-large-tagger-v3`, `face_yolov8m.pt` (ADetailer),
  `face_landmarker.task` (MediaPipe) and `enet_b0_8_va_mtl.onnx` (HSEmotion)

To use another Python, write the full path of its `pythonw.exe` (Mac and Linux: `python3`) in `looks/python.txt`.

Once Rouge has collected some sets, choose "Read new pictures" in the Start menu, or on a Mac and on Linux on the home page
(`Rouge.exe --read-new-pictures`). It reads the small preview pictures and the faces in them, keeps
only numbers about them, and can be stopped and started again at any time. Run it now and then for new sets.

Rouge starts the helper by itself and stops it when you close Rouge.

## Files

| File | What it does |
| --- | --- |
| `looks_index.py` | Gives every set's previews a fingerprint |
| `looks_server.py` | Answers searches, on this PC only (port 8643) |
| `model_reader.py`, `deep_store.py`, `picture_net.py` | Read every picture of a person's sets when a search needs them |
| `faces.py` | Finds faces and reads their expression. It doesn't recognise people |
| `tagger.py` | Clothing, colours, hair, setting |
| `card_check.py` | On a Mac: finds the fastest way its chip gives the right answers |
