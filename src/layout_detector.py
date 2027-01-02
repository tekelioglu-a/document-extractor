"""PP-DocLayoutV4 inference boundary: page imagery in, displayed PDF boxes out.

The isolated environment avoids conflicts with DEX's OCR/PyTorch dependencies.
Only detection is delegated; original PDF content and ownership stay in DEX.
"""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parent.parent


from toolchain import V4_FILES
MODEL_FILES = tuple(V4_FILES)


## @brief Resolve the configured layout interpreter and model installation.
# @details Detector predictions are physical proposals, not final grammatical decisions.
# @return Tuple of the computed values in the order established by the implementation.
def installation():
    python=ROOT / '.layout_venv/bin/python'
    legacy=ROOT / '.layout-venv/bin/python'
    if not python.is_file() and legacy.is_file():
        python=legacy  # Do not move a virtual environment: use its interpreter directly.
    model=ROOT / '.models/V4'
    old_model=ROOT / 'models/V4'
    if not all((model/name).is_file() for name in MODEL_FILES) and all((old_model/name).is_file() for name in MODEL_FILES):
        model=old_model
    return (Path(os.environ.get('DEX_LAYOUT_PYTHON', python)),
            Path(os.environ.get('DEX_LAYOUT_MODEL_DIR', model)))


## @brief Run the layout detector for the requested PDF pages and return its proposals.
# @details Detector predictions are physical proposals, not final grammatical decisions.
# @param path File path or physical path record for the current operation.
# @param count Number of pages, glyphs or results expected by the caller.
# @return Per-page layout detector proposals.
def detect(path, count):
    python, model = installation()
    if not python.is_file() or not all((model/name).is_file() for name in MODEL_FILES):
        raise RuntimeError('PP-DocLayoutV4 is not installed; run ./dex check-tools (see dex_manual.md)')
    with tempfile.TemporaryDirectory() as tmp:
        output = Path(tmp) / 'regions.json'
        from paddle_threads import can_filter, filter_warning
        command=[str(python), "-E", "-s", __file__, str(path), str(model), str(output)]
        if can_filter(ROOT/'dex.conf',python):
            proc=subprocess.run(command,stdout=subprocess.DEVNULL,stderr=subprocess.PIPE,text=True)
            # On failure report the original unfiltered diagnostics.
            sys.stderr.write(filter_warning(proc.stderr) if proc.returncode==0 else proc.stderr)
            proc.check_returncode()
        else:
            subprocess.run(command,check=True,stdout=subprocess.DEVNULL)
        pages = json.loads(output.read_text())
    if len(pages) != count:
        raise ValueError('Layout detector returned a different page count')
    return pages


## @brief Run model inference in the isolated layout environment and serialize the proposals.
# @details Detector predictions are physical proposals, not final grammatical decisions.
# @param path File path or physical path record for the current operation.
# @param model_dir Directory containing the layout detector model files.
# @param output Output destination for the requested operation.
# @return None; effects are applied to the explicitly provided state or destination.
def infer(path, model_dir, output):
    # Rendering and inference parameters match the selected benchmark.
    for name in ('OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'OPENBLAS_NUM_THREADS'):
        os.environ.setdefault(name, '4')
    os.environ.setdefault('PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK', 'True')
    import fitz
    import numpy as np
    from paddleocr import LayoutDetection
    model = LayoutDetection(model_name='PP-DocLayoutV4', model_dir=model_dir,
                            device=os.environ.get('DEX_LAYOUT_DEVICE', 'cpu'),
                            cpu_threads=int(os.environ['OMP_NUM_THREADS']), enable_mkldnn=False)
    pages = []
    with fitz.open(path) as doc:
        for page in doc:
            pix = page.get_pixmap(matrix=fitz.Matrix(2, 2), alpha=False)
            rgb = np.frombuffer(pix.samples, np.uint8).reshape(pix.height, pix.width, 3)
            result = next(iter(model.predict(rgb[:, :, ::-1].copy(), batch_size=1,
                           threshold=.25, layout_nms=True, filter_overlap_boxes=False,
                           layout_split_formula=True)))
            scale = [page.rect.width / pix.width, page.rect.height / pix.height] * 2
            pages.append([dict(label=b['label'], score=float(b['score']),
                               bbox=[float(v)*s for v,s in zip(b['coordinate'],scale)])
                          for b in result['boxes']])
    Path(output).write_text(json.dumps(pages))


if __name__ == '__main__':
    infer(*sys.argv[1:])
