"""Single dependency specification for check-tools and layout installation."""
from pathlib import Path
import hashlib
import json
import os
import shlex
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parent.parent
SYSTEM_PYTHON=Path('/usr/bin/python3')
MATH_PYTHON=ROOT/'.math_venv/bin/python'
V4_REVISION='d77d29861881a39d6ca2585a586c34d8e0caffb1'
V4_FILES={
    'inference.yml':'12073ce49d0f7c96fc5ad5ebda2098267913b6b4a21fe453a9085765034ee408',
    'inference.json':'9c4cdcecfee996d8c3f209b896ed10171e5e82821e8de5fdeecdef8769a3793b',
    'inference.pdiparams':'7d05848c1c8639b11c550b3579c46050079489d1dceb236e84c373ba29cbcc8b',
}
LAYOUT_PACKAGES={'paddlepaddle':('paddle','3.3.1'),'paddleocr':('paddleocr','3.8.0'),
                 'PyMuPDF':('pymupdf','1.26.6'),'numpy':('numpy','2.3.5'),'Pillow':('PIL','13.0.0')}
MATH_PACKAGES={'PyMuPDF':('pymupdf',None),'pypdf':('pypdf',None),'numpy':('numpy',None),
               'Pillow':('PIL',None),'fonttools':('fontTools',None)}
LEGACY_PACKAGES={'pix2tex':('pix2tex',None),'cupy':('cupy',None)}
OS_TOOLS={'python3':('python3','--version'),'pdftops':('poppler-utils','-v'),
          'tesseract':('tesseract-ocr','--version'),'fc-list':('fontconfig','--version'),
          'curl':('curl','--version'),'sha256sum':('coreutils','--version')}
OLLAMA_MODEL='glm-ocr'


def run(args,**kwargs):
    return subprocess.run([str(a) for a in args],capture_output=True,text=True,timeout=kwargs.pop('timeout',30),**kwargs)


def checked(args):
    print('+',shlex.join(map(str,args)),flush=True)
    subprocess.run([str(a) for a in args],check=True)


def digest_ok(path,name):
    try:
        with (path/name).open('rb') as f:
            return hashlib.file_digest(f,'sha256').hexdigest()==V4_FILES[name]
    except OSError:
        return False


def python_packages(python,spec):
    if not python.is_file():
        return {n:(False,'environment missing') for n in spec}
    # Run in the selected venv, not the Python which launched DEX.
    script="""import importlib, importlib.metadata, json, sys
spec=json.loads(sys.argv[1]); result={}
for name,(module,pin) in spec.items():
 try:
  v=importlib.metadata.version(name); importlib.import_module(module)
  result[name]=[not pin or v==pin,v if not pin or v==pin else v+' (requires '+pin+')']
 except Exception as e: result[name]=[False,str(e)]
print(json.dumps(result))"""
    try:
        p=run([python,'-E','-s','-c',script,json.dumps(spec)],timeout=120)
        if p.returncode==0:
            return json.loads(p.stdout.splitlines()[-1])
    except (OSError,ValueError,subprocess.TimeoutExpired):
        pass
    return {n:(False,'environment probe failed') for n in spec}


def ensure_python(path):
    if not path.is_file():
        checked([SYSTEM_PYTHON,'-E','-s','-m','venv',path.parent.parent])


def install_packages(python,spec):
    ensure_python(python)
    missing=python_packages(python,spec)
    packages=[n+('=='+pin if pin else '') for n,(_,pin) in spec.items() if not missing[n][0]]
    if packages:
        checked([python,'-E','-s','-m','pip','--isolated','install',*packages])


def setup_layout():
    from layout_detector import installation
    python,_=installation()
    model=Path(os.environ.get('DEX_LAYOUT_MODEL_DIR',ROOT/'.models/V4'))
    # Existing venv remains in its original location; never rename scripts.
    install_packages(python,LAYOUT_PACKAGES)
    model.mkdir(parents=True,exist_ok=True)
    for name in V4_FILES:
        if digest_ok(model,name):
            continue
        legacy=ROOT/'models/V4'
        target=model/name
        if model!=legacy and digest_ok(legacy,name):
            shutil.move(legacy/name,target)
            continue
        part=model/(name+'.part')
        checked(['curl','--fail','--location','--retry','2',
                 f'https://huggingface.co/PaddlePaddle/PP-DocLayoutV4/resolve/{V4_REVISION}/{name}',
                 '--output',part])
        with part.open('rb') as f:
            if hashlib.file_digest(f,'sha256').hexdigest()!=V4_FILES[name]:
                part.unlink()
                raise ValueError(f'Checksum mismatch: {name}')
        part.replace(target)


if __name__=='__main__':
    setup_layout()
