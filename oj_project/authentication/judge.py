"""Compile and run user submissions with resource limits.

Each submission runs in its own temporary directory, as a separate process
group, with:
  * a clean environment (no SECRET_KEY, GEMINI_API_KEY or other server secrets),
  * CPU-time, memory, file-size and process-count limits (Linux rlimits),
  * a wall-clock timeout that kills the whole process group,
  * capped stdout/stderr size.

This works on any Linux host, including Render, without Docker.
It is not a full sandbox: there is no network or filesystem isolation.
"""

import os
import resource
import shutil
import signal
import subprocess
import tempfile

TIME_LIMIT_SECONDS = 2          # wall-clock limit for running a submission
COMPILE_TIME_LIMIT_SECONDS = 10
MEMORY_LIMIT_BYTES = 256 * 1024 * 1024
JAVA_HEAP = '-Xmx256m'          # the JVM cannot run under RLIMIT_AS, so Java uses a heap cap
FILE_SIZE_LIMIT_BYTES = 10 * 1024 * 1024
MAX_PROCESSES = 64
MAX_OUTPUT_CHARS = 64 * 1024

SOURCE_FILES = {'python': 'main.py', 'cpp': 'main.cpp', 'java': 'Main.java'}


def _clean_env(workdir):
    """Environment for user code: nothing from the server's environment."""
    return {
        'PATH': '/usr/local/bin:/usr/bin:/bin',
        'HOME': workdir,
        'TMPDIR': workdir,
        'LANG': 'C.UTF-8',
        'PYTHONDONTWRITEBYTECODE': '1',
        'PYTHONIOENCODING': 'utf-8',
    }


def _limits(language):
    """Return a function that applies rlimits in the child before exec."""
    def apply():
        cpu = TIME_LIMIT_SECONDS + 1
        resource.setrlimit(resource.RLIMIT_CPU, (cpu, cpu))
        resource.setrlimit(resource.RLIMIT_FSIZE, (FILE_SIZE_LIMIT_BYTES, FILE_SIZE_LIMIT_BYTES))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
        if language != 'java':
            # The JVM reserves large virtual memory and starts many threads,
            # so these two limits are only applied to Python and C++.
            resource.setrlimit(resource.RLIMIT_AS, (MEMORY_LIMIT_BYTES, MEMORY_LIMIT_BYTES))
            resource.setrlimit(resource.RLIMIT_NPROC, (MAX_PROCESSES, MAX_PROCESSES))
    return apply


def _truncate(text):
    if len(text) > MAX_OUTPUT_CHARS:
        return text[:MAX_OUTPUT_CHARS] + '\n... output truncated'
    return text


def _run(cmd, workdir, input_bytes, timeout, preexec_fn):
    """Run cmd in its own process group and kill the whole group on timeout."""
    proc = subprocess.Popen(
        cmd,
        cwd=workdir,
        env=_clean_env(workdir),
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        preexec_fn=preexec_fn,
        start_new_session=True,
    )
    try:
        out, err = proc.communicate(input=input_bytes, timeout=timeout)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        proc.communicate()
        raise
    return proc.returncode, out.decode(errors='replace'), err.decode(errors='replace')


def evaluate_code(code, language, input_data):
    """Return (stdout, stderr). stderr is empty when the run succeeded."""
    if language not in SOURCE_FILES:
        return '', f'Unsupported language: {language}'

    workdir = tempfile.mkdtemp(prefix='oj_')
    try:
        source = os.path.join(workdir, SOURCE_FILES[language])
        with open(source, 'w') as f:
            f.write(code)

        # Compile step (compilers get the clean environment, not the run limits)
        if language == 'cpp':
            compile_cmd = ['g++', '-o', os.path.join(workdir, 'main'), source]
            run_cmd = [os.path.join(workdir, 'main')]
        elif language == 'java':
            compile_cmd = ['javac', source]
            run_cmd = ['java', JAVA_HEAP, '-XX:-UsePerfData', '-cp', workdir, 'Main']
        else:
            compile_cmd = None
            run_cmd = ['python3', source]

        if compile_cmd:
            try:
                code_rc, _, compile_err = _run(
                    compile_cmd, workdir, b'', COMPILE_TIME_LIMIT_SECONDS, None)
            except subprocess.TimeoutExpired:
                return '', 'Compilation Error:\nCompilation timed out'
            if code_rc != 0:
                return '', f'Compilation Error:\n{_truncate(compile_err)}'

        try:
            rc, out, err = _run(
                run_cmd, workdir, input_data.encode(), TIME_LIMIT_SECONDS, _limits(language))
        except subprocess.TimeoutExpired:
            return '', 'Time Limit Exceeded'

        if not err and rc in (-signal.SIGXCPU, -signal.SIGKILL):
            # killed by the CPU-time limit
            err = 'Time Limit Exceeded'
        return _truncate(out), _truncate(err)

    except Exception as e:
        return '', str(e)
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
