"""Windows Recycle Bin delete through the app's own sink.

Proposal 0040, section 4.3 as amended 2026-12-25: on Windows
the app makes the IFileOperation call itself through pywin32,
never send2trash, whose progress sink only returns an error
code from PreDeleteItem — pywin32's gateway discards that
return value, so the veto does not stop Windows deleting a
file permanently where it cannot recycle. This sink records
the veto and then raises, which pywin32 turns into a failure
code for Windows. What is reported afterwards is decided from
recorded evidence (the outcome table below), never from "no
error came back" alone.

Tk-free and importable on any platform: pywin32 is imported
lazily inside the Windows call, so the outcome logic is
unit-tested on Linux with a stubbed operation.
"""

from __future__ import annotations

import dataclasses
import importlib
import os

# TRANSFER_SOURCE_FLAGS value Windows hands to PreDeleteItem
# when the item can go to the Recycle Bin; without it the
# delete would be permanent. shellcon may define it as
# TSF_DELETE_RECYCLE_IF_POSSIBLE; the literal is the fallback.
_TSF_DELETE_RECYCLE_IF_POSSIBLE = 0x80

# IFileOperation flags (Proposal 0040, section 4.3): the set
# send2trash uses. shellcon does not define the last two, so
# they are literals: FOFX_RECYCLEONDELETE and
# FOFX_ADDUNDORECORD.
_FOFX_RECYCLEONDELETE = 0x00080000
_FOFX_ADDUNDORECORD = 0x20000000

# E_ABORT as a signed HRESULT, the failure code the veto
# raises through pywin32.
_E_ABORT = -2147467260

_SINK_METHODS = [
    "StartOperations", "FinishOperations",
    "PreRenameItem", "PostRenameItem",
    "PreMoveItem", "PostMoveItem",
    "PreCopyItem", "PostCopyItem",
    "PreDeleteItem", "PostDeleteItem",
    "PreNewItem", "PostNewItem",
    "UpdateProgress", "ResetTimer", "PauseTimer",
    "ResumeTimer",
]


class RecycleUnavailable(Exception):
    """pywin32 could not load, so Delete cannot run."""


@dataclasses.dataclass(frozen=True)
class RecycleResult:
    """One Windows delete attempt, outcome and evidence.

    outcome:       "recycled", "refused",
                   "permanently-deleted", "no-confirmed-result",
                   or "failed" (Proposal 0040, section 4.3)
    vetoed:        the sink refused a permanent delete
    hr_delete:     PostDeleteItem's hrDelete, None when it
                   was never called
    recycled_item: PostDeleteItem supplied a Recycle Bin item
    aborted:       GetAnyOperationsAborted, None when unknown
    exists:        the file is still there, None when that
                   could not be told
    """

    outcome: str
    vetoed: bool
    hr_delete: int | None
    recycled_item: bool
    aborted: bool | None
    exists: bool | None


def classify_outcome(vetoed, hr_delete, recycled_item, aborted,
                     exists):
    """The section 4.3 outcome table, in its stated order.

    Recycled and permanently deleted each need every piece of
    evidence to agree; a missing recycled item alone never
    means permanent deletion, and unknown existence can never
    support a file-gone row.
    """
    delete_succeeded = hr_delete is not None and hr_delete >= 0
    if (delete_succeeded and recycled_item
            and aborted is False and not vetoed
            and exists is False):
        return "recycled"
    if vetoed and exists is True:
        return "refused"
    if (delete_succeeded and not recycled_item
            and aborted is False and not vetoed
            and exists is False):
        return "permanently-deleted"
    if exists is False:
        return "no-confirmed-result"
    return "failed"


def delete_outcome_message(outcome, filename, exists):
    """The section 4.4 wording for one delete outcome."""
    if outcome == "recycled":
        return f"Sent {filename} to the Recycle Bin."
    if outcome == "refused":
        return ("Windows cannot recycle files from this "
                f"location, so {filename} was not deleted.")
    if outcome == "permanently-deleted":
        return (f"{filename} was deleted permanently — "
                "Windows did not put it in the Recycle Bin.")
    if outcome == "no-confirmed-result":
        return (f"{filename} is no longer there, and Windows "
                "did not confirm it reached the Recycle Bin.")
    if exists is True:
        return f"Could not delete {filename}. It is still there."
    if exists is False:
        return (f"Could not delete {filename}. It is no "
                "longer there.")
    return (f"Could not delete {filename}. Whether it is "
            "still there could not be told.")


class _RecycleSink:
    """IFileOperationProgressSink recording the delete evidence.

    An exception raised inside a callback does not travel back
    to the Python caller: pywin32 logs it and turns it into a
    failure code for Windows. So the veto is recorded first,
    then raised; the caller reads the record afterwards.
    """

    def __init__(self, veto=True, make_veto_error=None):
        self._veto = veto
        self._make_veto_error = make_veto_error
        self.vetoed = False
        self.hr_delete = None
        self.recycled_item = False
        self.post_called = False

    def PreDeleteItem(self, flags, item=None):
        if self._veto and not (
                flags & _TSF_DELETE_RECYCLE_IF_POSSIBLE):
            self.vetoed = True
            if self._make_veto_error is not None:
                raise self._make_veto_error()
            raise RuntimeError(
                "Windows cannot recycle this file; refusing "
                "a permanent delete.")

    def PostDeleteItem(self, flags, item, hr_delete,
                       newly_created):
        self.post_called = True
        self.hr_delete = hr_delete
        self.recycled_item = newly_created is not None

    # The rest of the interface: nothing to record, but every
    # method must exist for the COM gateway.
    def StartOperations(self):
        pass

    def FinishOperations(self, hr_result):
        pass

    def PreRenameItem(self, flags, item, new_name):
        pass

    def PostRenameItem(self, flags, item, new_name, hr_rename,
                       newly_created):
        pass

    def PreMoveItem(self, flags, item, destination, new_name):
        pass

    def PostMoveItem(self, flags, item, destination, new_name,
                     hr_move, newly_created):
        pass

    def PreCopyItem(self, flags, item, destination, new_name):
        pass

    def PostCopyItem(self, flags, item, destination, new_name,
                     hr_copy, newly_created):
        pass

    def PreNewItem(self, flags, destination, new_name):
        pass

    def PostNewItem(self, flags, destination, new_name,
                    hr_new, newly_created):
        pass

    def UpdateProgress(self, work_total, work_so_far):
        pass

    def ResetTimer(self):
        pass

    def PauseTimer(self):
        pass

    def ResumeTimer(self):
        pass


def recycle_delete(path, _veto=True, _operation=None):
    """Delete one file on Windows, reporting from evidence.

    _veto=False is the test-only permissive-sink seam (the
    section 6 Windows pin's control run); _operation replaces
    the native call in unit tests. A pywin32 error from any
    step is caught here so it cannot escape as a traceback:
    the evidence table still decides the outcome. Raises
    RecycleUnavailable only when pywin32 cannot load.
    """
    sink = _RecycleSink(veto=_veto)
    operation = _operation or _windows_operation
    aborted = None
    try:
        aborted = operation(sink, path)
    except RecycleUnavailable:
        raise
    except Exception:
        # PerformOperations raising, or an error before it was
        # attempted: the table decides from what was recorded
        # and whether the file is still there.
        aborted = None
    exists = _file_exists(path)
    outcome = classify_outcome(
        sink.vetoed, sink.hr_delete, sink.recycled_item,
        aborted, exists)
    return RecycleResult(
        outcome=outcome, vetoed=sink.vetoed,
        hr_delete=sink.hr_delete,
        recycled_item=sink.recycled_item,
        aborted=aborted, exists=exists)


def _file_exists(path):
    """True/False, or None when existence could not be told."""
    try:
        os.lstat(path)
    except FileNotFoundError:
        return False
    except OSError:
        return None
    return True


def _load_pywin32():
    """The pywin32 pieces the delete needs, or unavailable."""
    try:
        pythoncom = importlib.import_module("pythoncom")
        pywintypes = importlib.import_module("pywintypes")
        shell = importlib.import_module("win32com.shell.shell")
        shellcon = importlib.import_module(
            "win32com.shell.shellcon")
        policy = importlib.import_module(
            "win32com.server.policy")
    except ImportError as exc:
        raise RecycleUnavailable(str(exc)) from exc
    return pythoncom, pywintypes, shell, shellcon, policy


def unavailable_reason():
    """Why Windows Delete cannot run, or None when it can.

    The import check is the only preflight: whether a
    particular volume can recycle is not detectable in
    advance (Proposal 0040, section 4.4).
    """
    try:
        _load_pywin32()
    except RecycleUnavailable as exc:
        return str(exc)
    return None


def _parsing_name(path):
    """An absolute spelling for the shell, ".." intact.

    os.path.abspath removes ".." as text, which names a
    different folder when the path goes through a link
    followed by ".."; joining the working directory leaves
    the components for the OS to resolve, and keeps a mapped
    drive or short-name spelling as configured.
    """
    if os.path.isabs(path):
        return path
    return os.path.join(os.getcwd(), path)


def _windows_operation(sink, path):
    """The native IFileOperation call; returns aborted/None.

    Errors before PerformOperations propagate to
    recycle_delete's evidence table; a PerformOperations
    error is caught here so GetAnyOperationsAborted is still
    consulted. Either way the table decides.
    """
    (pythoncom, pywintypes, shell, shellcon,
     policy) = _load_pywin32()
    sink._make_veto_error = lambda: pywintypes.com_error(
        _E_ABORT, "Windows cannot recycle this file", None,
        None)
    sink._com_interfaces_ = [
        shell.IID_IFileOperationProgressSink]
    sink._public_methods_ = list(_SINK_METHODS)
    initialized = False
    try:
        pythoncom.CoInitialize()
        initialized = True
    except pywintypes.com_error:
        # COM is already initialized in another mode on this
        # thread; proceed in that apartment and do not
        # uninitialize what we did not initialize.
        initialized = False
    try:
        fileop = pythoncom.CoCreateInstance(
            shell.CLSID_FileOperation, None,
            pythoncom.CLSCTX_ALL, shell.IID_IFileOperation)
        flags = (
            shellcon.FOF_NOCONFIRMATION
            | shellcon.FOF_NOERRORUI
            | shellcon.FOF_SILENT
            | shellcon.FOFX_EARLYFAILURE
            | _FOFX_RECYCLEONDELETE
            | _FOFX_ADDUNDORECORD)
        fileop.SetOperationFlags(flags)
        item = shell.SHCreateItemFromParsingName(
            _parsing_name(path), None, shell.IID_IShellItem)
        # The gateway calls _InvokeEx_ on the object it is
        # handed; that method comes from pywin32's policy
        # wrapper, not from the sink itself. Passing the plain
        # sink makes every callback fail (Codex, PR #418
        # Revision 1, on real Windows).
        wrapped = pythoncom.WrapObject(
            policy.DefaultPolicy(sink),
            shell.IID_IFileOperationProgressSink)
        fileop.DeleteItem(item, wrapped)
        try:
            fileop.PerformOperations()
        except pywintypes.com_error:
            # A veto may surface here or as the aborted flag;
            # the design works either way.
            pass
        try:
            return bool(fileop.GetAnyOperationsAborted())
        except pywintypes.com_error:
            return None
    finally:
        if initialized:
            pythoncom.CoUninitialize()
