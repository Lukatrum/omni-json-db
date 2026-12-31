"""Console trace of changes and deletions -- the ``JDb(verbose=1|2)`` layer.

:class:`JTrace` is a mixin holding traced versions of the few ``f_*`` methods
every mutation funnels through. :attr:`JDb.verbose` swaps the *class* of one
instance to ``(JTrace, <its own class>)`` and back, so a handle with the trace
off runs exactly the code it ran before this module existed: no flag is tested
on any write path.

One line is printed per changed record, after the change was made::

    TAG[key]: created|modified|#change|size| value

===== ============================================================
``CHG`` value replaced
``DEL`` deleted by the caller
``EXP`` deleted because its TTL ran out
``RVT`` brought back by revert() / unmodify() / unremove()
``REN`` renamed
``SET`` metadata only (dates, ttl, flags); the value did not change
``CLR`` clear(): every record is gone
``UNDO`` transaction() rolled back: the lines it printed did not happen
===== ============================================================

New records are not reported. ``a>b`` in a field reads "was a, now b"; a field
that did not change is printed once.

On a terminal the tag and key are coloured by what became of the data -- red it
is gone, magenta it expired, yellow it was replaced, green it is back, cyan only
the name or metadata moved -- and the fields before the value are dim. Colour is
left out when stdout is not a terminal, so a redirected trace stays plain text;
the ``NO_COLOR`` and ``FORCE_COLOR`` environment variables override that.
"""
# pylint: disable=no-member # a mixin: every self.x here belongs to the class it is mixed into
from __future__ import annotations
import sys
from os import environ
from contextlib import contextmanager
from datetime import timedelta
from reprlib import Repr
from typing import Any, Dict, Generator, IO, Optional
from .jdb_io import THE_1ST_DATE
from .jdb_lite import JDbReader, SEP_SYM
from .utils import KF_EXPIRE, KF_GROUP, LOCKED, MISSING, key_flag_letters

MAX_TEXT  = 60  # characters of one value
MAX_DIFFS = 4   # changed dict fields spelled out before '...'

RESET, DIM = '\x1b[0m', '\x1b[2m'
COLORS = {
    'DEL':  '\x1b[31m',      # red: gone
    'CLR':  '\x1b[1;31m',    # bold red: all of it gone
    'EXP':  '\x1b[35m',      # magenta: gone, but nobody deleted it
    'CHG':  '\x1b[33m',      # yellow: replaced
    'RVT':  '\x1b[32m',      # green: back
    'UNDO': '\x1b[1;32m',    # bold green: all of it back
    'REN':  '\x1b[36m',      # cyan: the value did not change
    'SET':  '\x1b[36m',
}

_REPR = Repr()
_REPR.maxlevel = 3
_REPR.maxlist = _REPR.maxtuple = _REPR.maxset = _REPR.maxfrozenset = 8
_REPR.maxdict = 6
_REPR.maxstring = _REPR.maxother = _REPR.maxlong = MAX_TEXT

def z_safe(text:str) -> str:
    """Escape what would break the line or drive the terminal; other text is kept."""
    return text if text.isprintable() else \
        ''.join(c if c.isprintable() else c.encode('unicode_escape').decode('ascii') for c in text)

def z_has_color() -> bool:
    """Whether stdout, as it is right now, should get ANSI colours."""
    if environ.get('NO_COLOR'):
        return False

    if environ.get('FORCE_COLOR'):
        return True

    out = sys.stdout
    try:
        # a notebook renders ANSI but does not call itself a terminal
        return out.isatty() and environ.get('TERM') != 'dumb' or type(out).__module__ == 'ipykernel.iostream'
    except (AttributeError, ValueError): # no stdout, or a closed one
        return False

def z_text(val:Any) -> str:
    """Render one value on one line, without walking all of a large one."""
    if val is MISSING:
        return '<unreadable>'

    if isinstance(val, JDbReader):
        return '<group>'

    try:
        text = _REPR.repr(val)
    except Exception: # pylint: disable=broad-except
        return f'<{type(val).__name__}>'

    text = z_safe(text)
    return text if len(text) <= MAX_TEXT else f'{text[:MAX_TEXT-3]}...'

def z_change(old:Any, new:Any) -> str:
    """Render ``old -> new``, narrowed to the part that differs.

    Args:
        old (Any): The value before.
        new (Any): The value after.

    Returns:
        str: For two dicts only the changed fields, for two long sequences the
        first differing position, otherwise both values.

    Example:
        >>> z_change({'n': 1, 'x': 0}, {'n': 2, 'x': 0, 'y': 5})
        '{n: 1 -> 2, +y: 5}'
    """
    try:
        return _z_diff(old, new)
    except Exception: # pylint: disable=broad-except
        # e.g. a numpy array has no single truth value; the write itself is already done
        return f'{z_text(old)} -> {z_text(new)}'

def _z_diff(old:Any, new:Any) -> str:
    if old.__class__ is new.__class__ is dict:
        diff = [f'{z_safe(str(k))}: {z_text(old[k])} -> {z_text(v)}' if k in old else f'+{z_safe(str(k))}: {z_text(v)}'
                    for k, v in new.items() if k not in old or old[k] != v]
        diff += [f'-{z_safe(str(k))}: {z_text(v)}' for k, v in old.items() if k not in new]
        if old and new and diff:
            more = f', ...{len(diff)-MAX_DIFFS} more' if len(diff) > MAX_DIFFS else ''
            return f'{{{", ".join(diff[:MAX_DIFFS])}{more}}}'

    a, b = z_text(old), z_text(new)
    if a != b:
        return f'{a} -> {b}'

    if old == new:
        return f'{a} (same value)'

    if old.__class__ is new.__class__ and isinstance(old, (list, tuple, str, bytes)):
        # both were cut before the difference
        n_old, n_new = len(old), len(new)
        ii = next((i for i, (x, y) in enumerate(zip(old, new)) if x != y), min(n_old, n_new))
        if isinstance(old, (list, tuple)):
            a = z_text(old[ii]) if ii < n_old else '(end)'
            b = z_text(new[ii]) if ii < n_new else '(end)'
        else:
            a, b = z_text(old[ii:ii+16]), z_text(new[ii:ii+16])

        return f'[{ii}]: {a} -> {b}' + (f' (len {n_old}>{n_new})' if n_old != n_new else '')

    return f'{a} -> {b}' # pragma: no cover

def z_pair(old:Any, new:Any) -> str:
    """``'a'`` when nothing changed, ``'a>b'`` when it did."""
    return f'{old}' if old == new else f'{old}>{new}'

def z_day(days:float) -> str:
    """A stored day number as ``YY-MM-DD``."""
    try:
        return (THE_1ST_DATE + timedelta(days=int(days))).isoformat()[2:]
    except (OverflowError, ValueError):
        return '?' # a damaged row can still be deleted

def z_ttl(ttl:float) -> str:
    """A stored TTL, in days or minutes."""
    return '0' if ttl <= 0 else f'{ttl:g}d' if ttl >= 1 else f'{round(ttl*1440)}m'

def z_flags(flags:int) -> str:
    """Stored key flags as letters."""
    return key_flag_letters(flags) if flags else 'none'

class JTrace:
    """Traced versions of the write primitives; see the module docstring.

    The old row is read under the lock the caller already holds and the write
    lock is *not* taken early: a write that turns out to be a no-op never takes
    it, and taking it here deadlocks a database cloned into itself over the
    network. The price is a window in which another process can write between the
    read and the lock upgrade; ``sync_id`` moving by more than this one change
    gives that away, and the line says its left-hand side may be out of date.
    """
    __slots__ = ()

    def _trace_out(self, tag:str, key:str, text:str) -> None:
        """Print ``TAG[key]: text``, the head in the tag's colour."""
        head = f'{tag}[{z_safe(self._trace[1] + key)}]:'
        line = f' {COLORS[tag]}{head}{RESET} {text}' if z_has_color() else f' {head} {text}'
        # the record is already on disk: a broken console must not turn that into an error
        try:
            try:
                print(line)
            except UnicodeEncodeError:
                enc = getattr(sys.stdout, 'encoding', None) or 'ascii'
                print(line.encode(enc, 'backslashreplace').decode(enc))
        except (OSError, ValueError):
            pass

    def _trace_row(self, fp_dict:Dict[int,IO], key:str, row:Optional[int]=None) -> Optional[tuple]:
        """The live KEY row of ``key``, or None."""
        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        row = io.key_table.get(key, -1, fp=key_fp) if row is None else row
        return io.read_key(key_fp, row) if io.n_records > row >= 0 else None

    def _trace_val(self, fp_dict:Dict[int,IO], info:tuple) -> Any:
        """The value a KEY row holds; a link gives its target path."""
        if self._trace[0] < 2:
            return None

        key, file_id, offset, row_size, val_size, _ver, _cd, _md, _ttl, kflags = info
        if kflags & KF_GROUP:
            return '<group>'

        try:
            return self.f_decode_value(fp_dict, key, file_id, offset, row_size, val_size, kflags, update_cache=False, copy=False, follow_link=False)
        except Exception: # pylint: disable=broad-except
            return MISSING  # deleting an unreadable record is legal, and is how it gets repaired

    def _trace_line(self, tag:str, old:tuple, new:tuple, sync_id:int, value:Optional[str]=None) -> None:
        """Print one record line, right after the change it describes.

        Args:
            tag (str): What happened.
            old (tuple): The KEY row before.
            new (tuple): The KEY row after; ``old`` again when there is only one state.
            sync_id (int): ``io.sync_id`` when ``old`` was read.
            value (Optional[str], optional): The value part. Defaults to None.
        """
        ver = (self.io.sync_id - 1) & 0X_7FF_FFFF_FFFF # each change moves it by one
        key = old[0]
        if new[0] != key:
            key = f'{key} -> {new[0]}'

        fields = [(z_day(old[6]), z_day(new[6]), '', ''), (z_day(old[7]), z_day(new[7]), '', ''), (ver, ver, '#', '')]
        if old[4] or new[4]: # 0 = a number, bool or empty value held in the KEY row itself
            fields.append((old[4], new[4], '', 'B'))

        if old[8] > 0 or new[8] > 0:
            fields.append((z_ttl(old[8]), z_ttl(new[8]), 'ttl=', ''))

        old_f, new_f = old[9] & ~KF_EXPIRE, new[9] & ~KF_EXPIRE
        if old_f or new_f:
            fields.append((z_flags(old_f), z_flags(new_f), 'flags=', ''))

        info = [f'{pre}{z_pair(a, b)}{post}' for a, b, pre, post in fields]
        dim, reset = (DIM, RESET) if z_has_color() else ('', '')
        if dim and tag == 'SET': # here the field that moved is the news, so it stays bright
            info = [text if a == b else f'{reset}{text}{dim}' for text, (a, b, _pre, _post) in zip(info, fields)]

        line = f'{dim}{"|".join(info)}'
        line += reset if value is None else f'|{reset} {value}'
        self._trace_out(tag, key, line if ver == sync_id else f'{line} (another process wrote first: old side may be stale)')

    def f_write(self, fp_dict:Dict[int,IO], key:str, val:Any, *args, **kwargs) -> bool:
        """Traced :meth:`JDb.f_write`; prints ``CHG``."""
        key = str(key) if not isinstance(key, str) else key
        old = self._trace_row(fp_dict, key)
        if old is None:
            return super().f_write(fp_dict, key, val, *args, **kwargs)

        old_val = self._trace_val(fp_dict, old)
        sync_id = self.io.sync_id
        ret = super().f_write(fp_dict, key, val, *args, **kwargs)
        if ret:
            new = self._trace_row(fp_dict, key)
            # same version = this row was not rewritten: a write through a link, or
            # a metadata-only change that f_write_key() has already reported
            if new is not None and new[5] != old[5]:
                self._trace_line('CHG', old, new, sync_id, z_change(old_val, val) if self._trace[0] > 1 else None)

        return ret

    def f_write_key(self, fp_dict:Dict[int,IO], key:str, *args, **kwargs) -> bool:
        """Traced :meth:`JDb.f_write_key`; prints ``SET``."""
        key = str(key) if not isinstance(key, str) else key
        old = self._trace_row(fp_dict, key)
        sync_id = self.io.sync_id
        ret = super().f_write_key(fp_dict, key, *args, **kwargs)
        if ret:
            self._trace_line('SET', old, self._trace_row(fp_dict, key), sync_id)

        return ret

    def set_date(self, key:str, *args, **kwargs) -> bool:
        """Traced :meth:`JDb.set_date`; prints ``SET``."""
        key = str(key) if not isinstance(key, str) else key
        with self.open(read_only=True) as fp:
            old = self._trace_row(fp, key)
            sync_id = self.io.sync_id
            ret = super().set_date(key, *args, **kwargs)
            if ret:
                self._trace_line('SET', old, self._trace_row(fp, key), sync_id)

        return ret

    def f_delete(self, fp_dict:Dict[int,IO], key:str, read_value:bool=True, row:Optional[int]=None, \
            flags:Optional[int]=None, key_flags:Any=None) -> Any:
        """Traced :meth:`JDb.f_delete`; prints ``DEL``, or ``EXP`` for an expiry."""
        key = str(key) if not isinstance(key, str) else key
        old = self._trace_row(fp_dict, key, None if key else row)
        if old is None:
            return super().f_delete(fp_dict, key, read_value, row, flags, key_flags)

        old_val = self._trace_val(fp_dict, old)
        sync_id = self.io.sync_id
        ret = super().f_delete(fp_dict, key, read_value, row, flags, key_flags)
        if ret is not LOCKED:
            self._trace_line('EXP' if self.io.notify_op == 'X' else 'DEL', old, old, sync_id, z_text(old_val) if self._trace[0] > 1 else None)

        return ret

    def f_unwrite(self, fp_dict:Dict[int,IO], key:str, *args, **kwargs) -> Optional[tuple]:
        """Traced :meth:`JDb.f_unwrite`; prints ``RVT``."""
        key = str(key) if not isinstance(key, str) else key
        old = self._trace_row(fp_dict, key)
        old_val = None if old is None else self._trace_val(fp_dict, old)
        sync_id = self.io.sync_id
        ret = super().f_unwrite(fp_dict, key, *args, **kwargs)
        if ret:
            new = self._trace_row(fp_dict, key)
            self._trace_line('RVT', old, new, sync_id, z_change(old_val, self._trace_val(fp_dict, new)) if self._trace[0] > 1 else None)

        return ret

    def f_undelete(self, fp_dict:Dict[int,IO], key:str, *args, **kwargs) -> Optional[tuple]:
        """Traced :meth:`JDb.f_undelete`; prints ``RVT``."""
        sync_id = self.io.sync_id
        ret = super().f_undelete(fp_dict, key, *args, **kwargs)
        if ret:
            new = self._trace_row(fp_dict, str(key))
            self._trace_line('RVT', new, new, sync_id, z_text(self._trace_val(fp_dict, new)) if self._trace[0] > 1 else None)

        return ret

    def f_rename(self, fp_dict:Dict[int,IO], key:str, new_key:str) -> bool:
        """Traced :meth:`JDb.f_rename`; prints ``REN``."""
        old = self._trace_row(fp_dict, str(key))
        sync_id = self.io.sync_id
        ret = super().f_rename(fp_dict, key, new_key)
        if ret:
            new = self._trace_row(fp_dict, str(new_key))
            self._trace_line('REN', old, new, sync_id)

        return ret

    def clear(self, *args, **kwargs) -> bool:
        """Traced :meth:`JDb.clear`; prints ``CLR``."""
        try:
            count = f'{len(self):,}'
        except (OSError, ValueError, TypeError):
            count = 'unreadable' # clear() is also how a corrupt header is reset

        ret = super().clear(*args, **kwargs)
        if ret and count != '0':
            self._trace_out('CLR', '*', f'{count} records')

        return ret

    @contextmanager
    def transaction(self) -> Generator[Dict[int,IO], None, None]:
        """Traced :meth:`JDb.transaction`; prints ``UNDO`` on a rollback."""
        # do not open() around this: the exception has to leave outside the outermost one
        start = stop = 0
        try:
            with super().transaction() as fp:
                start = stop = self.io.sync_id
                try:
                    yield fp
                finally:
                    stop = self.io.sync_id
        except BaseException:
            if stop > start:
                self._trace_out('UNDO', '*', f'transaction rolled back, #{start}..#{stop-1} did not happen')
            raise

    def _set_group(self, name:str, group_jdb:JDbReader) -> JDbReader:
        """Trace a group with its parent, under its full path."""
        group_jdb = super()._set_group(name, group_jdb)
        self._trace_group(name, group_jdb)
        return group_jdb

    def _trace_group(self, name:str, group_jdb:JDbReader) -> None:
        level, prefix = self._trace
        if getattr(group_jdb, 'verbose', level) == 0: # a group with its own setting keeps it
            set_trace(group_jdb, level, f'{prefix}{name}{SEP_SYM}')

_CLASSES:Dict[type,type] = {}

def set_trace(jdb:Any, level:int, prefix:str='') -> None:
    """Switch the trace of one handle on, off or to another level.

    Args:
        jdb (JDb): The handle.
        level (int): ``0`` off, ``1`` without values, ``2`` with values.
        prefix (str, optional): Printed before every key. Defaults to ''.
    """
    cls = jdb.__class__
    is_on = issubclass(cls, JTrace)
    if level > 0:
        jdb._trace = (level, prefix)
        if not is_on:
            traced = _CLASSES.get(cls, None)
            if traced is None:
                traced = _CLASSES[cls] = type(cls.__name__, (JTrace, cls), {'__slots__': (), '__module__': cls.__module__, '__doc__': cls.__doc__})
            jdb.__class__ = traced

        for name, group in jdb.io.groups.items():
            jdb._trace_group(name, group)

    elif is_on:
        level, prefix = jdb._trace
        jdb._trace = None
        jdb.__class__ = cls.__mro__[2]
        for name, group in jdb.io.groups.items():
            trace = getattr(group, '_trace', None)
            if trace and trace[1] == f'{prefix}{name}{SEP_SYM}': # switched on by this handle
                set_trace(group, 0)
