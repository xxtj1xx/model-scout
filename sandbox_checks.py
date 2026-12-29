"""Bounded checks on a private copy of eligible source files. No shell or host fallback."""
import os
from pathlib import Path
import re
import selectors
import shutil
import subprocess
import tempfile
import time

import project_files as files
import work_store as store

PY_TESTS = """import os, sys, unittest
sys.path.insert(0, '/workspace')
suite = unittest.TestLoader().discover('.')
if os.path.isdir('tests') and not os.path.isfile('tests/__init__.py'):
    suite.addTests(unittest.TestLoader().discover('tests', top_level_dir='tests'))
if not suite.countTestCases():
    sys.exit('No Python tests discovered')
result = unittest.TextTestRunner(verbosity=2).run(suite)
print('SCOUT_TESTS', result.testsRun, len(result.skipped), len(result.errors), len(result.failures), flush=True)
sys.exit(0 if result.wasSuccessful() and result.testsRun > len(result.skipped) else 1)
"""
PY_COMPILE = """import pathlib,sys
paths = sorted(pathlib.Path('.').rglob('*.py'))
if not paths:
    sys.exit('No Python source files')
for p in paths:
    compile(p.read_bytes(), str(p), 'exec')
print(len(paths), 'Python files compiled')
"""
CHECKS = ("Python tests","Python syntax","Node tests","QML lint")
OUTPUT_LIMIT=40*1024


class EmptySuite(ValueError):
    pass


def _cmd(check, snapshot):
    if check=="Python tests":
        return ["/usr/bin/python3","-I","-B","-c",PY_TESTS]
    if check=="Python syntax":
        return ["/usr/bin/python3","-I","-B","-c",PY_COMPILE]
    if check=="Node tests":
        tests=[p for p in sorted(snapshot.rglob("*.js")) if p.name.endswith((".test.js",".spec.js"))]
        if not tests:
            raise EmptySuite("No .test.js or .spec.js files")
        # Each suite already runs in a fresh sandbox. Count tests, not child
        # processes that exited successfully without running an assertion.
        return ["/usr/bin/node","--test","--test-isolation=none","--test-reporter=tap",
                *["./"+str(p.relative_to(snapshot)) for p in tests]]
    if check=="QML lint":
        paths=sorted(snapshot.rglob("*.qml"))
        if not paths:
            raise EmptySuite("No QML files")
        return ["/usr/lib/qt6/bin/qmllint",*["./"+str(p.relative_to(snapshot)) for p in paths]]
    raise ValueError("Choose a supported check")


def snapshot(project, root, replacements=None):
    stamps,head,_,_=files.scan(project)
    replacements=replacements or {}
    if set(replacements)-stamps.keys():
        raise ValueError("Selection contains unavailable files")
    for rel,stamp in stamps.items():
        path=root/rel
        path.parent.mkdir(parents=True,exist_ok=True,mode=0o700)
        raw,_=files.read(project,rel,stamp)
        if rel in replacements:
            patch=replacements[rel]
            if files.digest(raw)!=patch["beforeDigest"]:
                raise ValueError("Source changed · review a fresh proposal")
            raw=patch["after"].encode()
        path.write_bytes(raw)
    return generation(stamps,head)


def generation(stamps,head):
    return files.digest(repr((sorted(stamps.items()),head)).encode())


def _outcome(check, code, output, error):
    """A clean process exit is insufficient evidence of executed tests."""
    if error or code<0 or output.startswith(("bwrap:", "prlimit:")):
        return "blocked", None
    if output.startswith(("No Python tests discovered", "No Python source files")):
        return "skipped", 0
    if check=="Python tests":
        marker=re.search(r"(?:^|\n)SCOUT_TESTS (\d+) (\d+) (\d+) (\d+)\s*\Z",output)
        if not marker:
            return "blocked", None
        total,skipped,errors,failures=map(int,marker.groups())
        executed=total-skipped
        if errors:
            return "blocked", executed
        if executed<=0:
            return "skipped", 0
        return ("failed" if failures or code else "passed"), executed
    if check=="Node tests":
        fields=dict(re.findall(r"^# (pass|fail|cancelled) (\d+)$",output,re.M))
        if len(fields)!=3 or int(fields["cancelled"]):
            return "blocked", None
        executed=int(fields["pass"])+int(fields["fail"])
        if not executed:
            return "skipped", 0
        return ("failed" if code or int(fields["fail"]) else "passed"), executed
    return ("failed" if code else "passed"), None


def _check(snapshot_dir, check, timeout):
    bwrap=shutil.which("bwrap")
    limit=shutil.which("prlimit")
    if not bwrap or not limit:
        raise ValueError("Install Bubblewrap and prlimit to run isolated checks")
    tool=_cmd(check,snapshot_dir)
    if not Path(tool[0]).is_file():
        raise ValueError("Check tool is unavailable on this host")
    # RLIMIT_NPROC counts all threads for the caller UID. Install limits after
    # bwrap has created its user namespace, not in the desktop session.
    cmd=[bwrap,"--unshare-all","--new-session","--die-with-parent","--cap-drop","ALL",
         "--clearenv","--setenv","PATH","/usr/bin:/bin","--setenv","HOME","/tmp/home",
         "--setenv","LANG","C.UTF-8","--setenv","PYTHONDONTWRITEBYTECODE","1",
         "--ro-bind","/usr","/usr","--symlink","usr/bin","/bin","--symlink","usr/lib","/lib",
         "--symlink","usr/lib64","/lib64","--ro-bind-try","/etc/ld.so.cache","/etc/ld.so.cache",
         "--dev","/dev","--proc","/proc","--size",str(64*1024**2),"--tmpfs","/tmp","--dir","/tmp/home",
         "--ro-bind",str(snapshot_dir),"/workspace","--chdir","/workspace",
         limit,"--cpu=40","--as=2147483648","--fsize=8388608","--nproc=128","--nofile=256",
         "--core=0","--",*tool]
    start=time.monotonic()
    data=bytearray()
    error=""
    with subprocess.Popen(cmd,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,
                          env={"PATH":"/usr/bin:/bin","LANG":"C.UTF-8"},
                          start_new_session=True) as proc, selectors.DefaultSelector() as selector:
        selector.register(proc.stdout,selectors.EVENT_READ)
        try:
            while time.monotonic()-start<timeout:
                if not selector.select(.2):
                    continue
                part=os.read(proc.stdout.fileno(),8192)
                if not part:
                    break
                data.extend(part)
                if len(data)>OUTPUT_LIMIT:
                    error="Check exceeded output budget"
                    break
            else:
                error="Check timed out"
            if error:
                proc.kill()
            try:
                code=proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                proc.kill()
                code=proc.wait()
                error="Check timed out"
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    output=data[:OUTPUT_LIMIT].decode(errors="replace")
    outcome,executed=_outcome(check,code,output,error)
    if check=="Python tests" and executed is not None:
        output=output.rsplit("SCOUT_TESTS ",1)[0]
    if outcome=="blocked" and not (error or output.strip()):
        error="No test report returned"
    return dict(check=check,outcome=outcome,passed=outcome=="passed",executed=executed,
                exitCode=code,seconds=round(time.monotonic()-start,3),
                output=(output+"\n"+error).strip())


def run(project, check="Python tests", replacements=None, timeout=45):
    if check not in CHECKS:
        raise ValueError("Unsupported check")
    with tempfile.TemporaryDirectory(prefix="scout-review-") as tmp:
        revision=snapshot(project,Path(tmp),replacements)
        try:
            result=_check(Path(tmp),check,store.number(timeout,1,90))
        except EmptySuite as exc:
            result=dict(passed=False,outcome="skipped",output=str(exc),executed=0,exitCode=None)
        except (OSError, ValueError) as exc:
            result=dict(passed=False, outcome="blocked", output=str(exc), exitCode=None)
        result.setdefault("outcome","passed" if result["passed"] else "failed")
        result["check"]=check
        return dict(result,generation=revision)
