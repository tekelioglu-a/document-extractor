"""Check-only Paddle CPU threading probe; runtime reads the saved decision."""
import json
import os
from pathlib import Path
import re
import subprocess
import tempfile

THREAD_VARS = ('OMP_NUM_THREADS','MKL_NUM_THREADS','OPENBLAS_NUM_THREADS')
WARNING = re.compile(
    r'(?m)^WARNING: OMP_NUM_THREADS set to \d+, not 1\. The computation speed will not be optimized if you use data parallel\. It will fail if this PaddlePaddle binary is compiled with OpenBlas since OpenBlas does not support multi-threads\.\r?\nPLEASE USE OMP_NUM_THREADS WISELY\.\r?\n?')


## @brief Determine independent Paddle CPU thread settings.
# @details Only known-compatible build evidence permits suppression of the targeted warning.
# @return Mapping of the resulting fields.
def thread_settings():
    return {k:os.environ.get(k,'4') for k in THREAD_VARS}


## @brief Relative file metadata survives relocation; changed builds invalidate the test.
# @details Only known-compatible build evidence permits suppression of the targeted warning.
# @param python Path of the intended Python interpreter.
# @return List of resulting values in the order established by the implementation.
def identity(python):
    """Relative file metadata survives relocation; changed builds invalidate the test."""
    root=Path(python).parent.parent
    files=[]
    for site in root.glob('lib/python*/site-packages'):
        for p in [*site.glob('paddlepaddle*.dist-info/METADATA'),
                  *site.glob('paddle/base/*.so'),*site.glob('paddle/libs/*'),
                  *site.glob('paddle/__init__.py')]:
            if p.is_file():
                st=p.stat()
                files.append([str(p.relative_to(root)),st.st_size,st.st_mtime_ns])
    if not files:
        return None
    st=Path(python).stat()
    return [st.st_size,st.st_mtime_ns,sorted(files)]


## @brief Probe the installed Paddle build with a CPU calculation before accepting its threading
#   capability.
# @details Only known-compatible build evidence permits suppression of the targeted warning.
# @param python Path of the intended Python interpreter.
# @return Paddle compatibility probe result and diagnostic detail.
def test_build(python):
    settings=thread_settings()
    result=dict(passed=False,status='not tested',threads=settings,build=None,paddle_check_detail='layout Python or identifiable Paddle build missing')
    try:
        result['build']=identity(python)
        if not Path(python).is_file() or not result['build']:
            return result
        result['status']='failed'
        code="""import json,paddle
paddle.set_device('cpu')
a=paddle.full([256,256],2.,dtype='float32')
b=paddle.full([256,256],3.,dtype='float32')
c=paddle.matmul(a,b)
assert bool((c==1536.).all().item())
mkl=getattr(paddle.version,'mkl',None)
try:
 mkl=mkl() if callable(mkl) else mkl
except Exception:
 mkl=None
print(json.dumps({'version':paddle.__version__, 'mkl':str(mkl) if mkl is not None else 'unknown'}))
"""
        p=subprocess.run([str(python),'-E','-s','-c',code],env={**os.environ,**settings},
                         capture_output=True,text=True,timeout=90)
        if p.returncode:
            result['paddle_check_detail']=(p.stderr or p.stdout or f'exit {p.returncode}')[-600:]
        else:
            info=json.loads(p.stdout.splitlines()[-1])
            result.update(passed=True,status='passed',paddle_check_detail='CPU matrix multiplication passed',
                          paddle_version=str(info['version']),paddle_mkl=str(info['mkl']))
    except (OSError,ValueError,subprocess.TimeoutExpired,IndexError,KeyError,TypeError) as error:
        result['paddle_check_detail']=str(error)
    return result


## @brief Only check-tools calls this function; preserve other configuration keys.
# @details Only known-compatible build evidence permits suppression of the targeted warning.
# @param config Configuration record or path for the operation.
# @param python Path of the intended Python interpreter.
# @return Configuration data updated with the verified Paddle build result.
def record_check(config,python):
    """Only check-tools calls this function; preserve other configuration keys."""
    result=test_build(python)
    path=Path(config)
    data=json.loads(path.read_text(encoding='utf-8'))
    data['paddle_thread_check']=result
    fd,tmp=tempfile.mkstemp(dir=path.parent,prefix='.dex-conf-')
    try:
        with os.fdopen(fd,'w',encoding='utf-8') as f:
            json.dump(data,f,ensure_ascii=False,indent=2);f.write('\n')
        os.chmod(tmp,path.stat().st_mode & 0o777)
        os.replace(tmp,path)
    finally:
        if os.path.exists(tmp):os.unlink(tmp)
    print('Paddle CPU threading: '+('PASS' if result['passed'] else 'FAIL' if result.get('status')=='failed' else 'NOT VERIFIED')+
          ' | '+str(result['threads'])+' | version '+result.get('paddle_version','unknown')+
          ' | MKL build information: '+result.get('paddle_mkl','unknown')+' | '+result['paddle_check_detail'])
    return result


## @brief Determine whether the recorded Paddle compatibility result allows suppressing the targeted
#   warning.
# @details Only known-compatible build evidence permits suppression of the targeted warning.
# @param config Configuration record or path for the operation.
# @param python Path of the intended Python interpreter.
# @return Boolean result of the stated condition.
def can_filter(config,python):
    try:
        saved=json.loads(Path(config).read_text(encoding='utf-8')).get('paddle_thread_check',{})
        return (os.environ.get('DEX_LAYOUT_DEVICE','cpu')=='cpu' and saved.get('passed') is True and saved.get('threads')==thread_settings()
                and saved.get('build') is not None and saved['build']==identity(python))
    except (OSError,ValueError,TypeError,AttributeError):
        return False


## @brief Remove only the known Paddle thread warning when compatibility has been established.
# @details Only known-compatible build evidence permits suppression of the targeted warning.
# @param stderr Subprocess diagnostic output to filter selectively.
# @return Subprocess diagnostic text with only the approved warning removed.
def filter_warning(stderr):
    return WARNING.sub('',stderr)
