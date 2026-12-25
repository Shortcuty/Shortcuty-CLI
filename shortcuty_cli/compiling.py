"""Thin client for Shortcuty's authenticated compiler; no compiler code is bundled."""
import base64
import binascii
import hashlib
import hmac
import json
import os
from pathlib import Path
import plistlib
import posixpath
import re
import stat
import tempfile
import time

import requests

COMPILER_URL = "https://studio.shortcuty.app/api/v1/compiler/compile"
KEY_ENV = "SHORTCUTY_COMPILER_TOKEN"
MAX_BODY = 1024 * 1024
MAX_FILE = 256 * 1024
MAX_ARTIFACT = 2 * 1024 * 1024
MAX_REPLY = 4 * 1024 * 1024
MAX_ACTIONS = 20_000
LARGE_BODY = 8 * 1024 * 1024
LARGE_FILE = 4 * 1024 * 1024
LARGE_ARTIFACT = 12 * 1024 * 1024
LARGE_REPLY = 17 * 1024 * 1024
LARGE_ACTIONS = 100_000
JOBS_URL = "https://studio.shortcuty.app/api/v1/compiler/jobs"
JOB_ID = re.compile(r'[a-f0-9]{32}')
RETRYABLE_JOB_ERRORS = ("connection_error", "rate_limited", "unavailable")
EXTENSIONS = (".shortcuty", ".shortcutscript")
SEGMENT = re.compile(r"[A-Za-z0-9_][A-Za-z0-9_. -]{0,79}")
IMPORT = re.compile(r'\s*import[ \t]+"([^"\\]+)"(?:[ \t]+as[ \t]+[A-Za-z_][A-Za-z0-9_]*)?[ \t]*(?:#[^\n]*)?')


class CompilerError(Exception):
    def __init__(self, message, code="compiler_client_error", diagnostics=None):
        super().__init__(message)
        self.code = code
        self.diagnostics = diagnostics or []


def token_from_env(account_key=None):
    token = (os.environ.get(KEY_ENV) or account_key or "").strip()
    if not token or not re.fullmatch(r"[A-Za-z0-9._~-]{1,512}", token):
        raise CompilerError(f"Set {KEY_ENV} or SHORTCUTY_API_KEY to your Shortcuty account API key.", "key_required")
    return token


def _portable(name):
    if (not isinstance(name, str) or not name or len(name) > 240 or
            not all(SEGMENT.fullmatch(part) and not part.endswith((" ", "."))
                    for part in name.split("/"))):
        raise CompilerError("Use portable relative project paths; imports must stay inside the project.",
                            "invalid_project_path")
    return name


def _input_fd(path, root, flags):
    if os.open not in os.supports_dir_fd or not hasattr(os, "O_NOFOLLOW"):
        # Windows lacks openat; use containment and inode checks around open.
        checked = _project_file(root, path.relative_to(root).as_posix()) if path != root else path
        return os.open(checked, flags)
    directory = os.open(root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parts = path.relative_to(root).parts
        for part in parts[:-1]:
            child = os.open(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=directory)
            os.close(directory)
            directory = child
        return os.open(parts[-1], flags, dir_fd=directory)
    finally:
        os.close(directory)


def _read_text(path, maximum, root=None):
    """Reject links/special files, and enforce the byte limit before UTF-8 decoding."""
    if root is None:
        root = path.absolute().parent.resolve()
        path = root / path.name
    if path.is_symlink():
        raise CompilerError("Symbolic links are not accepted as project inputs.", "invalid_project_path")
    expected = path.stat()
    if not stat.S_ISREG(expected.st_mode):
        raise CompilerError("Project inputs must be regular files.", "invalid_project_path")
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    with os.fdopen(_input_fd(path, root, flags), "rb") as stream:
        opened = os.fstat(stream.fileno())
        if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(expected, opened):
            raise CompilerError("A project input changed while it was being read.", "invalid_project_path")
        raw = stream.read(maximum + 1)
    if len(raw) > maximum:
        raise CompilerError("A project input exceeds the size limit.", "request_too_large")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeError:
        raise CompilerError("Project inputs must be UTF-8 text.", "invalid_project") from None


def _project_file(root, name):
    """Build a contained path, rejecting symlinks even when their target is inside."""
    path = root
    for part in _portable(name).split("/"):
        path = path / part
        if path.is_symlink():
            raise CompilerError("Project imports must not pass through symbolic links.", "invalid_project_path")
    try:
        path.resolve().relative_to(root)
    except (ValueError, RuntimeError):
        raise CompilerError("Project imports must stay inside the project.", "invalid_project_path") from None
    return path


def _imports(source):
    """Recognize complete import statements outside comments and string literals.

    This is dependency discovery only: the server is responsible for syntax and
    semantics. The stack distinguishes ordinary and triple-quoted strings from
    nested interpolation expressions, so source that only *mentions* an import
    cannot cause an unrelated file upload.
    """
    stack = []
    delimiters = {"(": ")", "[": "]", "{": "}"}
    for line in re.split(r"\r\n|\r|\n", source):
        if not stack:
            match = IMPORT.fullmatch(line)
            if match:
                yield match[1]
                continue
        i = 0
        while i < len(line):
            top = stack[-1] if stack else None
            char = line[i]
            if top in ('"', '"""'):
                if line.startswith(top, i):
                    i += len(top)
                    stack.pop()
                    continue
                if line.startswith(r"\(", i):
                    stack.append(")")
                    i += 2
                    continue
                if char == "\\":
                    i += 2
                    continue
            elif char == "#" or line.startswith("//", i):
                break
            elif char == '"':
                quote = '"""' if line.startswith('"""', i) else '"'
                stack.append(quote)
                i += len(quote)
                continue
            elif char in delimiters:
                stack.append(delimiters[char])
            elif top == char:
                stack.pop()
            i += 1


def _register(group, name, contents, seen, count_limit, modules=None, *, maximum=MAX_FILE):
    _portable(name)
    if not isinstance(contents, str):
        raise CompilerError("Project source and asset contents must be UTF-8 text.", "invalid_project")
    if len(group) >= count_limit or len(contents.encode("utf-8")) > maximum:
        raise CompilerError(f"Projects support 32 source files, 16 text assets and {maximum:,} bytes per file.",
                            "request_too_large")
    if name.casefold() in seen:
        raise CompilerError("Project paths must be unique, ignoring case.", "invalid_project")
    if modules is not None:
        suffix = Path(name).suffix
        if suffix not in EXTENSIONS:
            raise CompilerError("Source files must end in .shortcuty or .shortcutscript.", "invalid_project")
        module = name[:-len(suffix)].casefold()
        if module in modules:
            raise CompilerError("Module names must be unique across source extensions.", "invalid_project")
        modules.add(module)
    seen.add(name.casefold())
    group[name] = contents


def _unique_pairs(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("Duplicate object keys")
        result[key] = value
    return result


def _manifest(path, *, file_limit=MAX_FILE, body_limit=MAX_BODY):
    body = json.loads(_read_text(path, body_limit), object_pairs_hook=_unique_pairs)
    project = body.get("project") if isinstance(body, dict) else None
    if not isinstance(project, dict) or not isinstance(project.get("files"), list):
        raise CompilerError("Expected a Shortcuty project with a list of embedded files.", "invalid_project")
    entry_id = project.get("entryFileID")
    if not isinstance(entry_id, str) or not entry_id:
        raise CompilerError("Choose an entry script in the project manifest.", "invalid_project")
    files, assets, seen, modules, entries = {}, {}, set(), set(), []
    for item in project["files"]:
        if not isinstance(item, dict):
            raise CompilerError("Expected a project file object.", "invalid_project")
        kind = item.get("kind")
        if kind not in ("script", "asset"):
            continue
        name = item.get("name")
        if kind == "script":
            _register(files, name, item.get("contents", ""), seen, 32, modules, maximum=file_limit)
            if item.get("id") == entry_id:
                entries.append(name)
        else:
            _register(assets, name, item.get("contents", ""), seen, 16, maximum=file_limit)
    if len(entries) != 1:
        raise CompilerError("Choose one entry script in the project manifest.", "invalid_project")
    return entries[0], files, assets, {path.resolve()}


def _file_project(path, *, file_limit=MAX_FILE):
    root = path.absolute().parent.resolve()
    entry = _portable(path.name)
    files, seen, modules, inputs = {}, set(), set(), set()
    pending = [entry]
    while pending:
        name = pending.pop()
        if name in files:
            continue
        source_file = _project_file(root, name)
        contents = _read_text(source_file, file_limit, root=root)
        _register(files, name, contents, seen, 32, modules, maximum=file_limit)
        inputs.add(source_file.resolve())
        for raw_import in dict.fromkeys(_imports(contents)):
            if raw_import.startswith("/"):
                raise CompilerError("Project imports must be relative.", "invalid_project_path")
            reference = posixpath.normpath(posixpath.join(posixpath.dirname(name), raw_import))
            _portable(reference)
            # Compiler module references are keyed by stem, including when the
            # statement spells out one of the two interchangeable extensions.
            suffix = Path(reference).suffix
            stem = reference[:-len(suffix)] if suffix in EXTENSIONS else reference
            candidates = [stem + ext for ext in EXTENSIONS]
            matches = [candidate for candidate in candidates if _project_file(root, candidate).is_file()]
            if len(matches) > 1:
                raise CompilerError("An import matches more than one project file.", "invalid_project")
            if matches and matches[0] not in files:
                pending.append(matches[0])
            # A missing module is diagnosed by the compiler with its source range.
    return entry, files, {}, inputs


def project_request(path, mode, *, large=False):
    file_limit, body_limit = (LARGE_FILE,LARGE_BODY) if large else (MAX_FILE,MAX_BODY)
    try:
        path = Path(path)
        if path.is_symlink():
            raise CompilerError("Symbolic links are not accepted as project inputs.", "invalid_project_path")
        if path.is_dir():
            path = path / "Shortcuty.shortcutyproj"
        if path.suffix == ".shortcutyproj":
            entry, files, assets, inputs = _manifest(path, file_limit=file_limit, body_limit=body_limit)
        elif path.suffix in EXTENSIONS:
            entry, files, assets, inputs = _file_project(path, file_limit=file_limit)
        else:
            raise CompilerError("Pass a .shortcuty, .shortcutscript, .shortcutyproj, or project folder.",
                                "invalid_project")
        body = {"entry": entry, "files": files, "mode": mode}
        if assets:
            body["assets"] = assets
        raw = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (OSError, RuntimeError):
        raise CompilerError("Could not read the project or an imported file.", "invalid_project") from None
    except (ValueError, RecursionError):
        raise CompilerError("The project manifest or source text is not valid UTF-8 project data.",
                            "invalid_project") from None
    if len(raw) > body_limit:
        raise CompilerError("The compiler request exceeds the size limit.", "request_too_large")
    return entry, raw, inputs


def _text(value, token, limit):
    if not isinstance(value, str):
        return ""
    if token:
        value = value.replace(token, "[redacted]")
    # A compiler diagnostic can include submitted text. Do not let it emit
    # terminal controls, formatting commands, or forged line breaks.
    return "".join(char if char.isprintable() else " " for char in value[:limit])


def _position(span, token):
    if not isinstance(span, dict):
        return {}
    clean = {"file": _text(span.get("file"), token, 240)}
    for key in ("start", "end"):
        loc = span.get(key)
        if not isinstance(loc, dict):
            loc = {"line": span.get(key + "_line"), "column": span.get(key + "_column")}
        clean[key] = {k: v for k, v in loc.items() if k in ("line", "column") and type(v) is int
                      and 1 <= v <= MAX_FILE}
    return clean


def _diagnostics(body, token):
    diagnostics = body.get("diagnostics", [])
    if not isinstance(diagnostics, list):
        return []
    result = []
    for item in diagnostics[:100]:
        if not isinstance(item, dict) or not isinstance(item.get("message"), str):
            continue
        related = item.get("related")
        result.append({
            "code": _text(item.get("code"), token, 40),
            "severity": _text(item.get("severity"), token, 20) or "error",
            "message": _text(item["message"], token, 2000),
            "range": _position(item.get("range"), token),
            "related": ([{"message": _text(note.get("message"), token, 500),
                          "range": _position(note.get("range"), token)}
                         for note in related[:12] if isinstance(note, dict)]
                        if isinstance(related, list) else []),
        })
    return result


def _bounded_json(response, maximum=MAX_REPLY):
    body = bytearray()
    for chunk in response.iter_content(65536):
        if len(body) + len(chunk) > maximum:
            raise CompilerError("The compiler returned an oversized response.", "invalid_response")
        body.extend(chunk)
    try:
        value = json.loads(body, object_pairs_hook=_unique_pairs)
    except (ValueError, RecursionError):
        raise CompilerError("The compiler returned an invalid response.", "invalid_response") from None
    if not isinstance(value, dict):
        raise CompilerError("The compiler returned an invalid response.", "invalid_response")
    return value


def request_compile(raw, key, mode, timeout=60):
    """Use only the fixed HTTPS endpoint; never send bearer auth to a redirect."""
    try:
        with requests.Session() as session:
            session.trust_env = False  # No .netrc auth override or inherited proxy.
            with session.post(COMPILER_URL, data=raw, headers={
                "Authorization": "Bearer " + key,
                "Content-Type": "application/json",
                "Accept": "application/json",
                "Accept-Encoding": "identity",
            }, timeout=(10, timeout), allow_redirects=False, stream=True) as response:
                status = response.status_code
                if status == 401:
                    raise CompilerError("Shortcuty refused the compiler API key. Check your Shortcuty account API key.", "unauthorized")
                if status == 403:
                    raise CompilerError("This API key does not have compiler access.", "forbidden")
                if status == 413:
                    raise CompilerError("The compiler request exceeds the server's size limit.", "request_too_large")
                if status == 429:
                    delay = response.headers.get("Retry-After", "")
                    hint = f" Try again in {int(delay)} seconds." if re.fullmatch(r"[0-9]{1,6}", delay) else " Try again later."
                    raise CompilerError("Compiler rate limit reached." + hint, "rate_limited")
                if status in (502, 503, 504):
                    raise CompilerError("Shortcuty compiler is temporarily unavailable. Try again later.", "unavailable")
                if status not in (200, 400, 422):
                    raise CompilerError(f"Shortcuty returned an unexpected status (HTTP {status}).",
                                        "http_error")
                body = _bounded_json(response)
    except requests.Timeout:
        raise CompilerError("The Shortcuty compiler timed out. Try again.", "timeout") from None
    except requests.RequestException:
        raise CompilerError("Could not reach the Shortcuty compiler. Check your internet connection.", "connection_error") from None
    return _decode_compile(status,body,key,mode)


def _decode_compile(status,body,key,mode,*, large=False):
    diagnostics = _diagnostics(body, key)
    if status != 200:
        message = "The compiler could not build this project." if status == 422 else "The compiler rejected this project."
        code = body.get("code")
        if not isinstance(code, str) or not re.fullmatch(r"[a-z0-9_]{1,40}", code) or key in code:
            code = "compile_failed" if status == 422 else "invalid_request"
        raise CompilerError(message, code, diagnostics)
    count = body.get("action_count")
    if body.get("ok") is not True or type(count) is not int or not 0 <= count <= (LARGE_ACTIONS if large else MAX_ACTIONS):
        raise CompilerError("The compiler returned an invalid result.", "invalid_response")
    metadata = {"ok": True, "compiler_version": _text(body.get("compiler_version"), key, 80),
                "action_count": count, "diagnostics": diagnostics}
    if mode == "check":
        if "artifact" in body:
            raise CompilerError("The compiler returned an unexpected build file for a check.", "invalid_response")
        return metadata, None
    artifact = body.get("artifact")
    if (not isinstance(artifact, dict) or artifact.get("format") != "bplist" or
            artifact.get("signed") is not False or not isinstance(artifact.get("content_base64"), str)):
        raise CompilerError("The compiler did not return an unsigned Shortcuts file.", "invalid_response")
    try:
        data = base64.b64decode(artifact["content_base64"], validate=True)
        if len(data) > (LARGE_ARTIFACT if large else MAX_ARTIFACT) or not data.startswith(b"bplist00"):
            raise ValueError
        sha256 = hashlib.sha256(data).hexdigest()
        expected = artifact.get("sha256")
        if ((large or "sha256" in artifact) and (not isinstance(expected, str) or
                not re.fullmatch("[a-f0-9]{64}", expected) or not hmac.compare_digest(expected, sha256))):
            raise ValueError
        workflow = plistlib.loads(data)
        if not isinstance(workflow, dict) or not isinstance(workflow.get("WFWorkflowActions"), list) or len(workflow["WFWorkflowActions"]) != count:
            raise ValueError
    except (ValueError, TypeError, OverflowError, RecursionError, binascii.Error, plistlib.InvalidFileException):
        raise CompilerError("The compiler returned an invalid or corrupted Shortcuts file.", "invalid_artifact") from None
    metadata["sha256"] = sha256
    return metadata, data


def _job_request(method, key, job_id=None, *, data=None, result=False, timeout=30):
    suffix=''
    if job_id is not None:
        if not JOB_ID.fullmatch(job_id):
            raise CompilerError("Enter a valid compiler job ID.","invalid_job")
        suffix="/"+job_id+("/result" if result else "")
    headers={"Authorization":"Bearer "+key,"Accept":"application/json","Accept-Encoding":"identity"}
    if data is not None:
        headers["Content-Type"]="application/json"
    try:
        with requests.Session() as session:
            session.trust_env=False
            with session.request(method,JOBS_URL+suffix,data=data,headers=headers,
                                 timeout=(10,min(60,timeout)),allow_redirects=False,stream=True) as response:
                status=response.status_code
                errors={401:("unauthorized","Shortcuty refused the compiler API key."),
                        403:("forbidden","This API key does not have compiler access."),
                        404:("job_not_found","The large compiler job or endpoint is unavailable."),
                        413:("request_too_large","The project exceeds the large compiler request limit."),
                        429:("rate_limited","The large compiler is busy. Try again shortly."),
                        500:("unavailable","The large compiler is temporarily unavailable."),
                        502:("unavailable","The large compiler is temporarily unavailable."),
                        503:("unavailable","The large compiler is temporarily unavailable."),
                        504:("unavailable","The large compiler is temporarily unavailable.")}
                if status in errors:
                    code,message=errors[status]
                    raise CompilerError(message,code)
                if status not in (200,202,400,409,422):
                    raise CompilerError(f"Shortcuty returned HTTP {status}.","http_error")
                return status,_bounded_json(response,LARGE_REPLY if result else 65536)
    except requests.RequestException:
        raise CompilerError("Could not reach the large compiler.","connection_error") from None


def submit_large_compile(raw,key,timeout):
    status,body=_job_request("POST",key,data=raw,timeout=timeout)
    job_id=body.get("id")
    if status!=202 or body.get("ok") is not True or not isinstance(job_id,str) or not JOB_ID.fullmatch(job_id):
        raise CompilerError("The large compiler did not accept this project.","invalid_job")
    return job_id


def cancel_large_compile(job_id,key,timeout):
    status,body=_job_request("DELETE",key,job_id,timeout=timeout)
    state=body.get("status")
    if status!=200 or body.get("id")!=job_id or state not in ("cancelling","cancelled","complete","failed"):
        raise CompilerError("Could not cancel this compiler job.","invalid_job")
    return {"id":job_id,"status":state}


def wait_large_compile(job_id,key,timeout,mode=None):
    errors=0
    while True:
        try:
            status,body=_job_request("GET",key,job_id,timeout=timeout)
            if status!=200 or body.get("id")!=job_id:
                raise CompilerError("The compiler returned an invalid job status.","invalid_response")
            errors=0
        except CompilerError as error:
            if error.code not in RETRYABLE_JOB_ERRORS or errors>=3:
                raise
            errors+=1
            time.sleep(3*errors)
            continue
        state=body.get("status")
        if state in ("complete","failed"):
            # Completed results can be fetched again using the same job ID.
            # Retry only the transfer, never compilation or result validation.
            for attempt in range(4):
                try:
                    response,result=_job_request("GET",key,job_id,result=True,timeout=timeout)
                    break
                except CompilerError as error:
                    if error.code not in RETRYABLE_JOB_ERRORS or attempt == 3:
                        raise
                    time.sleep(3 * (attempt + 1))
            if mode is None:
                mode="compile" if "artifact" in result else "check"
            return _decode_compile(response,result,key,mode,large=True)
        if state=="cancelled":
            raise CompilerError("The compiler job was cancelled.","cancelled")
        if state not in ("queued","running","cancelling"):
            raise CompilerError("The compiler returned an invalid job status.","invalid_response")
        time.sleep(3)


def output_path(output, entry, inputs, force):
    dest = Path(output) if output is not None else Path(Path(entry).stem + ".shortcut")
    try:
        if (dest.is_symlink() or dest.resolve() in inputs or
                dest.suffix.lower() != ".shortcut" or dest.is_dir()):
            raise CompilerError("Choose a .shortcut output that is not an input file or a symbolic link.",
                                "invalid_output")
        if dest.exists() and not force:
            raise CompilerError("The output already exists. Use --force to replace it.", "output_exists")
        if not dest.parent.is_dir():
            raise CompilerError("The output directory does not exist.", "invalid_output")
    except (OSError, RuntimeError):
        raise CompilerError("Could not resolve the output path.", "invalid_output") from None
    return dest


def write_artifact(dest, data, force):
    temp = None
    try:
        with tempfile.NamedTemporaryFile(dir=str(dest.parent), prefix=".shortcuty-", delete=False) as stream:
            temp = Path(stream.name)
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        if force:
            os.replace(temp, dest)
        else:
            # Link the complete file into place without ever overwriting a file
            # created between validation and writing.
            os.link(temp, dest)
    except FileExistsError:
        raise CompilerError("The output already exists. Use --force to replace it.", "output_exists") from None
    except OSError:
        raise CompilerError("Could not write the compiled shortcut.", "output_error") from None
    finally:
        if temp is not None:
            try:
                temp.unlink()
            except OSError:
                pass
