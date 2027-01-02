"""Inventory dependencies by environment; offer one confirmed repair."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
from toolchain import (ROOT,SYSTEM_PYTHON,MATH_PYTHON,V4_FILES,V4_REVISION,OS_TOOLS,MATH_PACKAGES,LEGACY_PACKAGES,
                       LAYOUT_PACKAGES,OLLAMA_MODEL,run,checked,digest_ok,python_packages,
                       install_packages,setup_layout)
from layout_detector import installation


## @brief Run a dependency version command and decode its response for check-tools.
# @details Keep checks and installation repair separate from ordinary extraction.
# @param name Name or identifier used for the requested lookup.
# @param flag Specific mask or version argument to inspect.
# @return Tuple of the computed values in the order established by the implementation.
def command_version(name,flag):
    if not shutil.which(name):
        return False,'not installed'
    try:
        result=run([name,flag],timeout=15)
        lines=(result.stdout+'\n'+result.stderr).strip().splitlines()
        return result.returncode==0,lines[0] if lines else 'version unavailable'
    except (OSError,subprocess.TimeoutExpired) as exc:
        return False,str(exc)


## @brief Return one row schema: category, component, required, available, detail, repair.
# @details Keep checks and installation repair separate from ordinary extraction.
# @param languages Configured OCR language selection.
# @return Dependency specification records to be checked by the installer.
def inventory(languages):
    """Return one row schema: category, component, required, available, detail, repair."""
    rows=[]
    ## @brief Append a dependency check result and optional repair action to the inventory.
    # @details Keep checks and installation repair separate from ordinary extraction.
    # @param category Dependency group or semantic category used for display.
    # @param name Name or identifier used for the requested lookup.
    # @param required Whether this dependency is essential rather than optional.
    # @param ok Whether the current check succeeded.
    # @param detail Measured version or diagnostic text for the dependency check.
    # @param repair Optional callable or command to repair the missing dependency.
    # @return None; effects are applied to the explicitly provided state or destination.
    def add(category,name,required,ok,detail,repair=None):
        rows.append((category,name,required,ok,str(detail).replace('\n',' ')[:140],repair))
    for name,(package,flag) in OS_TOOLS.items():
        ok,detail=command_version(str(SYSTEM_PYTHON) if name=='python3' else name,flag)
        add(1,name,True,ok,detail,('apt',package))
    try:
        result=run([SYSTEM_PYTHON,'-E','-s','-c','import ensurepip; print(ensurepip.version())'])
        add(1,'python3-venv',True,result.returncode==0,result.stdout.strip() or result.stderr.strip(),('apt','python3-venv'))
    except (OSError,subprocess.TimeoutExpired):
        add(1,'python3-venv',True,False,'unavailable',('apt','python3-venv'))
    try:
        result=run(['tesseract','--list-langs'])
        installed=set(result.stdout.splitlines()[1:])
    except (OSError,subprocess.TimeoutExpired):
        installed=set()
    for lang in languages.split('+'):
        add(1,'Tesseract '+lang,True,lang in installed,'installed' if lang in installed else 'language data missing',('apt','tesseract-ocr-'+lang))
    ok,detail=command_version('ccache','--version')
    add(2,'ccache',False,ok,detail,('apt','ccache'))
    math=MATH_PYTHON
    add(3,'.math_venv Python',True,math.is_file(),str(math),('math',None))
    for n,(ok,detail) in python_packages(math,MATH_PACKAGES).items():
        add(3,n,True,ok,detail,('math',None))
    for n,(ok,detail) in python_packages(math,LEGACY_PACKAGES).items():
        # Historical diagnostic tools are no longer called by production
        # DEX. They are reported but not installed merely to satisfy a probe.
        add(3,n+' (legacy)',False,ok,detail if ok else 'not needed by current DEX; '+detail)
    python,model=installation()
    add(4,'layout Python',True,python.is_file(),str(python),('layout',None))
    for n,(ok,detail) in python_packages(python,LAYOUT_PACKAGES).items():
        add(4,n,True,ok,detail,('layout',None))
    for n in V4_FILES:
        ok=digest_ok(model,n)
        if not ok:
            ok=digest_ok(ROOT/'models/V4',n) and model==ROOT/'models/V4'
        add(4,'V4 '+n,True,ok,('SHA-256 verified · ' if ok else 'missing or invalid · ')+V4_REVISION,('layout',None))
    ok,detail=command_version('ollama','--version')
    add(5,'Ollama',True,ok,detail,('ollama',None))
    try:
        result=run(['ollama','list'],timeout=10)
        model_row=next((r for r in result.stdout.splitlines()[1:] if r.split() and
                        r.split()[0] in (OLLAMA_MODEL,OLLAMA_MODEL+':latest')),None)
        add(5,OLLAMA_MODEL,True,bool(model_row),model_row.strip() if model_row else
            (result.stderr.strip() or 'model missing'),('model',None))
    except (OSError,subprocess.TimeoutExpired) as exc:
        add(5,OLLAMA_MODEL,True,False,str(exc),('model',None))
    return rows


## @brief Print the grouped dependency inventory, keeping required and optional checks distinct.
# @details Keep checks and installation repair separate from ordinary extraction.
# @param rows Ordered physical rows, preserving the caller's grouping and order.
# @param available Available processor capacity or local candidate set as established by the caller.
# @return None; effects are applied to the explicitly provided state or destination.
def render(rows, available):
    names = {
        1: 'Required operating system tools',
        2: 'Optional operating system tools',
        3: 'Mathematical recognition (.math_venv)',
        4: 'Layout recognition (.layout_venv)',
        5: 'Ollama and models'
    }
    print(f'{" ":1} {"No.":>4}  {"Component":27} '
          f'{"Need":8} Installed version / status')
    print('-' * 112)
    previous = None
    for i, (category, name, required, ok, detail, repair) in enumerate(rows, 1):
        if category != previous:
            print(f'\n{names[category]}')
            previous = category
        print(f'{" " if ok else "*"} {i:4}  {name:27} '
              f'{"required" if required else "optional":8} {detail}')
    print(f'\nAvailable logical CPUs: {available}')


## @brief Check installations against the project tool specification, offer repair and persist the Paddle
#   test result.
# @details Keep checks and installation repair separate from ordinary extraction.
# @param available Available processor capacity or local candidate set as established by the caller.
# @param languages Configured OCR language selection.
# @param config Configuration record or path for the operation.
# @return Command exit status; nonzero when required tooling remains unavailable.
def check_tools(available,languages='eng',config=None):
    rows=inventory(languages);render(rows,available)
    repairs={r[-1] for r in rows if not r[3] and r[-1]}
    if repairs:
        try:
            consent=input('Install all missing dependencies (including optional ones)? [y/N]: ').strip().lower() in ('y','yes')
        except (EOFError,KeyboardInterrupt):
            consent=False
        if consent:
            try:
                apt=sorted(p for kind,p in repairs if kind=='apt')
                if apt:
                    prefix=[] if os.geteuid()==0 else ['sudo']
                    checked([*prefix,'apt-get','update'])
                    checked([*prefix,'apt-get','install','-y',*apt])
                if ('math',None) in repairs:
                    install_packages(MATH_PYTHON,MATH_PACKAGES)
                if ('layout',None) in repairs:
                    setup_layout()
                if ('ollama',None) in repairs and not shutil.which('ollama'):
                    with tempfile.TemporaryDirectory() as tmp:
                        script=Path(tmp)/'install.sh'
                        checked(['curl','--fail','--location','https://ollama.com/install.sh','--output',script])
                        checked(['sh',script])
                if ('model',None) in repairs:
                    checked(['ollama','pull',OLLAMA_MODEL])
            except (OSError,ValueError,subprocess.CalledProcessError) as exc:
                print(f'Installation incomplete: {exc}')
            rows=inventory(languages);render(rows,available)
    compatible=True
    if config is not None:
        from paddle_threads import record_check
        compatible=record_check(config,installation()[0])['passed']
    return int(not compatible or any(r[2] and not r[3] for r in rows))
