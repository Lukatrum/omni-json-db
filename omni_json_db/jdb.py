# pylint: disable=import-outside-toplevel, too-many-lines, consider-using-with, unnecessary-comprehension
from __future__ import annotations
from datetime import date as dt_date, datetime, timedelta
from re import match as re_match, Pattern
from os.path import exists as path_exists
from os import stat as os_stat
from time import time, sleep
from typing import Any, Union, Optional, Tuple, Dict, List, Set, Callable, IO, Generator
from random import randint, randrange
from itertools import repeat
from collections import OrderedDict
from contextlib import contextmanager
#-----------------------------------------------------------------------------
from .jdb_lite import JDbReader, JDbKey, SEP_SYM, SEP_LEN
from .jdb_io import JIo, MAX_INDEX_SIZE, MIN_INDEX_SIZE, MAX_KEY_SIZE, \
        VAL_FILE_BUF_SIZE, KEY_FILE_BUF_SIZE, NEW_DAY_SHIFT, HEADER_SIZE, \
        API_LATEST, NEW_DAY_MASK, OLD_DAY_MASK, THE_1ST_DATE, \
        g_VAL_J, g_VAL_S, g_VAL_M, g_VAL_P, g_VAL_Y, g_VAL_U, NOTIFY_SINK_LIMIT
from .jdb_file import JFilesBase
from .jdb_trace import set_trace
from .jdb_query import Condition
from .jdb_dc import  dc_key, dc_to_dict, dc_value, dc_records, dc_keys, is_dc
from .jdb_codec import conv_ttl, MAX_TTL_DAYS, HALF_MIN_DAYS
from .utils import Style, JValueError, JKeyError, JTypeError, deepcopy, \
        JKeyFlag, JFlag, USER_FLAG_MASK, WRITABLE_FLAG_MASK, DERIVED_FLAG_MASK, \
        PAYLOAD_FLAG_MASK, WRITE_LOCK_MASK, DELETE_LOCK_MASK, LOCKED, MISSING, \
        KF_READ_ONLY, KF_APPEND_ONLY, KF_GROUP, KF_LINK, KF_HIDDEN, KF_NO_CACHE, \
        KF_NO_REVERT, KF_EXPIRE, KF_USER0, KF_USER1, KF_USER2, KF_USER3, \
        KF_UNLOCK, KF_NO_FOLLOW, KF_EXCL, KF_NO_ATIME, KF_NO_DELETE, KF_MUST_EXIST, \
        KF_QUIET, JLockError, locked_error, \
        F_REVERT, F_SPLIT, is_value_extension, conv_to_key_flags, pop_transient_flags

MAX_BLOCK_SIZE = 2**18 # 256KB
MAX_BATCH_ROWS = 2**16 # rows relocated in one batch-insert pass
MAX_BATCH_SIZE = 2**25 # padded value bytes held by one batch-insert pass
IMPORT_BATCH_ROWS = 2**13 # rows an importer buffers before flushing them

#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
class JDbKey2(JDbKey):
    """Key accessor for reading and updating record timestamps (``jdb.keys[key] = date``)."""
    __slots__ = ()

    def __setitem__(self, key:Union[str,Any], val:Union[str,int,datetime,dt_date]) -> None:
        """Set the timestamp (``days``) of one or more records.

        ``key`` can be a key name, regex, callable, row index, sync id, slice/date range, or an iterable of keys.

        Args:
            key (Union[str, Any]): Key name, compiled regex, callable filter, row index, or slice/date range.
            val (Union[str, int, datetime, dt_date]): New timestamp, given as a date string, ``datetime``, ``date``, or days integer.

        Raises:
            TypeError: If ``val`` is not a supported type, or ``key`` is an invalid callable.
        """
        jdb = self.jdb
        if isinstance(val, str):
            val = JIo.z_conv_str_to_days(val)

        elif isinstance(val, datetime): # before dt_date
            val = JIo.z_conv_days(val)

        elif isinstance(val, dt_date):
            val = JIo.z_conv_days(val) << NEW_DAY_SHIFT

        if not isinstance(val, int):
            raise JTypeError('invalid value')

        if isinstance(key, Pattern):
            is_matched = key.search
            k_arg_cnt = 1

        elif callable(key):
            is_matched = key
            k_arg_cnt = is_matched.__code__.co_argcount
            if not 2 >= k_arg_cnt >= 1:
                raise TypeError(f'invalid function {k_arg_cnt}')

        else:
            is_matched = None
            k_arg_cnt = 0

        with jdb.open(read_only=True) as fp:
            has_SIGINT = jdb.file_lock.has_SIGINT
            io, fp, key_fp = jdb.f_get_fp(fp)
            if isinstance(key, str):
                idx = key.find(SEP_SYM)
                if idx < 0:
                    key_table = io.key_table
                    row_id = key_table.get(key, -1, fp=key_fp)
                    if io.n_records > row_id >= 0:
                        _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, _kflags = io.read_key(key_fp, row_id)
                        jdb.f_write_key(fp, _key, days=val)

                    return

                grp_name, jdb_key = key[:idx], key[idx+SEP_LEN:]
                f_get_group = jdb.f_get_group
                if not grp_name:
                    for grp_name in io.group_iter(key_fp):
                        if has_SIGINT(): break
                        group_jdb = f_get_group(fp, grp_name)
                        if isinstance(group_jdb, JDb):
                            group_jdb.keys[jdb_key] = val
                else:
                    group_jdb = f_get_group(fp, grp_name)
                    if isinstance(group_jdb, JDb):
                        group_jdb.keys[jdb_key] = val

                return

            if isinstance(key, int) and not isinstance(key, bool):
                n_records = io.n_records
                row_id = (n_records + key) if key < 0 else key
                if n_records > row_id >= 0:
                    _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, _kflags = io.read_key(key_fp, row_id)
                    jdb.f_write_key(fp, _key, days=val)

                return

            if isinstance(key, float):
                sync_id = int(key)
                sync_id = (io.sync_id + sync_id) if sync_id < 0 else sync_id
                if not (sync_id >= io.sync_id or sync_id < 0):
                    io, fp, key_fp, _sync_chg = jdb.f_get_write_fp(fp)
                    io_read_key = io.read_key
                    for row_id in range(io.n_records):
                        if has_SIGINT(): break
                        _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, _kflags = io_read_key(key_fp, row_id)
                        if ver == sync_id:
                            jdb.f_write_key(fp, _key, days=val)
                return

            if isinstance(key, (bytes, bytearray)):
                key = bytes(key) if isinstance(key, bytearray) else key
                try:
                    key = key.decode('utf8')
                except (UnicodeDecodeError, ValueError):
                    key = str(key)

            elif isinstance(key, (slice, dt_date, datetime, Condition)):
                matched_keys = [_key for _key,_val in jdb.find_iter(key)] if isinstance(key, Condition) else \
                                [_key for _key,_info in jdb.f_key_iter(fp, key)]

                if matched_keys:
                    io, fp, key_fp, _sync_chg = jdb.f_get_write_fp(fp)
                    for _key in matched_keys:
                        if has_SIGINT(): break
                        jdb.f_write_key(fp, _key, days=val)

                return

            elif callable(is_matched):
                if k_arg_cnt == 2:
                    io_read_key = io.read_key
                    for row_id in range(io.n_records):
                        if has_SIGINT():
                            break

                        _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                        if val != mdays:
                            cdate = THE_1ST_DATE + timedelta(days=cdays)
                            mdate = THE_1ST_DATE + timedelta(days=mdays)
                            if is_matched(_key, (file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))):
                                jdb.f_write_key(fp, _key, days=val)
                                io, fp, key_fp = jdb.f_get_fp(fp) # key_fp is changed after switch to write mode

                elif k_arg_cnt == 1:
                    io_read_key = io.read_key
                    for _key,row_id in io.sorted_key_table_items(fp=key_fp):
                        if has_SIGINT():
                            break

                        if is_matched(_key):
                            _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                            if mdays != val:
                                jdb.f_write_key(fp, _key, days=val)
                                io, fp, key_fp = jdb.f_get_fp(fp) # key_fp is changed after switch to write mode

                return

            elif hasattr(key, '__iter__'):
                done = set()
                io, fp, key_fp, _sync_chg = jdb.f_get_write_fp(fp)
                key_table = io.key_table
                n_records = io.n_records
                for _key in key:
                    if isinstance(_key, (int, float)):
                        row_id = int(_key)
                        row_id = (n_records + row_id) if row_id < 0 else row_id
                        if n_records > row_id >= 0:
                            _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, _kflags = io.read_key(key_fp, row_id)
                            jdb.f_write_key(fp, _key, days=val)

                        continue

                    _key = str(_key)
                    if _key not in done:
                        done.add(_key)
                        row_id = key_table.get(_key, -1, fp=key_fp)
                        if row_id < 0:
                            if _key.find(SEP_SYM) >= 0:
                                jdb.keys[_key] = val

                            continue

                        jdb.f_write_key(fp, _key, days=val)

                return

            # bytes | bytearray | bool
            key = key if isinstance(key, str) else str(key)
            key_table = io.key_table
            row_id = key_table.get(key, -1, fp=key_fp)
            if row_id >= 0:
                jdb.f_write_key(fp, key, days=val)

#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
class JDb(JDbReader):
    """Read-write database controller, supporting writes, deletes, undo, and compaction.

    Uses file-level locking to stay safe under concurrent access.
    """
    __slots__ = ('_trace',)

    def __init__(self,\
            KEY_file:Union[str,bytearray,JFilesBase,JDbReader,None]=None,\
            data_type:Union[str,int,None]='J+S',\
            zip_type:Union[str,int,None]='no',\
            key_limit:Union[str,int,None]='no',\
            cache_limit:int=0,\
            max_file_size:Optional[int]=None,\
            min_value_size:Optional[int]=None,\
            index_size:Optional[int]=None,\
            reserved_rate:Optional[float]=None,\
            api_ver:Optional[int]=None,\
            write_hook:Optional[Callable[[str,Any],bool]]=None,\
            max_wsize:Optional[int]=None,\
            min_safe:Optional[int]=None,\
            flags:Optional[JFlag]=None,\
            val_codec:Optional[Any]=None,\
            key_codec:Optional[Any]=None, \
            warm_up:bool=False, \
            index_cache:bool=False, \
            verbose:int=0, **kwargs):
        """
        Initialize the transactional JDb controller object mapping configurations sheets models.

        Args:
            KEY_file (Union[str, bytearray, JFilesBase, JDbReader, None], optional): File path, memory buffer, or network host.
                
                - None | bytearray
                    - JMemFiles() or JMemFiles(bytearray)
                - str
                    - ''                  = use JMemFiles() in memory
                    - '127.0.0.1:8001'    = use JNetFiles(('127.0.0.1', 8001))
                    - 'database/test.jdb' = use JDiskFiles(database/test.jdb)
                - JDbReader               = use JDb.files_obj
                - JMemFiles | JNetFiles | JDiskFiles

            data_type (Union[str, int, None], optional): Serialization format
                
                - "J+J" | KEY=JSON    | VAL=JSON
                - "J+M" | KEY=JSON    | VAL=Marshal
                - "J+P" | KEY=JSON    | VAL=Pickle
                - "J+S" | KEY=JSON    | VAL=msgpack (default)
                - "J+Y" | KEY=JSON    | VAL=YAML
                - "J+U" | KEY=JSON    | VAL=User (val_codec)
                - "S+J" | KEY=Msgpack | VAL=JSON
                - "S+M" | KEY=Msgpack | VAL=Marshal
                - "S+P" | KEY=Msgpack | VAL=Pickle
                - "S+S" | KEY=Msgpack | VAL=msgpack
                - "S+Y" | KEY=Msgpack | VAL=YAML
                - "S+U" | KEY=Msgpack | VAL=User (val_codec)
                - "L+J" | KEY=split   | VAL=Json
                - "M+M" | KEY=Marshal | VAL=Marshal
                - "U+U" | KEY=User    | VAL=User (key_codec + val_codec)

            zip_type (Union[str, int, None], optional): Compression algorithm to use.
                
                - "no" = no compression for VAL. (default)
                - "gz" = gzip compression(9) for VAL.
                - "bz" = bz2 compression(9) for VAL.
                - "xz" = lzma compression for VAL.
                - "zs" = zstandard compression(22) for VAL.
                - "br" = brotli compression(6) for VAL.
                - "z1" = zstandard compression(6) for VAL.
                - "z2" = zstandard compression(11) for VAL.
                - "lz" = lz4 compression(0) for VAL.

            key_limit (Union[str, int, None], optional): Key table limitation constraint.
                
                - "no" = use DictKeyTable. (default). 
                - "bt" = use DictKeyTable(btree).
                - "l0"-"l5" = use LiteKeyTable.
                - +ve: use PartialKeyTable.

            cache_limit (int, optional): In-memory object cache limit.
                
                - -1 = unlimited cache.
                - 0 =  no cache. (default)
                - +ve = with cache.

            max_file_size (Optional[int], optional): Max size of a single data part.
            min_value_size (Optional[int], optional): Minimum byte size for value padding.
            index_size (Optional[int], optional): Fixed byte size for the key index records.
            reserved_rate (Optional[float], optional): Expansion buffer rate for data rows.
            api_ver (Optional[int], optional): API structural version limit.
                
                - 0 = oldest version.
                - None = latest version. (default)

            write_hook (Optional[Callable[[str, Any], bool]], optional): Callback triggered before writing.
            max_wsize (Optional[int], optional): Search window for dead lines. Defaults to 4.
            min_safe (Optional[int], optional): Keep at least this many index rows
                out of reach of row reuse, so a record's previous versions survive
                long enough for :meth:`history` and :meth:`JDb.revert` to reach them.
                Rows beyond the reserve are reclaimed as before, so the cost is a
                constant, not one that grows with the number of writes. Only applies
                while :attr:`JFlag.REVERT` is active -- without it there is no history
                to protect. Defaults to ``0`` (reserve nothing: previous behaviour).            
            flags (Optional[JFlag], optional): Enum flags for modifying revert/split behavior.
            val_codec (Optional[JIoVAL_U], optional): Per-instance VAL codec for 'U' data types
                (J+U, S+U, U+U) — e.g. a distinct encryption key per JDb instance instead of one
                process-wide codec. Must already be registered:
                ``JIoVAL_U().register(dumps, loads)``. Defaults to the process-wide codec set by
                ``register_user_val_codec()``.
            key_codec (Optional[JIoKEY_U], optional): Per-instance KEY codec for the 'U+U' data
                type. Defaults to the process-wide codec set by ``register_user_key_codec()``.
            warm_up (bool, optional): Build the key table on a background thread as soon
                as the instance is created, so the first :meth:`open` does not pay for it.
                See :meth:`JDbReader.warm_up`. Defaults to ``False``.
            index_cache (bool, optional): Keep a key-table snapshot beside the KEY file
                so a later handle skips the full index scan (``<KEY>.KIX`` on disk, a
                shared buffer for :class:`JMemFiles`, a server-side sidecar over
                :class:`JNetFiles`). Costs about 25 bytes per key and only applies to
                ``key_limit='no'``/``'bt'``. See :meth:`JDbReader.save_index`. Defaults to ``False``.
            verbose (int, optional): Print one line for every record this handle
                changes or deletes; see :attr:`verbose`. Defaults to ``0`` (off).
            **kwargs: Extra arguments passed to internal components.
        
        Raises:
            TypeError: Raised if provided arguments are of the incorrect type.

        Example:
            >>> jdb = JDb() # in-memory mode
            >>> jdb = JDb('192.168.0.1:8181') # Network mode
            >>> jdb = JDb('file.jdb') # file mode
            >>> jdb = JDb('example.jdb', data_type='J+J', zip_type='gz')
            >>> # Per-tenant encryption: each JDb gets its own key, unlike the
            >>> # process-wide register_user_val_codec() default.
            >>> from omni_json_db.jdb_io import JIoVAL_U
            >>> codec = JIoVAL_U()
            >>> codec.register(dumps=my_dumps, loads=my_loads)
            >>> jdb = JDb('tenant42.jdb', data_type='J+U', val_codec=codec)
        
        """
        self._trace = None
        key_obj = kwargs.pop('JDbKey_obj', JDbKey2(self))
        super().__init__(KEY_file=KEY_file,
            min_value_size=min_value_size,
            max_file_size=max_file_size,
            index_size=index_size,
            reserved_rate=reserved_rate,
            cache_limit=cache_limit,
            key_limit=key_limit,
            data_type=data_type,
            zip_type=zip_type,
            api_ver=api_ver,
            JDbKey_obj=key_obj,
            write_hook=write_hook,
            max_wsize=max_wsize,
            min_safe=min_safe,
            flags=flags,
            val_codec=val_codec,
            key_codec=key_codec,
            warm_up=warm_up,
            index_cache=index_cache,
            **kwargs)

        if verbose:
            self.verbose = verbose

    @property
    def verbose(self) -> int:
        """Console trace of changes and deletions; assign to switch it at any time.

        ``0`` prints nothing, ``1`` prints one line per changed or deleted
        record, ``2`` adds the value (``old -> new``). New records are never
        reported, and only what *this handle* does is seen -- use
        :meth:`add_notify` to follow changes from code. Groups follow their
        parent. This is a debugging aid, not a log: the lines of one thread
        come out together when its outermost :meth:`open` is left, after the
        files are closed and the lock is released, so a crash inside the block
        loses them. At 4096 lines or 1M characters they are printed early,
        inside the lock, so a bulk change does not hold them all in memory.

        Example:
            >>> jdb = JDb(verbose=2)
            >>> jdb += {k: list(range(k+1)) for k in range(100)}
            >>> del jdb[1]
             DEL[1]: 26-12-31|26-12-31|#100|3B| [0, 1]
            >>> jdb[0] = [1, 2]
             CHG[0]: 26-12-31|26-12-31|#101|2>3B| [0] -> [1, 2]
            >>> jdb.verbose = 0

        ``#101`` is the change number: while the old version is still parked,
        ``jdb.revert('0', version=101)`` brings the left-hand value back.
        """
        return self._trace[0] if self._trace else 0

    @verbose.setter
    def verbose(self, level:int):
        if not isinstance(level, int) or not 2 >= level >= 0:
            raise JValueError(f'verbose must be 0, 1 or 2, got {level!r}')

        set_trace(self, int(level), self._trace[1] if self._trace else '')

    def __setitem__(self, key:Union[str,Any], val:Any):
        """Add or update one or more records, selected by key, Condition, slice/date range, regex, or callable.

        Args:
            key (Union[str, Any]): Selector identifying the record(s) to write.
                
                - str | int | float | bool | bytes
                    
                    >>> jdb['name'] = val

                - Condition

                    >>> User = Query()
                    >>> jdb[User.name == 'Alice'] = val
            
                - slice | date | datetime
                    
                    >>> jdb[1:10:2] = val
                    >>> jdb[-10.:] = val
                    >>> jdb[:] = val
                    >>> jdb[date(2020,1,1)::r'key[0-9]'] = val
                    >>> jdb[:100:r'key[0-9]'] = val
                    >>> jdb[date(2020,1,1)] = val
                    >>> jdb[datetime(2020,1,1)] = val
            
                - function(k,v)
                    
                    >>> jdb[lambda k,v: k.startswith('key') and v > 0] = val
                    >>> jdb[lambda k,v: v == 10] = val
            
                - function(k)
                    
                    >>> jdb[lambda k: k[0] == 'k'] = val
            
                - re.Pattern
                    
                    >>> jdb[re.compile(r'key[0-9]')] = val
            
                - tuple | set | list | dict
                    
                    >>> jdb['a', 'b', 'c', 'd'] = val | func
                    >>> jdb[('a', 'b', 'c', 'd')] = val | func
                    >>> jdb[{'a', 'b', 'c', 'd'}] = val | func
                    >>> jdb[['a', 'b', 'c', 'd']] = val | func
                    >>> jdb[{'a':0, 'b':1, 'c':2, 'd':3}] = val | func

            val (Any): The value to store, or an update function.

                - any type but function
                    
                    >>> jdb['name'] = val
            
                - dataclass instance (flattened to a dict; the key on the left wins)
                    
                    >>> jdb['u1'] = user0 # same bytes as: jdb += user0
                    >>> jdb['alias'] = user0 # keeps user0.id inside the value
            
                - function(k,v)
                    
                    >>> jdb['name'] = lambda k,v : v+1
                    >>> jdb['name'] = lambda k,v : v+1 if v is not None else None # replace if exist
                    >>> jdb['name'] = lambda k,v : v if v is not None else 1 # insert if not exist        

        Raises:
            TypeError: If ``val`` is a callable with an invalid signature, or the value type is unsupported.
            JLockError: If an explicitly *named* key is locked against writing.
                A selector-driven sweep (regex, callable, slice, date range,
                :class:`Condition`) skips locked rows instead, the way it always
                did -- use :meth:`set` with ``key_flags='q'`` to name a key and
                still be skipped quietly.

        Example:
            >>> jdb['name'] = 'Charlie'
            >>> jdb[lambda k,v: v == 10] = 11
            >>> jdb[1:10:2] = "updated"
        """
        if is_dc(val):      # before callable(): a dataclass may define __call__
            val = dc_value(val, key)
            func = None
        elif callable(val):
            func = val
            code = getattr(func, '__code__', None) # a class or builtin has none
            if code is None or code.co_argcount != 2:
                raise TypeError(f'invalid value: expected a func(k,v), got {type(val).__name__}')
        else:
            func = None

        if isinstance(key, str):
            idx = key.find(SEP_SYM)
            if func is None and idx < 0 and self.write_hook and not isinstance(val, JDbReader) and not self.write_hook(key, val):
                raise TypeError(f'invalid format: key="{key}" val_type={type(val)})')

            with self.open(read_only=True) as fp:
                io, fp, key_fp = self.f_get_fp(fp)
                if idx >= 0:
                    if key not in io.key_table:
                        grp_name, jdb_key = key[:idx], key[idx+SEP_LEN:]
                        f_get_group = self.f_get_group
                        if not grp_name:
                            has_SIGINT = self.file_lock.has_SIGINT
                            io, fp, key_fp = self.f_get_fp(fp)
                            for grp_name in io.group_iter(key_fp):
                                group_jdb = f_get_group(fp, grp_name)
                                if isinstance(group_jdb, JDb):
                                    group_jdb[jdb_key] = val
                        else:
                            group_jdb = f_get_group(fp, grp_name)
                            if isinstance(group_jdb, JDb):
                                group_jdb[jdb_key] = val

                        return

                key_table = io.key_table
                row_id, kflags = key_table.get_both(key, fp=key_fp)
                if kflags & KF_READ_ONLY:
                    raise locked_error(key, kflags, WRITE_LOCK_MASK)

                if func:
                    old_val = None if row_id < 0 else self.f_read(fp, key, row=row_id, copy=False)
                    new_val = func(key, deepcopy(old_val))
                    if new_val != old_val:
                        self.f_write(fp, key, new_val, overwrite=True)
                else:
                    self.f_write(fp, key, val)
            return

        if isinstance(key, Pattern):
            is_matched = key.search
            k_arg_cnt = 1

        elif callable(key):
            is_matched = key
            k_arg_cnt = is_matched.__code__.co_argcount
            if not 2 >= k_arg_cnt >= 1:
                raise TypeError('invalid function {k_arg_cnt}')
        else:
            k_arg_cnt = 0

        with self.open(read_only=True) as fp:
            io = self.io
            key_table = io.key_table
            key_fp = fp[-1]
            if isinstance(key, (bytes, bytearray)):
                key = bytes(key) if isinstance(key, bytearray) else key
                try:
                    key = key.decode('utf8')
                except (UnicodeDecodeError, ValueError):
                    key = str(key)

            elif isinstance(key, (slice, dt_date, datetime, Condition)):
                matched_keys = [_key for _key,_val in self.find_iter(key)] if isinstance(key, Condition) else \
                                [_key for _key,_val in self.f_key_iter(fp, key)]

                has_SIGINT = self.file_lock.has_SIGINT
                f_write = self.f_write
                f_read = self.f_read
                vfile_args = [None, -1, 0]  # one VAL cursor for the whole sweep
                if func:
                    io, fp, key_fp = self.f_get_fp(fp)
                    for _key in matched_keys:
                        if has_SIGINT(): break
                        row_id, kflags = key_table.get_both(_key, fp=key_fp)
                        if not kflags & KF_READ_ONLY:
                            old_val = None if row_id < 0 else f_read(fp, _key, row=row_id, copy=False)
                            new_val = func(_key, deepcopy(old_val))
                            if new_val != old_val:
                                # a sweep skips what it may not touch, it never fails as a whole
                                f_write(fp, _key, new_val, overwrite=True, key_flags=KF_QUIET, vfile_args=vfile_args)
                                key_fp = fp[-1]
                else:
                    for _key in matched_keys:
                        if has_SIGINT(): break
                        row_id, kflags = key_table.get_both(_key, fp=key_fp)
                        if not kflags & KF_READ_ONLY:
                            f_write(fp, _key, val, key_flags=KF_QUIET, vfile_args=vfile_args)

                return

            elif k_arg_cnt > 0:
                has_SIGINT = self.file_lock.has_SIGINT
                f_write = self.f_write
                f_read = self.f_read
                io, fp, key_fp = self.f_get_fp(fp)
                vfile_args = [None, -1, 0]  # one VAL cursor for the whole sweep
                for _key,row_id in io.sorted_key_table_items(fp=key_fp):
                    if has_SIGINT(): break
                    if k_arg_cnt == 2:
                        old_val = f_read(fp, _key, row=row_id, copy=False)
                        _is_matched = is_matched(_key, old_val)
                    else:
                        _is_matched = is_matched(_key)
                        old_val = f_read(fp, _key, row=row_id, copy=False) if _is_matched else None

                    if _is_matched:
                        if func:
                            new_val = func(_key, deepcopy(old_val))
                            if new_val != old_val:
                                f_write(fp, _key, new_val, overwrite=True, key_flags=KF_QUIET, vfile_args=vfile_args)

                        elif old_val != val:
                            f_write(fp, _key, val, overwrite=True, key_flags=KF_QUIET, vfile_args=vfile_args)

                return

            # tuple | list | set | dict
            elif hasattr(key, '__iter__'):
                has_SIGINT = self.file_lock.has_SIGINT
                f_read = self.f_read
                f_write = self.f_write
                done = {}
                get_both = key_table.get_both
                for _key in key:
                    _key = _key if isinstance(_key, str) else str(_key)
                    if _key not in done:
                        _row_id, _kflags = get_both(_key, fp=key_fp)
                        if _kflags & KF_READ_ONLY:
                            raise locked_error(_key, _kflags, WRITE_LOCK_MASK)

                        done[_key] = (_row_id, _kflags)

                vfile_args = [None, -1, 0]  # one VAL cursor for the whole run
                for _key,(row_id, kflags) in done.items():
                    if has_SIGINT(): break
                    if row_id < 0 and _key.find(SEP_SYM) >= 0: # pylint: disable=R
                        self[_key] = val
                        continue

                    if func:
                        old_val = None if row_id < 0 else f_read(fp, _key, row=row_id, copy=False)
                        new_val = func(_key, deepcopy(old_val))
                        if new_val != old_val:
                            f_write(fp, _key, new_val, overwrite=True, vfile_args=vfile_args)
                            key_fp = fp[-1]
                    else:
                        f_write(fp, _key, val, vfile_args=vfile_args)
                        key_fp = fp[-1]

                return

            else:
                key = str(key)

            # int | float | bool
            io, fp, key_fp = self.f_get_fp(fp)
            row_id, kflags = key_table.get_both(key, fp=key_fp)
            if kflags & KF_READ_ONLY:
                raise locked_error(key, kflags, WRITE_LOCK_MASK)

            if func:
                old_val = None if row_id < 0 else self.f_read(fp, key, row=row_id, copy=False)
                new_val = func(key, deepcopy(old_val))
                if new_val != old_val:
                    self.f_write(fp, key, new_val, overwrite=True)
            else:
                self.f_write(fp, key, val)

    def __delitem__(self, key:Union[str,Any]):
        """Delete records from the database (must be committed with ``sync()``).
        
        Similar to ``__setitem__``, ``key`` can be a key name, filter, Condition, regex, callable, slice, or date range to delete multiple records at once.
        Deletion is recorded in the index and can be undone with :meth:`unremove`.

        Args:
            key (Union[str, Any]): Selector identifying the record(s) to delete: key name, Condition, slice/date range, regex, callable, or iterable.

                - str | int | float | bool | bytes
                    
                    >>> del jdb['name']

                - Condition

                    >>> user = Query()
                    >>> del jdb[user.age >= 40]
            
                - slice | date | datetime
                    
                    >>> del jdb[1:10:2]
                    >>> del jdb[-10.:]
                    >>> del jdb[:]
                    >>> del jdb[dt.date(2020,1,1)::r'key[0-9]']
                    >>> del jdb[:100:r'key[0-9]']
                    >>> del jdb[date(2020,1,1)]
                    >>> del jdb[datetime(2020,1,1)]
            
                - function(k,v)
                    
                    >>> del jdb[lambda k,v: k.startswith('key')]
                    >>> del jdb[lambda k,v: v == 10] = val
            
                - function(k)
                    
                    >>> del jdb[lambda k: k[0] == 'k']
            
                - re.Pattern
                    
                    >>> del jdb[re.compile(r'key[0-9]')]
            
                - dataclass instance(s) (deleted by their ``id`` field)

                    >>> del jdb[user0]
                    >>> del jdb[user0, user1]
                    >>> del jdb[[user0, user1]]

                - tuple | set | list | dict
                    
                    >>> del jdb['a', 'b', 'c', 'd']
                    >>> del jdb[('a', 'b', 'c', 'd')]
                    >>> del jdb[{'a', 'b', 'c', 'd'}]
                    >>> del jdb[['a', 'b', 'c', 'd']]
                    >>> del jdb[{'a':0, 'b':1, 'c':2, 'd':3}]

        Raises:
            TypeError: If ``key`` is not a supported selector type.
            JLockError: If an explicitly *named* key is locked against deletion.
                A selector-driven sweep (regex, callable, slice, date range,
                :class:`Condition`) skips locked rows instead, the way it always
                did -- use :meth:`remove` with ``key_flags='q'`` to name a key and
                still be skipped quietly.

        Example:
            >>> del jdb[:] # delete all records
            >>> del jdb['name']
            >>> del jdb[lambda k,v: k.startswith('temp_')]
        """
        dc_sel = dc_keys(key)
        if dc_sel is not None: # dataclass instance(s) -> their id(s)
            key = dc_sel

        if isinstance(key, str):
            with self.open(read_only=True) as fp:
                io, fp, key_fp = self.f_get_fp(fp)
                key_table = io.key_table
                idx = key.find(SEP_SYM)
                if idx >= 0:
                    if key not in key_table:
                        grp_name, jdb_key = key[:idx], key[idx+SEP_LEN:]
                        f_get_group = self.f_get_group
                        if not grp_name:
                            has_SIGINT = self.file_lock.has_SIGINT
                            for grp_name in io.group_iter(key_fp):
                                if has_SIGINT(): break
                                group_jdb = f_get_group(fp, grp_name)
                                if isinstance(group_jdb, JDb):
                                    del group_jdb[jdb_key]
                        else:
                            group_jdb = f_get_group(fp, grp_name)
                            if isinstance(group_jdb, JDb):
                                del group_jdb[jdb_key]

                        return

                row_id, kflags = key_table.get_both(key, fp=key_fp)
                if row_id < 0:
                    raise JKeyError(key)

                if kflags & DELETE_LOCK_MASK:
                    raise locked_error(key, kflags, DELETE_LOCK_MASK, 'delete')

                group = self.f_delete(fp, key, read_value=False, row=row_id)
                if isinstance(group, JDb) and self.files_obj.is_group(group.files_obj, key):
                    group.remove_fast(group) # NEVER

                return

        if isinstance(key, Pattern):
            is_matched = key.search
            k_arg_cnt = 1

        elif callable(key):
            is_matched = key
            k_arg_cnt = is_matched.__code__.co_argcount
            if not 2 >= k_arg_cnt >= 1:
                raise TypeError

        else:
            k_arg_cnt = 0

        with self.open(read_only=True) as fp:
            io = self.io
            key_table = io.key_table
            del_keys = set()
            # a sweep skips a locked row; an explicitly named key refuses loudly
            is_sweep = k_arg_cnt > 0 or isinstance(key, (slice, dt_date, datetime, Condition))
            if isinstance(key, (bytes, bytearray)):
                key = bytes(key) if isinstance(key, bytearray) else key
                try:
                    key = key.decode('utf8')
                except (UnicodeDecodeError, ValueError):
                    key = str(key)

            elif isinstance(key, Condition):
                for _key,_val in self.find_iter(key):
                    del_keys.add(_key)

                if not del_keys:
                    return

            elif isinstance(key, (slice, dt_date, datetime, Condition)):
                del_keys = {_key for _key,_val in self.find_iter(key)} if isinstance(key, Condition) else \
                            {_key for _key,_info in self.f_key_iter(fp, key)}

                if not del_keys:
                    return

            elif k_arg_cnt > 0:
                io, fp, key_fp = self.f_get_fp(fp)
                if k_arg_cnt == 2:
                    f_read = self.f_read
                    for _key,row_id in io.sorted_key_table_items(fp=key_fp):
                        val = f_read(fp, _key, row=row_id, copy=False)
                        if is_matched(_key, val):
                            del_keys.add(_key)

                elif k_arg_cnt == 1:
                    for _key,row_id in io.sorted_key_table_items(fp=key_fp):
                        if is_matched(_key):
                            del_keys.add(_key)

                if not del_keys:
                    return

            # tuple | list | set | dict
            elif hasattr(key, '__iter__'):
                del_keys = {kk if isinstance(kk, str) else str(kk) for kk in key}
                if not del_keys:
                    return
            else:
                key = str(key)

            if not del_keys:
                # int | float | bool | str | bytes
                row_id, kflags = key_table.get_both(key, fp=fp[-1])
                if row_id < 0:
                    raise JKeyError(key)

                if kflags & DELETE_LOCK_MASK:
                    raise locked_error(key, kflags, DELETE_LOCK_MASK, 'delete')

                del_keys = [(row_id, kflags, key)]
                io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
            else:
                io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
                del_keys = [key_table.get_both(_key, fp=key_fp) + (_key,) for _key in del_keys]
                del_keys.sort(reverse=True)
                if not is_sweep:
                    # pre-flight: refuse the whole batch rather than delete half of it
                    for _row_id,_kflags,_key in del_keys:
                        if _kflags & DELETE_LOCK_MASK:
                            raise locked_error(_key, _kflags, DELETE_LOCK_MASK, 'delete')

            f_delete = self.f_delete
            files_obj = self.files_obj
            has_SIGINT = self.file_lock.has_SIGINT
            for row_id,kflags,_key in del_keys:
                if has_SIGINT():
                    break

                if not kflags & DELETE_LOCK_MASK:
                    if row_id < 0:
                        if _key.find(SEP_SYM) >= 0: # pylint: disable=R
                            del self[_key]

                        continue

                    jdb = f_delete(fp, _key, read_value=False, row=row_id)
                    if isinstance(jdb, JDb) and files_obj.is_group(jdb.files_obj, _key):
                        jdb.remove_fast(jdb)
        return

    def __isub__(self, keys:Set[str]) -> JDb:
        """Remove a collection of keys (``-=`` operator).
        
        Equivalent to deleting each key; see :meth:`__delitem__` for details.

        Args:
            keys (Set[str]): The keys to remove, or another :class:`JDbReader` whose keys should be removed.

                - JDbReader
                    
                    >>> jdb -= other_jdb 
            
                - str | int | float | bool | bytes
                    
                    >>> jdb -= "name" # jdb -= {"name"}
            
                - tuple | set | list | dict
                    
                    >>> jdb -= {'a'', 'b'', 'c', 'd'}
                    >>> jdb -= ('a'', 'b'', 'c', 'd')
                    >>> jdb -= ['a'', 'b'', 'c', 'd']
                    >>> jdb -= {'a':0, 'd':1, 'c':2, 'd':3}      

        Returns:
            JDb: Self instance with specified nodes decoupled completely.

        Example:
            >>> jdb = JDb()
            >>> jdb['key1', 'key2', 'key3'] = 1
            >>> jdb -= {'key1', 'key2', 'key3'}
        """
        if isinstance(keys, JDbReader):
            with self.open(read_only=True) as fp:
                io = self.io
                n_records = io.n_records
                if n_records == 0:
                    return self

                jdb = keys
                if jdb is self or jdb.files_obj == self.files_obj:
                    has_SIGINT = self.file_lock.has_SIGINT
                    f_delete = self.f_delete
                    files_obj = self.files_obj
                    io, fp, key_fp, sync_chg = self.f_get_write_fp(fp)
                    io_read_key = io.read_key
                    for row_id in range(io.n_records-1, -1, -1):
                        if has_SIGINT(): break
                        _key, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, _ttl, _kflags = io_read_key(key_fp, row_id)
                        group_jdb = f_delete(fp, _key, row=row_id, read_value=False, key_flags=KF_QUIET)
                        if isinstance(group_jdb, JDb) and files_obj.is_group(group_jdb.files_obj, _key):
                            group_jdb.remove_fast(group_jdb)

                    io.groups.clear()
                    return self

                key_fp = fp[-1]
                # jdb != self
                with jdb.open(read_only=True):
                    jio = jdb.io
                    if jio.n_records <= 0:
                        return self

                    ref_key_table = jio.key_table
                    key_table = io.key_table
                    while True:
                        keys = set(key_table).intersection(ref_key_table)
                        if not keys:
                            return self

                        io, fp, key_fp, sync_chg = self.f_get_write_fp(fp)
                        if not sync_chg:
                            break

                    has_SIGINT = self.file_lock.has_SIGINT
                    f_delete = self.f_delete
                    files_obj = self.files_obj
                    del_keys = [key_table.get_both(_key, fp=key_fp) + (_key,) for _key in keys]
                    del_keys.sort(reverse=True)
                    for row_id,kflags,_key in del_keys:
                        if has_SIGINT() or row_id < 0:
                            break

                        if not kflags & DELETE_LOCK_MASK:
                            group_jdb = f_delete(fp, key=_key, row=row_id, read_value=False)
                            if isinstance(group_jdb, JDb) and files_obj.is_group(group_jdb.files_obj, _key):
                                group_jdb.remove_fast(group_jdb)

                return self

        self.__delitem__(keys)
        return self

    def __iadd__(self, records:Dict[str,Any]) -> JDb:
        """Add/overwrite records (``+=`` operator).
        
        Equivalent to ``jdb[key] = val`` for each item; calls :meth:`add`.

        Args:
            records (Dict[str, Any]): Collection mapping identifiers to target value instances or iterable primitives arrays.
                
                - JDbReader
                    
                    >>> jdb += other_jdb 

                - dict == Dict[str,Any] == {key1:val1, key2:val2, ..}
                    
                    >>> jdb += {'a':1, 'b':2}
            
                - tuple | set | list == List[Any] == (val1, val2, ..)
                    
                    >>> jdb += {'a', 'b'} # jdb.update_vals({'a', 'b'})
                    >>> jdb += ('a', 'b') # jdb.update_vals(('a', 'b'))
                    >>> jdb += ['a', 'b'] # jdb.update_vals(['a', 'b'])
        
                - str | int | float | bool | bytes
                    
                    >>> jdb += 'name' # jdb['name'] = None
        
        Returns:
            JDb: Self repository context manager interface handle reference.
        
        Example:
            >>> jdb = JDb()
            >>> jdb['key1', 'key2', 'key3'] = 1
            >>> jdb += {'new_key': 99}
        """
        dc_table = dc_records(records)
        if dc_table is not None:
            self.update(dc_table)

        elif isinstance(records, (JDbReader, dict)):
            self.update(records)

        elif isinstance(records, (tuple, list, set, frozenset)):
            self.append(records)

        else:
            self.__setitem__(records, None)

        return self

    def __ior__(self, records:Dict[str,Any]) -> JDb:
        """Merge new records without overwriting existing ones (``|=`` operator).
        
        Equivalent to calling :meth:`insert` (adds only missing keys).

        Args:
            records (Dict[str, Any]): Target context source map entries.
                
                - JDbReader
                    
                    >>> jdb |= other_jdb 

                - dict == Dict[str,Any] == {key1:val1, key2:val2, ..}
                    
                    >>> jdb |= {'a':1, 'b':2}
            
                - tuple | set | list == List[Any] == (val1, val2, ..)
                    
                    >>> jdb |= {'a', 'b'} # jdb.insert_vals({'a', 'b'})
                    >>> jdb |= ('a', 'b') # jdb.insert_vals(('a', 'b'))
                    >>> jdb |= ['a', 'b'] # jdb.insert_vals(['a', 'b'])
        
                - str | int | float | bool | bytes
                    
                    >>> jdb |= 'name' # jdb['name'] = None
        Returns:
            JDb: Self proxy repository interface controller instance framework.
        
        Example:
            >>> jdb = JDb()
            >>> jdb['key1', 'key2', 'key3'] = 1
            >>> jdb |= {'new_key': 99}
        """
        dc_table = dc_records(records)
        if dc_table is not None:
            self.insert(dc_table)

        elif isinstance(records, (JDbReader, dict)):
            self.insert(records)

        elif isinstance(records, (tuple, list, set, frozenset)):
            self.insert_vals(records)

        else:
            self.insert({records:None})

        return self

    def __iand__(self, records:Dict[str,Any]) -> JDb:
        """Update existing records, keeping only keys present in both (``&=`` operator).
        
        Calls :meth:`update` to modify matched keys.

        Args:
            records (Dict[str, Any]): Translation adjustments dictionary mapping context models fields.

                - JDbReader
                    
                    >>> jdb &= other_jdb 

                - dict == Dict[str,Any] == {key1:val1, key2:val2, ..}
                    
                    >>> jdb &= {'a':1, 'b':2}
            
                - tuple | set | list == Tuple[Any] == (val1, val2, ..)
                    
                    >>> jdb &= {'a', 'b'} # jdb.replace_vals({'a', 'b'})
                    >>> jdb &= ('a', 'b') # jdb.replace_vals(('a', 'b'))
                    >>> jdb &= ['a', 'b'] # jdb.replace_vals(['a', 'b'])
        
                - str | int | float | bool | bytes
                    
                    >>> jdb &= 'name' # jdb['name'] = None
        Returns:
            JDb: Self database environment framework instance configuration wrapper.

        Example:
            >>> jdb = JDb()
            >>> jdb['key1', 'key2', 'key3'] = 1
            >>> jdb &= {'key1': 99}
            >>> jdb['key1']
            99
        """
        dc_table = dc_records(records)
        if dc_table is not None:
            self.replace(dc_table)

        elif isinstance(records, (JDbReader, dict)):
            self.replace(records)

        elif isinstance(records, (tuple, list, set, frozenset)):
            self.replace_vals(records)

        else:
            self.replace({records:None})

        return self

    def __ixor__(self, keys:Set[str]) -> JDb:
        """Revert records to their original values (undo all changes since creation).
        
        Args:
            keys (Set[str]): The keys to revert.

                - JDbReader
                    
                    >>> jdb ^= other_jdb 

                - str | int | float | bool | bytes
                    
                    >>> jdb ^= 'name' 
            
                - dict | tuple | set | list
                    
                    >>> jdb ^= {'a', 'b'} 
                    >>> jdb ^= ('a', 'b') 
                    >>> jdb ^= ['a', 'b'] 
                    >>> jdb ^= {'a':1, 'b':2} # == {'a', 'b'}
        

        Returns:
            JDb: This database, after the revert.

        Example:
            >>> jdb = JDb()
            >>> jdb['key1'] = 1
            >>> jdb['key1'] = 99
            >>> jdb ^= {'key1'}
            >>> jdb['key1']
            1
        """
        if isinstance(keys, str):
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)):
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, JDbReader):
            jdb = keys
            if jdb is self or jdb.files_obj == self.files_obj:
                with self.open(read_only=True) as fp:
                    io = self.io
                    if io.n_lines == io.n_records:
                        return self

                    io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
                    has_SIGINT = self.file_lock.has_SIGINT
                    unwrite = self.f_unwrite
                    undelete = self.f_undelete
                    key_table = io.key_table
                    io_read_key = io.read_key
                    row_id = io.n_records
                    done_set = set()
                    for row_id in range(io.n_records, io.n_lines):
                        if has_SIGINT():
                            break

                        _key, _f, _o, _r, _v, _s, _cd, _md, _tl, _kf = io_read_key(key_fp, row_id)
                        if not (_key not in key_table or _key in done_set):
                            chg_row = unwrite(fp, _key, row=row_id)
                            if chg_row: done_set.add(_key)

                return self

            # jdb != self
            keys = set(jdb)

        elif hasattr(keys, '__iter__'):
            if not keys:
                return self

            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else:
            keys = {str(keys)}

        with self.open(read_only=True) as fp:
            io = self.io
            if io.n_records == io.n_lines:
                return self

            io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
            has_SIGINT = self.file_lock.has_SIGINT
            undelete = self.f_undelete
            unwrite = self.f_unwrite
            key_table = io.key_table
            io_read_key = io.read_key
            chg_keys = keys.intersection(key_table)
            add_keys = keys.difference(key_table)
            keys.clear()
            if add_keys:
                row_id = io.n_records
                while add_keys and row_id < io.n_lines:
                    if has_SIGINT(): break

                    _key, _f, _o, _r, _v, _s, _cd, _md, _tl, _kf = io_read_key(key_fp, row_id)
                    if _key in add_keys:
                        add_keys.remove(_key)
                        add_row = undelete(fp, _key, row=row_id)
                        if add_row:
                            row_id = io.n_records
                            continue

                    else:
                        row_id += 1

            if chg_keys:
                row_id = io.n_records
                while chg_keys and row_id < io.n_lines:
                    if has_SIGINT(): break

                    _key, _f, _o, _r, _v, _s, _cd, _md, _tl, _kf = io_read_key(key_fp, row_id)
                    if _key in chg_keys:
                        chg_keys.remove(_key)
                        unwrite(fp, _key, row=row_id)

                    row_id += 1

        return self

    def create_jdb(self, KEY_file:Union[str,bytearray,JFilesBase,JDbReader,None], ref:Optional[JDbReader]=None) -> JDb:
        """Create a new :class:`JDb` instance reusing this database's configuration.
        
        See :meth:`JDbReader.create_jdb` for details.

        Args:
            KEY_file (Union[str, bytearray, JFilesBase, JDbReader, None]): File path or core buffer source stream.
            ref (Optional[JDbReader], optional): Records copied into the new
                instance after it is built. Defaults to None.

        Returns:
            JDb: A new JDb instance.
        """
        jio = self.io
        jdb = JDb(KEY_file=KEY_file,
                    data_type=jio._data_type,
                    zip_type=jio._zip_type,
                    key_limit=jio._key_limit,
                    cache_limit=self._cache_limit,
                    max_file_size=jio.max_file_size,
                    min_value_size=jio.min_value_size,
                    index_size=jio.index_size,
                    reserved_rate=jio.reserved_rate,
                    api_ver=jio.api_ver,
                    max_wsize=self.max_wsize,
                    flags=self.flags,
                    val_codec=jio._val_codec,
                    key_codec=jio._key_codec,
                    copy_files_obj=False)

        if isinstance(ref, JDbReader):
            jdb += ref

        return jdb

    def pop(self, key:str, default_val:Optional[Any]=None, key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> Any:
        """Retrieve a record and delete it from the database atomically.
        
        Returns the value, or ``default_val`` if the key is missing.

        Args:
            key (str): The record key.
            default_val (Optional[Any], optional): Value returned if the key is missing. Defaults to None.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Two flags
                are meaningful here. :attr:`JKeyFlag.UNLOCK` (``'u'``) waives the
                :data:`DELETE_LOCK_MASK` check for this one call, like ``sudo``;
                :attr:`JKeyFlag.QUIET` (``'q'``) keeps the lock but asks for the
                pre-3.1 silent refusal instead of :class:`JLockError`. The
                record's stored flags are not changed. Defaults to None.

        Returns:
            Any: The record's value, or ``default_val`` if the key is missing.
            With ``'q'``, a locked record is left in place and its value returned
            unchanged; without it, a locked record raises.

        Raises:
            JLockError: If the record is locked and neither ``'u'`` nor ``'q'``
                was given.

        Example:
            >>> previous_value = jdb.pop('key_to_remove', default_val=0)
            >>> jdb.pop('read_only_key', key_flags='u')     # sudo
            >>> jdb.pop('read_only_key', key_flags='q')     # look, do not touch
        """
        with self.open(read_only=True) as fp:
            try:
                val = self.f_delete(fp, key, key_flags=key_flags)
                return val if val is not LOCKED else self.f_read(fp, key, default_val=MISSING)

            # a locked record is a refusal, not a missing key: it must not read as `default_val`
            except JLockError:
                raise

            # Not a gzipped file
            except OSError: # pragma: no cover
                key_flags = (key_flags + '+q') if isinstance(key_flags, str) else (int(key_flags or 0) | KF_QUIET)
                self.f_delete(fp, key, read_value=False, key_flags=key_flags)
                return default_val

            except KeyError:
                return default_val

    def unmodify(self, *records:str, version:Optional[int]=None, key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> Dict[str,Any]:
        """Undo modifications to records (revert to the version before the last write).

        Returns a dict of the records restored. Calls :meth:`f_unwrite`.
        Deleted keys are ignored here -- use :meth:`unremove` for those, or
        :meth:`revert` for both at once.

        Args:
            *records (str): Variadic sequence choosing target keys or groups tracking indicators strings to restore.
            version (Optional[int], optional): Restore the parked row whose
                ``ver`` equals this, instead of the most recent one. ``ver`` is
                the write-session id reported by :meth:`JDbReader.history`, so
                ``jdb.history(key)[i]['ver']`` names exactly the version this
                will bring back. A key with no parked row at that version is
                left untouched and simply absent from the result, the same way
                a key with no history at all is. ``None`` (the default) takes
                the newest parked row. Defaults to ``None``.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Only
                :attr:`JKeyFlag.QUIET` (``'q'``) is meaningful here: reverting a
                record locked by :data:`WRITE_LOCK_MASK` raises
                :class:`JLockError`, and ``'q'`` asks for the old silent skip
                instead. Defaults to None.

        Returns:
            Dict[str, Any]: Mapping dictionary summarizing all successfully restored entities linked along previous positions data.

        Raises:
            JLockError: If a named record is locked against writing.

        Example:
            >>> recovered_info = jdb.unmodify('over_written_key')
            >>> older = jdb.unmodify('over_written_key', version=7) # a specific history()['ver']
            >>> jdb.unmodify('read_only_key', key_flags='q')        # skip it quietly
        """
        keys = set()
        results = {}
        for key in records:
            if isinstance(key, str):
                keys.add(key)
            elif key.__hash__:
                keys.add(str(key))
            else:
                for kk in key:
                    keys.add(kk if isinstance(kk, str) else str(kk))

        if version is not None and not isinstance(version, int):
            raise JValueError(f'version must be the int "ver" reported by history(), got {type(version).__name__}')

        if not keys:
            return results

        with self.open(read_only=True) as fp:
            io = self.io
            io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
            key_table = io.key_table
            # a locked key refuses whether or not it has anything parked to restore
            if not (pop_transient_flags(key_flags)[0] if key_flags is not None else 0) & (KF_UNLOCK | KF_QUIET):
                for _key in keys:
                    _row_id, _kflags = key_table.get_both(_key, fp=key_fp)
                    if _kflags & WRITE_LOCK_MASK:
                        raise locked_error(_key, _kflags, WRITE_LOCK_MASK, 'unmodify')

            if io.n_records == io.n_lines:
                return results

            has_SIGINT = self.file_lock.has_SIGINT
            unwrite = self.f_unwrite
            io_read_key = io.read_key
            row_id = io.n_records
            keys = keys.intersection(key_table)
            while keys and row_id < io.n_lines:
                if has_SIGINT():
                    break

                _key, _f, _o, _r, _v, _ver, _cd, _md, _tl, _kf = io_read_key(key_fp, row_id)
                # a version miss must not consume the key: keep scanning for its other rows
                if _key in keys and (version is None or _ver == version):
                    keys.remove(_key)
                    chg_row = unwrite(fp, _key, row=row_id)
                    if chg_row:
                        results[_key] = ('CHG', ) + chg_row

                row_id += 1

            return results

    def unremove(self, *records:str, version:Optional[int]=None) -> Dict[str,Any]:
        """Undo deletions (bring deleted records back).

        Returns a dict of the records restored. Calls :meth:`f_undelete`.
        Keys that still exist are ignored here -- use :meth:`unmodify` for
        those, or :meth:`revert` for both at once.

        Args:
            *records (str): Keys of the deleted records to restore.
            version (Optional[int], optional): Restore the parked row whose
                ``ver`` equals this, instead of the most recent one. ``ver`` is
                the write-session id reported by :meth:`JDbReader.history`, so
                ``jdb.history(key)[i]['ver']`` names exactly the version this
                will bring back. A key with no parked row at that version is
                left untouched and simply absent from the result, the same way
                a key with no history at all is. ``None`` (the default) takes
                the newest parked row. Defaults to ``None``.

        Returns:
            Dict[str, Any]: Mapping of restored key to its value.

        Example:
            >>> recovered_info = jdb.unremove('accidental_delete_key')
        """
        keys = set()
        results = {}
        for key in records:
            if isinstance(key, str):
                keys.add(key)
            elif key.__hash__:
                keys.add(str(key))
            else:
                for kk in key:
                    keys.add(kk if isinstance(kk, str) else str(kk))

        if version is not None and not isinstance(version, int):
            raise JValueError(f'version must be the int "ver" reported by history(), got {type(version).__name__}')

        if not keys:
            return results

        with self.open(read_only=True) as fp:
            io = self.io
            if io.n_records == io.n_lines:
                return results

            io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
            has_SIGINT = self.file_lock.has_SIGINT
            undelete = self.f_undelete
            key_table = io.key_table
            io_read_key = io.read_key
            row_id = io.n_records
            keys = keys.difference(key_table)
            while keys and row_id < io.n_lines:
                if has_SIGINT():
                    break

                _key, _f, _o, _r, _v, _ver, _cd, _md, _tl, _kf = io_read_key(key_fp, row_id)
                # a version miss must not consume the key: keep scanning for its other rows
                if _key in keys and (version is None or _ver == version):
                    keys.remove(_key)
                    add_row = undelete(fp, _key, row=row_id)
                    if add_row:
                        results[_key] = ('ADD', ) + add_row
                        row_id = io.n_records
                        continue

                row_id += 1

            return results

    def revert(self, *records:str, version:Optional[int]=None) -> Dict[str,Any]:
        """Undo the last change to each record, whatever that change was.

        The union of :meth:`unmodify` and :meth:`unremove`: a key that still
        exists is rolled back one write (:meth:`f_unwrite`), a key that was
        deleted is brought back (:meth:`f_undelete`). By default it restores
        the *most recent* parked version, so calling it twice on the same key
        toggles between two values rather than walking further back -- pass
        ``version`` to reach an older one directly.

        Reverting is a **swap**, not a rewind: the value it displaces is parked
        in the row the restored one vacated, and both rows are re-stamped with
        the current ``sync_id``. Version numbers therefore shift after every
        call, so read :meth:`JDbReader.history` again rather than reusing a
        ``ver`` from before the revert.

        Args:
            *records (str): Target keys; a str, anything hashable (stringified),
                or an iterable of either.
            version (Optional[int], optional): Restore the parked row whose
                ``ver`` equals this, instead of the most recent one. ``ver`` is
                the write-session id reported by :meth:`JDbReader.history`, so
                ``jdb.history(key)[i]['ver']`` names exactly the version this
                will bring back. A key with no parked row at that version is
                left untouched and simply absent from the result, the same way
                a key with no history at all is. ``None`` (the default) takes
                the newest parked row. Defaults to ``None``.

        Returns:
            Dict[str, Any]: ``{key: (what, row, file_id, offset, row_size,
            val_size)}`` for each key actually restored, where ``what`` is
            ``'ADD'`` for an undeleted record and ``'CHG'`` for a rolled-back
            one. Keys that had nothing to restore are absent.

        Raises:
            JValueError: If ``version`` is neither ``None`` nor an ``int``.

        Example:
            >>> jdb['apple'] = 'red'
            >>> jdb['apple'] = 'green'
            >>> jdb['apple'] = 'blue'
            >>> [(v['ver'], v['value']) for v in jdb.history('apple', with_value=True)]
            [(2, 'blue'), (2, 'green'), (1, 'red')]
            >>> jdb.revert('apple') and jdb['apple'] # newest parked version
            'green'
            >>> jdb['apple'] = 'blue'
            >>> jdb.revert('apple', version=1) and jdb['apple'] # straight back to 'red'
            'red'
            >>> jdb.revert('apple', version=999) # no such version -> nothing restored
            {}
        """
        results = {}
        keys = set()
        for key in records:
            if isinstance(key, str):
                keys.add(key)
            elif key.__hash__:
                keys.add(str(key))
            else:
                for kk in key:
                    keys.add(kk if isinstance(kk, str) else str(kk))

        if version is not None and not isinstance(version, int):
            raise JValueError(f'version must be the int "ver" reported by history(), got {type(version).__name__}')

        if not keys:
            return results

        with self.open(read_only=True) as fp:
            io = self.io
            if io.n_records == io.n_lines:
                return results

            io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
            has_SIGINT = self.file_lock.has_SIGINT
            undelete = self.f_undelete
            unwrite = self.f_unwrite
            key_table = io.key_table
            io_read_key = io.read_key
            chg_keys = keys.intersection(key_table)
            add_keys = keys.difference(key_table)
            keys.clear()
            if add_keys:
                row_id = io.n_records
                while add_keys and row_id < io.n_lines:
                    if has_SIGINT():
                        break

                    _key, _f, _o, _r, _v, _ver, _cd, _md, _tl, _kf = io_read_key(key_fp, row_id)
                    # a version miss must not consume the key: keep scanning for its other rows
                    if _key in add_keys and (version is None or _ver == version):
                        add_keys.remove(_key)
                        add_row = undelete(fp, _key, row=row_id)
                        if add_row:
                            results[_key] = ('ADD', ) + add_row
                            row_id = io.n_records
                            continue

                    row_id += 1

            if chg_keys:
                row_id = io.n_records
                while chg_keys and row_id < io.n_lines:
                    if has_SIGINT():
                        break

                    _key, _f, _o, _r, _v, _ver, _cd, _md, _tl, _kf = io_read_key(key_fp, row_id)
                    # a version miss must not consume the key: keep scanning for its other rows
                    if _key in chg_keys and (version is None or _ver == version):
                        chg_keys.remove(_key)
                        chg_row = unwrite(fp, _key, row=row_id)
                        if chg_row:
                            results[_key] = ('CHG', ) + chg_row

                    row_id += 1

            return results

    def recycle(self, parent:str='', level:int=0, merge:bool=False, fill_zero:bool=False, verbose:bool=True):
        """Compact the database by removing dead/history rows and defragmenting VAL files.

        Every record whose TTL has run out is deleted first, so a database that
        is never read still sheds its expired rows here.

        Recursively processes group databases. When ``merge=True``, merges
        VAL file fragments. When ``fill_zero=True``, overwrites deleted data with zeros.

        Args:
            parent (str, optional): Hierarchy prefix namespace path denoting partition trees boundaries. Defaults to ''.
            level (int, optional): Recursion limitation deepness constraining nested group evaluation scopes paths rules. Defaults to 0.
            merge (bool, optional): Combine contiguous sparse gaps inside data segments layout storage files. Defaults to False.
            fill_zero (bool, optional): Overwrite unallocated physical tracks with structural zeroes vectors preventing leakage traces. Defaults to False.
            verbose (bool, optional): Enable terminal logging text parameters metrics visualization alerts. Defaults to True.
        
        Example:
            >>> jdb.recycle(merge=False)
        """
        if self.io._undo is not None and self.file_lock.mode == 'w':
            raise JValueError('cannot run inside transaction(): it is not reversible')

        del_rows = []
        with self.open(read_only=False) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            if io.notify_sink is not None:
                # compaction moves rows and rewrites ver stamps: every baseline is stale
                io.notify_sink[''] = ('Z', io.sync_id, 0, '')

            has_SIGINT = self.file_lock.has_SIGINT
            if level > 0:
                f_get_group = self.f_get_group
                for grp_name in io.group_iter(key_fp):
                    if has_SIGINT(): return
                    group = f_get_group(fp, grp_name)
                    if isinstance(group, JDb):
                        full_key = f'{SEP_SYM}{grp_name}' if not parent else f'{parent}{SEP_SYM}{grp_name}'
                        print(Style(f'Recycling .. {full_key} (merge={merge}, fill_zero={fill_zero})', green=1))
                        group.recycle(parent=full_key, level=level-1, merge=merge, fill_zero=fill_zero)

            key_table = io.key_table
            for key in key_table:
                row_id, kflags = key_table.get_both(key, fp=key_fp)
                if kflags & KF_EXPIRE:
                    _key, _f, _o, _rs, _vs, _v, _cd, mdays, ttl, _kfs = io.read_key(key_fp, row_id)
                    if ttl and (io.days > mdays + ttl if ttl >= 1 else io.live_now - HALF_MIN_DAYS > mdays + ttl):
                        del_rows.append((row_id, _key))

            if del_rows:
                del_rows.sort(reverse=True)
                f_delete = self.f_delete
                for row_id,key in del_rows:
                    if has_SIGINT(): return
                    f_delete(fp, key, row=row_id, read_value=False, key_flags=KF_UNLOCK)
                del_rows.clear()

            if io.n_records == 0:
                io.update_file_table()
                for file_id in io.file_table:
                    self.files_obj.VAL_remove(file_id)

                io.file_table.clear()
                io.key_table.clear()
                io.groups.clear()
                self._cache.clear()
                io.seek(key_fp, 0)
                io.n_lines = io.sync_id = io.swap_id = io.remv_id = 0
                self.fsize = io.write_header(key_fp, truncate=True)
                print(f'[Done|{"M" if merge else "C"}] empty! all VAL files removed, row:{io.n_records:,}/{io.n_lines:,} tb:{len(io.file_table)}')
                return

            if io.n_records == io.n_lines:
                io.update_file_table()
                io.seek(key_fp, io.n_lines)
                io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                self.fsize = io.write_header(key_fp, truncate=True)
                print(f'[Done|{"M" if merge else "C"}] no extra rows! row:{io.n_records:,}/{io.n_lines:,} tb:{len(io.file_table)}')
                return

            io_read_key = io.read_key
            f_get_val_fp = self.f_get_val_fp
            file_table = io.file_table
            old_lines = n_lines = io.n_lines
            sortable = False
            row_id = io.n_records
            for (key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags) in io.KEY_iter(key_fp, row_id, n_lines):
                if has_SIGINT():
                    return

                if row_size == 0:
                    # if verbose: print(f'del0 KV-row[{key}] #{row_id}')
                    sortable = True
                else:
                    curr_end = offset + row_size
                    file_end = file_table.get(file_id, curr_end)
                    del_rows.append((file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, key, row_id))
                    sortable = sortable or curr_end >= file_end

                row_id += 1

            if not merge and not sortable:
                curr_pos = key_fp.tell()
                end_pos = key_fp.seek(0,2)
                if end_pos - curr_pos >= io.index_size:  # pragma: no cover
                    self.fsize = io.write_header(key_fp, truncate=True)
                    print(f'[Done|{"M" if merge else "C"}] truncate size:{curr_pos:,}/{end_pos:,}={self.fsize:,} ... {io.n_records:,}/{io.n_lines:,} tb:{len(io.file_table)}  #{len(del_rows)}')
                    return

                print(f'[Done|{"M" if merge else "C"}] no row can be recycled! size:{curr_pos:,}/{end_pos:,}={self.fsize:,} row:{io.n_records:,}/{io.n_lines:,} tb:{len(io.file_table)} #{len(del_rows)}')
                return

            if sortable:
                io.n_lines = io.n_records
                if del_rows:
                    new_del_rows = []
                    io_write_key = io.write_key
                    del_rows.sort(reverse=True)
                    for (file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, key, _row_id) in del_rows:
                        curr_end = offset + row_size
                        file_end = file_table.get(file_id, curr_end)
                        if curr_end >= file_end:
                            # truncate through this thread's own handle
                            val_fp, __i, __o = f_get_val_fp(fp, file_id, max_fp=128)
                            file_table[file_id] = offset = max(offset, 0)
                            val_fp.seek(offset)
                            val_fp.truncate()
                            self.files_obj.fsync(val_fp.fileno())

                            if verbose:
                                print(f'del0 K-row[{key}] -> file_id:{file_id} offset:{offset:,}:{curr_end:,} tb:{file_table[file_id]:,}')

                        else:
                            io.n_lines += 1 # before write_key
                            io_write_key(key_fp, io.n_lines-1, key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, flags=kflags)
                            file_table[file_id] = max(file_end, curr_end)
                            new_del_rows.append((file_id, offset, offset+row_size, io.n_lines-1, 1))

                    del_rows.clear()
                    del_rows = new_del_rows

            elif del_rows: # not sortable
                new_del_rows = []
                for (file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, key, row_id) in del_rows:
                    new_del_rows.append((file_id, offset, offset+row_size, row_id, 1))

                del_rows.clear()
                del_rows = new_del_rows

            if del_rows and merge:
                del_rows.sort()
                prev = del_rows[0]
                new_rows = {}
                for curr in del_rows[1:]:
                    prev_id, prev_start, prev_end, prev_row, prev_cnt = prev
                    curr_id, curr_start, curr_end, _curr_row, _curr_cnt = curr
                    if prev_id == curr_id and prev_end == curr_start:
                        prev = prev_id, prev_start, curr_end, prev_row, prev_cnt+1
                    else:
                        new_rows[prev_id,prev_start] = prev_end - prev_start
                        if fill_zero:
                            val_fp, __i, __o  = f_get_val_fp(fp, prev_id, max_fp=128)
                            val_fp.seek(prev_start)
                            val_fp.write(b'\0' * (prev_end-prev_start))

                        if verbose:
                            print(f'#{len(new_rows)}. DEL K-row #{prev_row}+{prev_cnt} file_id:{prev_id} offset:{prev_start:,}~{prev_end:,} tb:{file_table[prev_id]:,}')

                        prev = curr

                prev_id, prev_start, prev_end, prev_row, prev_cnt = prev
                new_rows[prev_id,prev_start] = prev_end - prev_start
                if fill_zero:
                    val_fp, __i, __o  = f_get_val_fp(fp, prev_id, max_fp=128)
                    val_fp.seek(prev_start)
                    val_fp.write(b'\0' * (prev_end-prev_start))

                if verbose:
                    print(f'#{len(new_rows)}. DEL K-row #{prev_row}+{prev_cnt} file_id:{prev_id} offset:{prev_start:,}~{prev_end:,} tb:{file_table[prev_id]:,}')

                print(f'!MEG K-row #{len(del_rows):,} -> #{len(new_rows):,}')
                io_write_key = io.write_key
                # rows = {}
                for row_id in range(io.n_records):
                    key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                    if row_size > 0:
                        del_size = new_rows.pop((file_id, offset+row_size), -1)
                        if del_size > 0:
                            new_size = row_size + del_size
                            if val_size == 0: # pragma: no cover
                                val_fp, __i, __o  = f_get_val_fp(fp, file_id, max_fp=128)
                                val_fp.seek(offset + row_size)
                                val_fp.write(io.pad_byte * del_size)

                            io_write_key(key_fp, row_id, key, file_id, offset, new_size, val_size, ver, cdays, mdays, ttl, flags=kflags)
                            if verbose:
                                print(f'CHG K-row #{row_id} file_id:{file_id} offset:{offset:,} size:{val_size:,}/({row_size:,}+{del_size:,}={new_size:,}) tb:{file_table[file_id]:,} [DEAD=#{len(new_rows)}]')

                        # rows[file_id,offset] = key,row_id,row_size,val_size,ver,days

                print(f'GOOD=#{io.n_records} + DEAD=#{len(new_rows):,}')
                io.n_lines = io.n_records
                if io.n_records > 0:
                    files_obj = self.files_obj
                    for (file_id,offset),del_size in new_rows.items():
                        next_offset = offset+del_size
                        file_end = file_table.get(file_id, next_offset)
                        if next_offset >= file_end: # pragma: no cover
                            val_fp, __i, __o = f_get_val_fp(fp, file_id, max_fp=128)
                            file_table[file_id] = offset = max(offset, 0)
                            val_fp.seek(offset)
                            val_fp.truncate()
                            files_obj.fsync(val_fp.fileno())

                            if verbose: # pragma: no cover
                                print(f'KILL K-row #file_id:{file_id} offset:{offset:,}:{file_end:,} tb:{file_table[file_id]:,}')

                            continue

                        io.write_key(key_fp, io.n_lines, '', file_id, offset, del_size, 0)
                        io.n_lines += 1

                        if verbose:
                            print(Style(f'{io.n_records}/{io.n_lines} DEAD #file_id:{file_id} offset:{offset:,}+{del_size:,} tb:{file_table[file_id]:,}', yellow=1))

            io.update_file_table()
            io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
            self.fsize = io.write_header(key_fp, truncate=True)
            print(f'[Done|{"M" if merge else "C"}] recycle ... size:{self.fsize:,} {io.n_records:,}/{io.n_lines:,}(old={old_lines:,}) tb:{len(io.file_table)}')

    def clear(self, agree:str='no', wait_sec:int=10, **kwargs) -> bool:
        """Delete all data and reset the database to an empty state.

        Args:
            agree (str, optional): Must be exactly ``'yes'`` to proceed. Defaults to ``'no'``.
            wait_sec (int, optional): Countdown in seconds before clearing, giving time to abort with Ctrl-C. Defaults to 10.
            **kwargs: Extra settings applied to the newly-created (empty) database.

        Returns:
            bool: True if the database was cleared, False otherwise.
        """
        if self.io._undo is not None and self.file_lock.mode == 'w':
            raise JValueError('cannot run inside transaction(): it is not reversible')

        if agree.lower() == 'yes':
            if wait_sec > 0:
                print(Style(f'!!! After {wait_sec}s, all the data will be cleared !!! (Ctrl-C to stop)', cyan=1, bold=1, underscore=1))
                for _ in range(wait_sec):
                    sleep(1)
                    print('.', end='', flush=True)
        else:
            print('make sure [agree=yes] to clear all data !')
            return False

        swap_id = remv_id = (int(time() * 1000 + randrange(1000)) * 2) % 1000
        file_table = {}
        with self.open(read_only=False, no_raise=True) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            io.update_file_table()
            file_table = io.file_table.copy()
            swap_id += io.swap_id % 2
            remv_id += io.remv_id % 2
            files_obj = self.files_obj
            f_get_group = self.f_get_group
            for grp_name in io.group_iter(key_fp):
                group_jdb = f_get_group(fp, grp_name)
                if isinstance(group_jdb, JDb) and files_obj.is_group(group_jdb.files_obj, grp_name):
                    group_jdb.clear(agree='yes', wait_sec=0)
                try:
                    files_obj.unlink_group(grp_name)
                except (NotImplementedError, TypeError, ValueError, IOError): # pragma: no cover
                    pass

            io.data_type        = kwargs.get('data_type', io._data_type)
            io.zip_type         = kwargs.get('zip_type', io._zip_type)
            io.key_limit        = kwargs.get('key_limit', io._key_limit)
            io.api_ver          = kwargs.get('api_ver', io.api_ver)
            io.min_value_size   = kwargs.get('min_value_size', io.min_value_size)
            io.max_file_size    = kwargs.get('max_file_size', io.max_file_size)
            io.index_size       = kwargs.get('index_size', io.index_size)
            io.reserved_rate    = kwargs.get('reserved_rate', io.reserved_rate)
            io._val_codec       = kwargs.get('val_codec', io._val_codec)
            io._key_codec       = kwargs.get('key_codec', io._key_codec)
            io.sync_id          = 0
            io.swap_id          = swap_id + 1
            io.remv_id          = remv_id + 1
            if io.notify_sink is not None:
                io.notify_sink.clear() # every key is gone; one Z says it best
                io.notify_sink[''] = ('Z', 0, 0, '')

            for file_id in file_table:
                if files_obj.VAL_remove(file_id):
                    print(f'\nremoved VAL file -> {file_id}') # pragma: no cover

            io.change_APIs(io.api_ver, io._data_type, io._zip_type, reset=True)
            io.write_header(key_fp, truncate=True)
            io.load_keys(key_fp, force=True)
            self.fsize = io.file_size

            try:
                files_obj.unlink_group(None)
            except (NotImplementedError, TypeError, ValueError, IOError): # pragma: no cover
                pass

        return True

    def resize_index_size(self, index_size:int=0, extra_size:int=8, min_ver:bool=True) -> int:
        """Rebuild the KEY file with a different index row size.
        
        Set ``index_size`` to the desired byte size, or let the method choose based on ``extra_size``

        Args:
            index_size (int, optional): Targeted byte allocation width constraint indicator. 0 forces dynamic scan configuration. Defaults to 0.
            extra_size (int, optional): Buffer allocation extension safety boundary width metrics. Defaults to 8.
            min_ver (bool, optional): Reset baseline synchronizations version markers indices. Defaults to True.

        Returns:
            int: Calculated final index padding dimension assigned across files structures.
        """
        if self.io._undo is not None and self.file_lock.mode == 'w':
            raise JValueError('cannot run inside transaction(): it is not reversible')

        extra_size = max(1, extra_size)
        with self.open(read_only=False) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            min_index_size = 64
            old_index_size = io.index_size

            io.seek(key_fp, 0)
            line = bytearray(old_index_size)
            for _row_id in range(io.n_lines):
                _size = key_fp.readinto(line)
                if _size == old_index_size:
                    row = line.strip(b'\n \x00')
                    min_index_size = max(min_index_size, len(row)+extra_size)

            print(f'resize_index_size(index_size={index_size}) index_size={old_index_size} check_size={min_index_size}')
            index_size = min_index_size if index_size == 0 else min(max(min_index_size, index_size), MAX_INDEX_SIZE)
            io.resize_keys(key_fp, index_size, min_ver=min_ver)
            self.fsize = io.file_size
            return io.index_size

    def change_KEY(self, KEY_type:str, api_ver:Optional[int]=None) -> bool:
        """Rebuild the KEY file with a different serialization format.
        
        ``KEY_type`` is a code like ``'J'`` (JSON), ``'S'`` (msgpack), ``'M'`` (MessagePack), ``'P'`` (pickle), or ``'Y'`` (YAML) or ``'U'`` (user codec)

        Args:
            KEY_type (str): The new KEY serialization code (e.g. ``'J'``, ``'L'``, ``'M'``, ``'S'``).
                ``'U'`` is only valid when the VAL codec is already ``'U'`` (i.e. the current
                data_type is ``J+U``, ``S+U``, or ``U+U``), since ``'U+<other>'`` combinations
                (e.g. ``'U+S'``) don't exist as a data_type.
            api_ver (Optional[int], optional): API version to use. Defaults to None (use current).

        Returns:
            bool: True if the KEY file was rebuilt, False otherwise.

        Raises:
            ValueError: If ``KEY_type`` is not a supported code, or if ``'U'`` is requested
                while the current VAL codec isn't already ``'U'``.

        Example:
            >>> jdb = JDb(data_type='J+J')
            >>> jdb.change_KEY('S')
            >>> print(jdb.data_type)
            S+J
        """
        if self.io._undo is not None and self.file_lock.mode == 'w':
            raise JValueError('cannot run inside transaction(): it is not reversible')

        KEY_type_u = KEY_type.upper()
        if KEY_type_u not in 'JUMLS':
            raise ValueError('KEY_type must be J|U|M|L|S')

        with self.open(read_only=True) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            if api_ver is None:
                api_ver = io.api_ver

            if not API_LATEST >= api_ver >= 0:
                raise JValueError('invalid API version')

            old_data_type_s = io.data_type_str
            if api_ver == io.api_ver and old_data_type_s.startswith(KEY_type_u):
                # same KEY type
                return False

            if KEY_type_u == 'U' and not old_data_type_s.endswith('+U'):
                raise ValueError(
                    "KEY_type 'U' requires the VAL codec to already be 'U' "
                    f"(data_type must already be J+U/S+U/U+U, got {old_data_type_s})")

            io, fp, key_fp, _chg = self.f_get_write_fp(fp)
            n_lines = io.n_lines
            data_type_s = KEY_type_u + old_data_type_s[1:]
            tmp_jdb = JDb(data_type=data_type_s, zip_type=io._zip_type, api_ver=api_ver, index_size=MIN_INDEX_SIZE, val_codec=io._val_codec, key_codec=io._key_codec)
            with tmp_jdb.open(read_only=False) as dst_fp:
                tmp_io, dst_fp, tmp_key_fp = tmp_jdb.f_get_fp(dst_fp)
                tmp_io.sync_id = io.sync_id
                io.seek(key_fp, 0)
                # calculate index size
                for row_id in range(n_lines):
                    row_info = io.read_key(key_fp, row_id)
                    if row_info:
                        tmp_io.write_key(tmp_key_fp, 0, *row_info)

                table = {}
                src_row_id = dst_row_id = 0
                size_diff = tmp_io.index_size - io.index_size
                if size_diff > 0:
                    table_size = min(n_lines, int(n_lines * size_diff / io.index_size) + 8)
                    io.seek(key_fp, 0)
                    while src_row_id < table_size:
                        row_info = io.read_key(key_fp, src_row_id)
                        if row_info:
                            table[src_row_id] = row_info

                        src_row_id += 1

                print(Style(f'!!! [{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{io.files_obj.get_KEY()}|{tmp_io.data_type_str}({tmp_io.zip_type_str}).{tmp_io.api_ver} (old={io.data_type_str}({io.zip_type_str}).{io.api_ver})] WAIT until KEY file is DONE!!! size:{io.index_size}->{tmp_io.index_size} buffer:{len(table)}/{n_lines}', cyan=1, bold=1, underscore=1))
                tmp_io.n_lines = n_lines
                while dst_row_id < n_lines:
                    if src_row_id < n_lines:
                        row_info = io.read_key(key_fp, src_row_id)
                        if row_info:
                            table[src_row_id] = row_info

                        src_row_id += 1

                    key_info = table.pop(dst_row_id, None)
                    if not key_info: # pragma: no cover
                        break

                    tmp_io.write_key(key_fp, dst_row_id, *key_info)
                    dst_row_id += 1

                key_fp.truncate()
                index_size = io.index_size = tmp_io.index_size
                io.change_APIs(tmp_io.api_ver, data_type=tmp_io._data_type, zip_type=tmp_io._zip_type, reset=False)
                io.window_size = max(1, int(KEY_FILE_BUF_SIZE / index_size))
                io.row_bytes = index_size - io.min_value_size * (1 + io.reserved_rate)
                io._n_lines = 0
                io.write_header(key_fp)
                self.fsize = io.file_size

            del tmp_jdb

        return True

    def upgrade(self, \
            folder:str='bak', \
            data_type:Union[str,int,None]=None, \
            zip_type:Union[str,int,None]=None, \
            fast_mode:bool=True, **kwargs) -> JDb:
        """Upgrade the database to a newer format and/or change serialization/compression.
        
        Creates a backup in ``folder``, then rebuilds the database with the new settings.

        Args:
            folder (str, optional): Folder used to hold the pre-upgrade backup. Defaults to 'bak'.
            data_type (Union[str, int, None], optional): New KEY/VAL serialization format. Defaults to None (unchanged).
                
                - "J+J" | KEY=JSON    | VAL=JSON
                - "J+M" | KEY=JSON    | VAL=Marshal
                - "J+P" | KEY=JSON    | VAL=Pickle
                - "J+S" | KEY=JSON    | VAL=msgpack (default)
                - "J+Y" | KEY=JSON    | VAL=YAML
                - "J+U" | KEY=JSON    | VAL=User
                - "S+J" | KEY=Msgpack | VAL=JSON
                - "S+M" | KEY=Msgpack | VAL=Marshal
                - "S+P" | KEY=Msgpack | VAL=Pickle
                - "S+S" | KEY=Msgpack | VAL=msgpack
                - "S+Y" | KEY=Msgpack | VAL=YAML
                - "S+U" | KEY=Msgpack | VAL=User
                - "L+J" | KEY=split   | VAL=Json
                - "M+M" | KEY=Marshal | VAL=Marshal
                - "U+U" | KEY=User    | VAL=User
            
            zip_type (Union[str, int, None], optional): New VAL compression type. Defaults to None (unchanged).
                
                - "no" = no compression for VAL. (default)
                - "gz" = gzip compression(9) for VAL.
                - "bz" = bz2 compression(9) for VAL.
                - "xz" = lzma compression for VAL.
                - "zs" = zstandard compression(22) for VAL.
                - "br" = brotli compression(6) for VAL.
                - "z1" = zstandard compression(6) for VAL.
                - "z2" = zstandard compression(11) for VAL.
                - "lz" = lz4 compression(0) for VAL.

            fast_mode (bool, optional): If True, copy raw bytes directly when the format is unchanged (faster). Defaults to True.
            **kwargs: Extra arguments passed through to :meth:`clone_to`.

        Returns:
            JDb: This database, after the upgrade.
        """
        io = self.io
        if zip_type is None:
            zip_type = io._zip_type

        if data_type is None:
            data_type = io._data_type

        if not folder:
            folder = 'bak'

        kwargs['api_ver'] = kwargs.get('api_ver', io.api_ver)
        kwargs['val_codec'] = kwargs.get('val_codec', io._val_codec)
        kwargs['key_codec'] = kwargs.get('key_codec', io._key_codec)
        path = self.files_obj.get_path(folder=folder)
        bak_jdb = JDb(path if path else None, data_type=data_type, zip_type=zip_type, **kwargs)
        bak_jdb = self.clone_to(bak_jdb, signal='b', data_type=data_type, zip_type=zip_type, fast_mode=fast_mode, **kwargs)

        with self.KEY_fopen(read_only=False) as key_fp_d:
            with bak_jdb.open(read_only=True):
                old_file_table = self.io.file_table
                bak_file_table = bak_jdb.io.file_table

                # update VAL file
                for file_id in bak_file_table:
                    val_fp_d = val_fp_s = None
                    try:
                        val_fp_d = self.files_obj.VAL_open(file_id, 'wb', buffering=VAL_FILE_BUF_SIZE)
                        try:
                            buf_size = VAL_FILE_BUF_SIZE
                            val_fp_s = bak_jdb.files_obj.VAL_open(file_id, 'rb', buffering=buf_size)
                            buf = bytearray(buf_size)
                            while buf_size == VAL_FILE_BUF_SIZE:
                                buf_size = val_fp_s.readinto(buf)
                                if buf_size > 0:
                                    val_fp_d.write(memoryview(buf)[:buf_size])
                                    print('.', end='', flush=True)

                            offset = val_fp_d.tell()
                            val_fp_d.truncate()

                            old_offset = old_file_table.get(file_id, -1)
                            if offset != old_offset:
                                print(f'\ntruncating VAL file -> {file_id} [{old_offset:,} -> {offset:,}]') # pragma: no cover

                        finally:
                            if val_fp_s is not None:
                                val_fp_s.close()

                    finally:
                        if val_fp_d is not None:
                            val_fp_d.flush()    # fsync() cannot see what is still buffered
                            self.files_obj.fsync(val_fp_d.fileno())
                            val_fp_d.close()

                for file_id,old_offset in old_file_table.items():
                    offset = bak_file_table.get(file_id, -1)
                    if offset < 0 and self.files_obj.VAL_remove(file_id):
                        print(f'\nremoving VAL file -> {file_id}') # pragma: no cover

                # update KEY file
                key_fp_s = None
                try:
                    if key_fp_d is None: # pragma: no cover
                        key_fp_d = self.files_obj.KEY_open('wb', buffering=0)
                    else:
                        key_fp_d.seek(0)
                    try:
                        buf_size = KEY_FILE_BUF_SIZE
                        key_fp_s = bak_jdb.files_obj.KEY_open('rb', buffering=buf_size)
                        buf = bytearray(buf_size)
                        while buf_size == KEY_FILE_BUF_SIZE:
                            buf_size = key_fp_s.readinto(buf)
                            if buf_size > 0:
                                key_fp_d.write(buf)
                                print('r', end='', flush=True) # pragma: no cover

                        key_fp_d.truncate()

                    finally:
                        if key_fp_s is not None:
                            key_fp_s.close()

                finally:
                    if key_fp_d is not None:
                        self.files_obj.fsync(key_fp_d.fileno())
                        key_fp_d.close()

            # unsync
            self._cache.clear()
            try:
                self.files_obj.unlink_group(None)
            except (NotImplementedError, TypeError, ValueError, IOError): # pragma: no cover
                pass

            io = self.io
            io.init_APIs(None, reset=True)
            return self

    def restore(self, folder:str='bak', fast_mode:bool=True, **kwargs) -> JDb:
        """Restore from a backup created by :meth:`backup` or :meth:`upgrade`.
        
        Replaces the current database with the backup files from ``folder``.

        Args:
            folder (Union[str, JDb]): Backup folder path, or a JDb pointing at the backup. Defaults to 'bak'.
            fast_mode (bool, optional): If True, copy raw bytes directly when the format is unchanged (faster). Defaults to True.
            **kwargs: Extra arguments passed through to :meth:`clone_to`.

        Returns:
            JDb: This database, after being restored.

        Raises:
            ValueError: If the backup folder doesn't exist.
            TypeError: If ``folder`` is not a valid path or JDb.

        Example:
            >>> jdb = JDb('example.jdb')
            >>> jdb.restore(folder='bak')
        """
        if isinstance(folder, JDb):
            jdb = folder

        elif isinstance(folder, str):
            if not folder:
                folder = 'bak'

            path = self.files_obj.get_path(folder)
            if not path or not path_exists(path):
                raise ValueError

            jdb = JDb(path)

        else:
            raise TypeError

        return jdb.clone_to(self, signal='r', fast_mode=fast_mode, **kwargs)

    def backup(self, \
            folder:Optional[str]=None, \
            data_type:Union[str,int,None]=None, \
            zip_type:Union[str,int,None]=None, \
            fast_mode:bool=True, **kwargs) -> JDb:
        """Create a backup copy of the database (optionally with different format).
        
        If ``data_type`` or ``zip_type`` is specified, the backup uses the new format.

        Args:
            folder (Optional[str], optional): Destination folder for the backup. Defaults to None.
            data_type (Union[str, int, None], optional): Override the KEY/VAL serialization format. Defaults to None.
                
                - "J+J" | KEY=JSON    | VAL=JSON
                - "J+M" | KEY=JSON    | VAL=Marshal
                - "J+P" | KEY=JSON    | VAL=Pickle
                - "J+S" | KEY=JSON    | VAL=msgpack (default)
                - "J+Y" | KEY=JSON    | VAL=YAML
                - "S+J" | KEY=Msgpack | VAL=JSON
                - "S+M" | KEY=Msgpack | VAL=Marshal
                - "S+P" | KEY=Msgpack | VAL=Pickle
                - "S+S" | KEY=Msgpack | VAL=msgpack
                - "S+Y" | KEY=Msgpack | VAL=YAML
                - "L+J" | KEY=split   | VAL=Json
                - "M+M" | KEY=Marshal | VAL=Marshal

            zip_type (Union[str, int, None], optional): Override the VAL compression type. Defaults to None.

                - "no" = no compression for VAL. (default)
                - "gz" = gzip compression(9) for VAL.
                - "bz" = bz2 compression(9) for VAL.
                - "xz" = lzma compression for VAL.
                - "zs" = zstandard compression(22) for VAL.
                - "br" = brotli compression(6) for VAL.
                - "z1" = zstandard compression(6) for VAL.
                - "z2" = zstandard compression(11) for VAL.
                - "lz" = lz4 compression(0) for VAL.

            fast_mode (bool, optional): If True, copy raw bytes directly when the format is unchanged (faster). Defaults to True.
            **kwargs: Extra arguments passed through to :meth:`clone_to`.

        Returns:
            JDb: The newly created backup database.

        Example:
            >>> jdb = JDb('example.jdb', data_type='J+M', zip_type='gz')
            >>> jdb += {f'key{v}':list(range(v)) for v in range(100)}
            >>> bak_jdb = jdb.backup(folder='bak', data_type='S+S', zip_type='br')
            >>> print(bak_jdb.date_type, bak_jdb.zip_type)
            S+S br
        """
        if zip_type is None:
            zip_type = self.io._zip_type

        if data_type is None:
            data_type = self.io._data_type

        if not folder:
            folder = 'bak'

        path = self.files_obj.get_path(folder) or None
        target_jdb = JDb(path if path else None, zip_type=zip_type, data_type=data_type, **kwargs)
        return self.clone_to(target_jdb, data_type=data_type,  zip_type=zip_type, fast_mode=fast_mode, **kwargs)

    def clone_to(self, target:Union[JDb,JFilesBase,str], \
            signal:str='.', \
            fast_mode:bool=True, \
            max_file_size:Optional[int]=None, \
            min_value_size:Optional[int]=None, \
            index_size:Optional[int]=None, \
            reserved_rate:Optional[float]=None, \
            data_type:Union[str,int,None]=None, \
            zip_type:Union[str,int,None]=None, \
            cache_limit:int=0, \
            api_ver:Optional[int]=None, \
            val_codec:Optional[Any]=None, \
            key_codec:Optional[Any]=None, \
            with_hidden:bool=True, **kwargs) -> JDb:

        """Copy the entire database to a new target with optional format/config changes.

        ``target`` can be a file path, a :class:`JFilesBase` object, or an existing :class:`JDb` to overwrite.

        Groups are copied according to who owns their storage:

        * An **owned** group (one living in this database's own group namespace,
          per :meth:`JFilesBase.is_group`) is recreated under the target and
          cloned recursively, so the copy is independent of the source.
        * A **foreign** group (a separate database merely referenced by this one)
          is re-referenced, not duplicated -- the target ends up pointing at the
          very same database. Writes through either parent are therefore visible
          to both, and copying a parent never silently duplicates a database it
          does not own.

        Args:
            target (Union[JDb, JFilesBase, str]): Destination path, :class:`JFilesBase`, or an existing :class:`JDb` to overwrite.
            signal (str, optional): Character printed as a progress indicator while copying. Defaults to '.'.
            fast_mode (bool, optional): If True, copy raw bytes directly when the format is unchanged (faster). Defaults to True.
            max_file_size (Optional[int], optional): Maximum size of each VAL file in the destination. Defaults to None.
            min_value_size (Optional[int], optional): Minimum padded value size in the destination. Defaults to None.
            index_size (Optional[int], optional): Row size (bytes) of the destination KEY file. Defaults to None.
            reserved_rate (Optional[float], optional): Extra space reserved when padding values in the destination. Defaults to None.
            data_type (Union[str, int, None], optional): KEY/VAL serialization format for the destination. Defaults to None.
                
                - "J+J" | KEY=JSON    | VAL=JSON
                - "J+M" | KEY=JSON    | VAL=Marshal
                - "J+P" | KEY=JSON    | VAL=Pickle
                - "J+S" | KEY=JSON    | VAL=msgpack (default)
                - "J+Y" | KEY=JSON    | VAL=YAML
                - "S+J" | KEY=Msgpack | VAL=JSON
                - "S+M" | KEY=Msgpack | VAL=Marshal
                - "S+P" | KEY=Msgpack | VAL=Pickle
                - "S+S" | KEY=Msgpack | VAL=msgpack
                - "S+Y" | KEY=Msgpack | VAL=YAML
                - "L+J" | KEY=split   | VAL=Json
                - "M+M" | KEY=Marshal | VAL=Marshal
          
            zip_type (Union[str, int, None], optional): VAL compression type for the destination. Defaults to None.
            
                - "no" = no compression for VAL. (default)
                - "gz" = gzip compression(9) for VAL.
                - "bz" = bz2 compression(9) for VAL.
                - "xz" = lzma compression for VAL.
                - "zs" = zstandard compression(22) for VAL.
                - "br" = brotli compression(6) for VAL.
                - "z1" = zstandard compression(6) for VAL.
                - "z2" = zstandard compression(11) for VAL.
                - "lz" = lz4 compression(0) for VAL.

            cache_limit (int, optional): Maximum number of records cached in memory in the destination. Defaults to 0.
            api_ver (Optional[int], optional): API version to use for the destination. Defaults to None.
            val_codec (Optional[JIoVAL_U], optional): Per-instance VAL codec for 'U' data types
                (J+U, S+U, U+U), e.g. a different encryption key per JDb instance. Must already
                be registered via ``JIoVAL_U().register(dumps, loads)``. Defaults to the
                process-wide codec set by ``register_user_val_codec()``.
            key_codec (Optional[JIoKEY_U], optional): Per-instance KEY codec for the 'U+U'
                data type. Analogous to ``val_codec`` but for the row index. Defaults to the
                process-wide codec set by ``register_user_key_codec()``.
            with_hidden (bool, optional): Copy records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to True, because a clone must
                be faithful -- :meth:`backup`, :meth:`restore` and
                :meth:`upgrade` all rely on it. Pass False to produce a
                sanitized copy with all hidden bookkeeping stripped; the
                setting propagates into owned groups.
            **kwargs: Extra settings passed through to the destination :class:`JIo`.

        Returns:
            JDb: The destination database.

        Raises:
            TypeError: If ``target`` is not a valid path, :class:`JFilesBase`, or :class:`JDb`.
        """
        if isinstance(target, JDb):
            jdb = target
            if self is jdb:
                return self

        elif isinstance(target, (str, JFilesBase)):
            jdb = JDb(target)

        else:
            raise TypeError('cannot create JDb')

        with self.open(read_only=True) as src_fp:
            _index_size = 64
            src_io, src_fp, key_fp_s = self.f_get_fp(src_fp)
            src_index_size = src_io.index_size
            src_io.seek(key_fp_s, 0)
            src_line = bytearray(src_index_size)
            for _row_id in range(src_io.n_records):
                _size = key_fp_s.readinto(src_line)
                if _size == src_index_size:
                    row = src_line.rstrip(b'\n \x00')
                    _index_size = max(_index_size, len(row)+2)

            if index_size is None:
                index_size = _index_size
            else:
                index_size = max(index_size, _index_size)

            index_size = ((index_size >> 3) << 3) + (8 if index_size & 0x7 else 0)
            with jdb.open(read_only=False, no_raise=True) as dst_fp:
                dst_io, dst_fp, key_fp_d = jdb.f_get_fp(dst_fp)

                if isinstance(target, JDb):
                    max_file_size = dst_io.max_file_size if max_file_size is None else max_file_size
                    min_value_size = dst_io.min_value_size if min_value_size is None else min_value_size
                    index_size = dst_io.index_size if index_size is None else index_size
                    reserved_rate = dst_io.reserved_rate if reserved_rate is None else reserved_rate
                    zip_type = dst_io._zip_type if zip_type is None else zip_type
                    data_type = dst_io._data_type if data_type is None else data_type
                    api_ver = dst_io.api_ver if api_ver is None else api_ver
                    val_codec = dst_io._val_codec if val_codec is None else val_codec
                    key_codec = dst_io._key_codec if key_codec is None else key_codec

                else:
                    max_file_size = src_io.max_file_size if max_file_size is None else max_file_size
                    min_value_size = src_io.min_value_size if min_value_size is None else min_value_size
                    index_size = src_io.index_size if index_size is None else index_size
                    reserved_rate = src_io.reserved_rate if reserved_rate is None else reserved_rate
                    zip_type = src_io._zip_type if zip_type is None else zip_type
                    data_type = src_io._data_type if data_type is None else data_type
                    api_ver = src_io.api_ver if api_ver is None else api_ver
                    val_codec = src_io._val_codec if val_codec is None else val_codec
                    key_codec = src_io._key_codec if key_codec is None else key_codec

                old_file_table = dst_io.file_table.copy()

                dst_files_obj = jdb.files_obj
                for key in tuple(dst_io.groups):
                    group = jdb.f_get_group(dst_fp, key)
                    if isinstance(group, JDb) and dst_files_obj.is_group(group.files_obj, key):
                        group.clear(agree='yes', wait_sec=0)

                rand_id = (int(time() * 1000 + randrange(1000))) % 1000 + 1
                swap_id = rand_id * 2 + dst_io.swap_id % 2 + 1
                remv_id = rand_id * 2 + dst_io.remv_id % 2 + 1
                sync_id = dst_io.sync_id if dst_io.file_table else 0

                dst_io = jdb.io = JIo(
                            files_obj=dst_io.files_obj.copy(), # due to JNetFiles
                            data_type=data_type,
                            zip_type=zip_type,
                            key_limit=dst_io._key_limit,
                            api_ver=api_ver,
                            index_size=index_size,
                            sync_id=sync_id,
                            swap_id=swap_id,
                            remv_id=remv_id,
                            max_file_size=max_file_size,
                            min_value_size=min_value_size,
                            reserved_rate=reserved_rate,
                            key_codec=key_codec,
                            val_codec=val_codec)

                dst_io.change_APIs(api_ver, dst_io._data_type, dst_io._zip_type)
                dst_io.write_header(key_fp_d, truncate=True)
                fast_mode = fast_mode and dst_io._data_type == src_io._data_type and dst_io._zip_type == src_io._zip_type
                src_io_read_value = src_io.read_value
                src_io_unpad = src_io.unpad
                src_decode_row = self._decode_row
                src_get_val_fp = self.f_get_val_fp
                src_get_group = self.f_get_group
                src_files_obj = self.files_obj

                dst_io_write_key = dst_io.write_key
                dst_io_pad = dst_io.pad
                dst_encode_row = jdb._encode_row
                dst_groups = dst_io.groups
                dst_files_obj = jdb.files_obj
                dst_create_jdb = jdb.create_jdb
                dst_write = jdb.f_write
                # dst_file_table = dst_io.file_table
                dst_val_fp = None
                dst_groups.clear()
                dst_io.file_table.clear()
                dst_file_id = dst_offset = dst_io.max_vfiles = 0
                dst_max_file_size = dst_io.max_file_size

                if signal:
                    print(signal, end='', flush=True)

                for (key, file_id, offset, row_size, val_size, _ver, cdays, mdays, ttl, kflags) in src_io.KEY_iter(key_fp_s, 0, src_io.n_records):
                    if signal and ((dst_io.n_records + 1) % 1000) == 0:
                        print(signal, end='', flush=True)

                    if not with_hidden and kflags & KF_HIDDEN:
                        continue

                    if kflags & KF_GROUP:
                        src_group = src_get_group(src_fp, key)
                        if isinstance(src_group, JDbReader) and src_files_obj.is_group(src_group.files_obj, key):
                            dst_group = dst_create_jdb(KEY_file=dst_files_obj.add_group(key))
                            dst_write(dst_fp, key, dst_group, overwrite=True, flags=0)
                            src_group.clone_to(dst_group,
                                signal=signal,
                                fast_mode=fast_mode,
                                max_file_size=max_file_size,
                                min_value_size=min_value_size,
                                index_size=index_size,
                                reserved_rate=reserved_rate,
                                data_type=data_type,
                                zip_type=zip_type,
                                cache_limit=cache_limit,
                                api_ver=api_ver,
                                key_codec=key_codec,
                                val_codec=val_codec,
                                with_hidden=with_hidden, **kwargs)
                        else: # pragma: no cover
                            dst_write(dst_fp, key, src_group, overwrite=True, flags=0)

                        continue

                    if row_size == 0:
                        try:
                            val = src_decode_row(file_id, offset, key, val_size)

                        except: # pragma: no cover
                            print(Style(f'Skip to read value {key} file_id:{file_id}+{offset} size:{val_size}/{row_size}', yellow=1))
                            continue

                        if fast_mode:
                            dst_io.n_lines += 1 # before write key
                            file_id_d = file_id
                            offset_d = offset
                            val_size_d = val_size
                            row_size_d = 0
                        else:
                            file_id_d, offset_d, val_size_d = dst_encode_row(key, val)
                            dst_io.n_lines += 1 # before write key
                            if file_id_d >= 0:
                                row_size_d = 0

                            else:
                                data = offset_d
                                val_size_d = len(data)
                                data_d = dst_io_pad(data, max_size=0)
                                req_size = len(data_d)
                                if dst_val_fp is None:
                                    dst_file_id = dst_offset = 0
                                    dst_val_fp = dst_files_obj.VAL_open(dst_file_id, 'wb', buffering=VAL_FILE_BUF_SIZE)

                                elif dst_offset+req_size > dst_max_file_size:
                                    dst_io.file_table[dst_file_id] = dst_offset
                                    dst_val_fp.close()
                                    dst_io.max_vfiles += 1
                                    dst_file_id += 1
                                    dst_offset = 0
                                    dst_val_fp = dst_files_obj.VAL_open(dst_file_id, 'wb', buffering=VAL_FILE_BUF_SIZE)

                                file_id_d = dst_file_id
                                offset_d = dst_offset
                                row_size_d = dst_val_fp.write(data_d)
                                dst_offset += row_size_d

                    else:
                        val_fp, __i, __o  = src_get_val_fp(src_fp, file_id, max_fp=128)
                        if fast_mode:
                            val_fp.seek(offset)
                            if val_size > 0:
                                data = val_fp.read(val_size)
                            else: # pragma: no cover
                                data = val_fp.read(row_size)
                                data = src_io_unpad(data)

                            dst_io.n_lines += 1  # before write key
                            if not data: # pragma: no cover
                                file_id_d, offset_d, val_size_d = dst_encode_row(key, None)
                                row_size_d = 0
                            else:
                                val_size_d = len(data)
                                data_d = dst_io_pad(data, max_size=0)
                                req_size = len(data_d)
                                if dst_val_fp is None:
                                    dst_file_id = dst_offset = 0
                                    dst_val_fp = dst_files_obj.VAL_open(dst_file_id, 'wb', buffering=VAL_FILE_BUF_SIZE)

                                elif dst_offset+req_size > dst_max_file_size:
                                    dst_io.file_table[dst_file_id] = dst_offset
                                    dst_val_fp.close()
                                    dst_io.max_vfiles += 1
                                    dst_file_id += 1
                                    dst_offset = 0
                                    dst_val_fp = dst_files_obj.VAL_open(dst_file_id, 'wb', buffering=VAL_FILE_BUF_SIZE)

                                file_id_d = dst_file_id
                                offset_d = dst_offset
                                row_size_d = dst_val_fp.write(data_d)
                                dst_offset += row_size_d
                        else:
                            try:
                                val = src_io_read_value(val_fp, offset, row_size, val_size)
                                file_id_d, offset_d, val_size_d = dst_encode_row(key, val)

                            except: # pragma: no cover
                                print(Style(f'Skip to read value {key} file_id:{file_id}+{offset} size:{val_size}/{row_size}', yellow=1))
                                continue

                            dst_io.n_lines += 1  # before write key
                            if file_id_d >= 0:
                                row_size_d = 0
                            else:
                                data = offset_d
                                val_size_d = len(data)
                                data_d = dst_io_pad(data, max_size=0)
                                req_size = len(data_d)
                                if dst_val_fp is None:
                                    dst_file_id = dst_offset = 0
                                    dst_val_fp = dst_files_obj.VAL_open(dst_file_id, 'wb', buffering=VAL_FILE_BUF_SIZE)

                                elif dst_offset+req_size > dst_max_file_size:
                                    dst_io.file_table[dst_file_id] = dst_offset
                                    dst_val_fp.close()
                                    dst_io.max_vfiles += 1
                                    dst_file_id += 1
                                    dst_offset = 0
                                    dst_val_fp = dst_files_obj.VAL_open(dst_file_id, 'wb', buffering=VAL_FILE_BUF_SIZE)

                                file_id_d = dst_file_id
                                offset_d = dst_offset
                                row_size_d = dst_val_fp.write(data_d)
                                dst_offset += row_size_d

                    dst_row_id = dst_io.n_records
                    dst_sync_id = dst_io.sync_id
                    dst_io_write_key(key_fp_d, dst_row_id, key, file_id_d, offset_d, row_size_d, val_size_d, dst_sync_id, cdays, mdays, ttl, flags=kflags)
                    dst_io.key_table.set(key, dst_row_id, kflags|KF_EXCL)
                    dst_io.sync_id = (dst_sync_id + 1) & 0X_7FF_FFFF_FFFF
                    dst_io.n_records += 1

                if dst_val_fp is not None:
                    dst_io.file_table[dst_file_id] = dst_offset
                    dst_val_fp.close()
                    dst_io.max_vfiles += 1

                key_fp_d.truncate()
                jdb.fsize = dst_io.file_size = 0
                files_obj = jdb.files_obj
                for file_id,old_offset in old_file_table.items():
                    offset = dst_io.file_table.get(file_id, -1)
                    if offset < 0:
                        if files_obj.VAL_remove(file_id):
                            print(f'\nremoving VAL file -> {file_id}')

                        continue

                    if offset < old_offset: # pragma: no cover
                        print(f'\ntruncating VAL file -> {file_id} [{old_offset:,} -> {offset:,}]')
                        # val_fp, __i, __o = jdb.f_get_val_fp(dst_fp, file_id, max_fp=128)
                        # dst_io.file_table[file_id] = offset  # f_get_val_fp reloads it from disk
                        # val_fp.seek(offset)
                        # val_fp.truncate()
                        # files_obj.fsync(val_fp.fileno())

                if src_io.swap_id == dst_io.swap_id:
                    dst_io.swap_id += (rand_id + 1)

                if src_io.remv_id == dst_io.remv_id:
                    dst_io.remv_id += (rand_id + 1)

        return jdb

    def set_key_flags(self, \
            key:Union[str,Any]=None,\
            flags:Optional[Union[str,int,JKeyFlag]]=None,\
            read_only:Optional[bool]=None,\
            append_only:Optional[bool]=None,\
            no_cache:Optional[bool]=None,\
            no_revert:Optional[bool]=None,\
            no_delete:Optional[bool]=None,\
            hidden:Optional[bool]=None,\
            user0:Optional[bool]=None,\
            user1:Optional[bool]=None,\
            user2:Optional[bool]=None,\
            user3:Optional[bool]=None,
            ttl:Optional[Union[int,float,timedelta]]=None) -> Dict[str,Tuple[int,Union[int,float]]]:

        """Set or clear :class:`JKeyFlag` bits on every record matching ``key``.

        Only the KEY index rows are rewritten; values are never touched and no
        row is allocated. Each keyword is tri-state: ``True`` sets the bit,
        ``False`` clears it, ``None`` (the default) leaves it as it is, so
        several flags can be adjusted in one pass without disturbing the rest.

        This is a privileged operation: it deliberately ignores
        :attr:`JKeyFlag.READ_ONLY` and :attr:`JKeyFlag.APPEND_ONLY`, because it
        is the only way to unlock a record again.
        :attr:`JKeyFlag.GROUP` is derived from the stored value and is always
        preserved. Records living inside a group (``'grp:::name'``) are routed
        to that group's own index. Stops early on SIGINT, returning whatever it
        managed to write.

        Overrides :meth:`JDbReader.set_key_flags`, which always raises.

        Args:
            key (Union[str, Any], optional): Selector accepted by
                :meth:`JDbKey.item_iter` -- key name, ``'grp:::name'``, row index,
                version, slice, date, ``Condition``, ``re.Pattern``, callable
                or iterable. ``None`` matches every record. Defaults to None.
            flags (Optional[Union[str, int, JKeyFlag]], optional): Flags to apply
                before the per-flag keywords below, which override it. A
                ``chmod``-style string is *relative* -- ``'ra'`` sets READ_ONLY and
                APPEND_ONLY, ``'+h-c'`` sets HIDDEN and clears NO_CACHE, and any
                flag not named keeps its current value. An ``int``/:class:`JKeyFlag`
                is *absolute*: the record ends up with exactly those bits.
                Defaults to None.
            read_only (Optional[bool], optional): Toggle
                :attr:`JKeyFlag.READ_ONLY`. Defaults to None.
            append_only (Optional[bool], optional): Toggle
                :attr:`JKeyFlag.APPEND_ONLY`. Defaults to None.
            no_cache (Optional[bool], optional): Toggle
                :attr:`JKeyFlag.NO_CACHE`. Defaults to None.
            no_revert (Optional[bool], optional): Toggle
                :attr:`JKeyFlag.NO_REVERT`. Defaults to None.
            no_delete (Optional[bool], optional): Toggle :attr:`JKeyFlag.NO_DELETE`,
                which blocks deletion while still allowing updates.
            hidden (Optional[bool], optional): Toggle :attr:`JKeyFlag.HIDDEN`.
                Passing this makes the selector match hidden records too, so a
                record can always be un-hidden again. Defaults to None.
            user0 (Optional[bool], optional): Toggle :attr:`JKeyFlag.USER0`,
                which carries no engine behaviour. Defaults to None.
            user1 (Optional[bool], optional): Toggle :attr:`JKeyFlag.USER1`. Defaults to None.
            user2 (Optional[bool], optional): Toggle :attr:`JKeyFlag.USER2`. Defaults to None.
            user3 (Optional[bool], optional): Toggle :attr:`JKeyFlag.USER3`. Defaults to None.
            ttl (Optional[int|float|timedelta], optional): Lifetime from the record's *modified*
                stamp: an ``int`` counts days (clamped to :data:`MAX_TTL_DAYS`),
                a ``float`` counts days so a fraction falls through to minutes
                (``0.25`` is 6 hours), and a ``timedelta`` is taken as it stands.
                Anything under a day is stored to the minute, anything longer is
                rounded up to whole days. ``0`` removes the TTL and restores the
                wide 22-bit modified-delta layout; ``None`` (the default) leaves
                it as it is. Defaults to None.

        Returns:
            Dict[str, Tuple[int, Union[int, float]]]: ``{key: (new_flags, new_ttl)}``
            for the records that actually changed, ``new_ttl`` counted in days --
            an ``int`` for a whole-day TTL, a ``float`` below ``1.0`` for a minute
            one. Records already holding the requested flags and TTL are omitted.

        Example:
            >>> jdb.set_key_flags('audit/2026-08', append_only=True, no_revert=True)
            {'audit/2026-08': (20, 0)}
            >>> jdb.set_key_flags(re.compile(r'^blob/'), no_cache=True)
            {'blob/model.bin': (8, 0), 'blob/index.bin': (8,0)}
            >>> jdb.set_key_flags('audit/2026-08', append_only=False)
            {'audit/2026-08': (16, 0)}
        """
        set_mask, clr_mask = conv_to_key_flags(flags) if isinstance(flags, str) else (0, 0)
        if flags is not None and not isinstance(flags, str):
            # an int/JKeyFlag is absolute: set what it names, clear everything else
            set_mask = WRITABLE_FLAG_MASK & max(int(flags or 0), 0)
            clr_mask = WRITABLE_FLAG_MASK & ~set_mask

        for _want, _bit in zip((read_only, append_only, no_cache, no_revert, no_delete, hidden, user0, user1, user2, user3, ttl),
                (KF_READ_ONLY, KF_APPEND_ONLY, KF_NO_CACHE, KF_NO_REVERT, KF_NO_DELETE, KF_HIDDEN, KF_USER0, KF_USER1, KF_USER2, KF_USER3, KF_EXPIRE)):

            if _want is not None:
                if _want:
                    set_mask |= int(_bit)
                else:
                    clr_mask |= int(_bit)

        # clamp once here, or the returned ttl would disagree with the stored one
        new_ttl_arg = (0 if ttl is None or ttl <= 0 else min(ttl, MAX_TTL_DAYS)) if ttl.__class__ is int else max(0, conv_ttl(ttl))
        if set_mask or clr_mask:
            pending = {}    # own records:  key -> new_flags
            deferred = {}   # group records: grp_name -> {sub_key: new_flags}
            for _key,(_row_id, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, old_ttl, old_kflags, _mdate, _cdate) in self.keys.item_iter(key):
                new_kflags = ((old_kflags | set_mask) & ~clr_mask) & WRITABLE_FLAG_MASK | (old_kflags & DERIVED_FLAG_MASK)
                new_ttl = old_ttl if ttl is None else new_ttl_arg
                if new_kflags != old_kflags or old_ttl != new_ttl:
                    new_kflags = (new_kflags | KF_EXPIRE) if new_ttl > 0 else (new_kflags & ~KF_EXPIRE)
                    idx = _key.find(SEP_SYM)
                    if idx >= 0:
                        deferred.setdefault(_key[:idx], {})[_key[idx+SEP_LEN:]] = (new_kflags, new_ttl)
                    else:
                        pending[_key] = (new_kflags, new_ttl)

            matched_keys = {}
            if pending:
                has_SIGINT = self.file_lock.has_SIGINT
                with self.open(read_only=False) as fp:
                    f_write_key = self.f_write_key
                    for _key,(new_kflags,new_ttl) in pending.items():
                        if has_SIGINT():
                            break

                        if f_write_key(fp, _key, new_kflags, ttl=new_ttl):
                            matched_keys[_key] = (new_kflags, new_ttl)

            for grp_name,sub_keys in deferred.items():
                # copy=False: we need the live child handle, not a snapshot of it
                group_jdb = self.get(grp_name, None, copy=False)
                if isinstance(group_jdb, JDbReader):
                    for _key,(new_kflags,new_ttl) in group_jdb.set_key_flags(
                            list(sub_keys), flags=flags,
                            read_only=read_only, append_only=append_only,
                            no_cache=no_cache, no_revert=no_revert, hidden=hidden,
                            user0=user0, user1=user1, user2=user2, user3=user3, ttl=ttl).items():
                        matched_keys[grp_name + SEP_SYM + _key] = (new_kflags,new_ttl)

            return matched_keys

        return {}

    def set_link(self, key:str, target:str) -> bool:
        """Point ``key`` at ``target`` as a symbolic link.

        The link stores ``target``'s path and carries :attr:`JKeyFlag.LINK`.
        A target may be

        * a plain record -- ``jdb.set_link('latest', 'report/2026-08')``
        * a group, i.e. a link to a folder -- ``jdb.set_link('cur', 'archive')``
        * a record inside a group, nested to any depth --
          ``jdb.set_link('cur', 'archive:::2026-08')``

        Targets are resolved relative to the database that owns the link, so
        ``jdb.set_link('archive:::latest', 'x')`` creates the link *inside*
        ``archive`` and resolves ``x`` there too.

        Reads and writes through ``key`` are forwarded to ``target``. A link to
        a folder reads as the group handle, so ``jdb[link][name]`` works;
        assigning a value straight to such a link is refused, because that
        would destroy a child database. Deleting ``key`` removes the link
        alone; deleting ``target`` leaves the link dangling, and a dangling link
        reads as ``None`` -- :meth:`get_link` still reports the path it points
        at, which is how you tell it apart from a record storing ``None``.

        The one invariant enforced here is that **links never nest**: no
        component of ``target`` may itself be a link. That keeps resolution
        bounded by the path length, with no loop detection or depth limit --
        and it is why a folder link is not traversable as a path component
        (``jdb['cur:::2026-08']`` does not resolve; use ``jdb['cur']['2026-08']``).

        Replacing an existing record with a link is allowed and discards the
        old value, unless that record is a group or is locked by
        :attr:`JKeyFlag.READ_ONLY` / :attr:`JKeyFlag.APPEND_ONLY`.

        Args:
            key (str): The link's own key. May be a ``'grp:::name'`` path.
            target (str): The path the link points at, relative to the database
                that ends up owning the link. Must already exist.

        Returns:
            bool: ``True`` if the link was written, ``False`` if it was refused
            or already pointed at ``target``.

        Raises:
            KeyError: If ``target`` does not exist, or ``key`` == ``target``.
            TypeError: If any component of ``target`` is itself a link, if a
                non-final component is not a group, or if ``key`` names a group.

        Example:
            >>> jdb['report/2026-08'] = {'rows': 12}
            >>> jdb.set_link('latest', 'report/2026-08')
            True
            >>> jdb['latest']
            {'rows': 12}
            >>> jdb['latest'] = {'rows': 13}          # writes through
            >>> jdb['report/2026-08']
            {'rows': 13}
            >>> archive = jdb.add_group('archive')
            >>> archive['2026-08'] = [1, 2]
            >>> jdb.set_link('cur', 'archive:::2026-08')
            True
            >>> jdb['cur']
            [1, 2]
            >>> jdb.set_link('folder', 'archive')     # link to a folder
            True
            >>> jdb['folder']['2026-08']
            [1, 2]
            >>> del jdb['latest']                     # removes the link only
            >>> jdb['report/2026-08']
            {'rows': 13}
        """
        key = str(key) if not isinstance(key, str) else key
        target = str(target) if not isinstance(target, str) else target
        if key == target:
            raise JKeyError(f'link[{key}] cannot point at itself')

        idx = key.find(SEP_SYM)
        if idx >= 0:
            # the link belongs to the group, and so does its target
            group_jdb = self.get(key[:idx], None)
            if not isinstance(group_jdb, JDb):
                raise JKeyError(f'link[{key}] has no group[{key[:idx]}]')

            return group_jdb.set_link(key[idx+SEP_LEN:], target)

        with self.open(read_only=False) as fp:
            kind, obj, rest = self.f_link_step(fp, key, target)
            while kind == 'descend':
                with obj.open(read_only=True) as grp_fp:
                    kind, obj, rest = obj.f_link_step(grp_fp, key, rest)

            io, fp, key_fp = self.f_get_fp(fp)
            key_table = io.key_table
            row = key_table.get(key, -1, fp=key_fp)
            old_kflags = 0
            if io.n_records > row >= 0:
                _key, o_file_id, o_offset, o_row_size, o_val_size, _ver, _cd, _md, _tl, old_kflags = io.read_key(key_fp, row)
                if old_kflags & KF_GROUP:
                    raise JTypeError(f'key[{key}] is a group and cannot become a link')

                if old_kflags & WRITE_LOCK_MASK or old_kflags & KF_LINK and target == self._f_decode_value(fp, key, o_file_id, o_offset, o_row_size, o_val_size):
                    return False

            if old_kflags & KF_LINK:
                self.f_delete(fp, key, read_value=False, key_flags=KF_QUIET)

            self._cache.pop(key, None)
            if not self.f_write(fp, key, target, key_flags=old_kflags & WRITABLE_FLAG_MASK, overwrite=True):
                return False # pragma: no cover

            row = key_table.get(key, -1, fp=key_fp)
            _key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, new_kflags = io.read_key(key_fp, row)
            new_kflags = (new_kflags & WRITABLE_FLAG_MASK) | KF_LINK
            io.write_key(key_fp, row, key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, flags=new_kflags)
            new_kflags = (new_kflags | KF_EXPIRE) if ttl > 0 else (new_kflags & ~KF_EXPIRE)
            key_table.set(key, row, new_kflags)
            io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
            self._cache.pop(key, None)
            return True

    def setdefault(self, key:str, val:Any, key_flags:Optional[Union[str,int,JKeyFlag]]=None):
        """Set ``key`` to ``val`` only if ``key`` does not already exist.

        Args:
            key (str): The record key.
            val (Any): The default value to insert if the key is missing.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional):
                :class:`JKeyFlag` bits for the new record. A ``chmod``-style
                string such as ``'ra'`` or ``'+h'`` sets the named flags; an
                ``int``/:class:`JKeyFlag` sets exactly those bits. Applied only
                when the record is actually created -- if ``key`` already exists
                this is ignored, along with ``val``. Defaults to None.

        Returns:
            bool: ``True`` if this call created the record, ``False`` if it was
            already there.
        """
        with self.open(read_only=True) as fp:
            if key not in self.io.key_table:
                return self.f_write(fp, key, val, key_flags=key_flags)

        return False

    def set(self, key:str, val:Any, \
            flags:Optional[JFlag]=None, \
            max_wsize:Optional[int]=None, \
            ttl:Union[int,float,timedelta]=-1, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> Optional[Any]:
        """Write a single record and return the value written (or the old value, if using an update function).

        Args:
            key (str): The record key.
                
                - str

                    >>> jdb[key] = val

                - int | float | bool

                    >>> jdb[str(key)] = val

            val (Any): The value to store, or an update function.

                - any type but function
                    
                    >>> jdb['name'] = val

                - function(k,v)

                    >>> jdb['name'] = lambda k,v : v+1
                    >>> jdb['name'] = lambda k,v : v+1 if v is not None else None # replace if exist
                    >>> jdb['name'] = lambda k,v : v if v is not None else 1 # insert if not exist
            
            flags (Optional[JFlag], optional): strategic behavioral modifiers. Defaults to None.

                    - REVERT  = allow to revert
                    - SPLIT   = allow to split largest row size to two

            max_wsize (Optional[int], optional): Maximum number of dead rows to search when reusing space. Defaults to None.

                    - None = use default max_wsize (4)
                    - -ve = disable searching

            ttl (int|float|timedelta, optional): Lifetime counted from the record's
                *modified* stamp -- days as an int, days as a float, or a
                ``timedelta``; see :func:`conv_ttl`. Clamped to :data:`MAX_TTL_DAYS`.
                ``-1`` (the default) keeps whatever the record already has and
                starts a new record without a TTL; ``0`` explicitly clears an
                existing TTL. Defaults to -1.

            key_flags (Optional[Union[str, int, JKeyFlag]], optional):
                :class:`JKeyFlag` bits to store alongside the value. A
                ``chmod``-style string is *relative* to the record's current
                flags -- ``'ra'`` sets READ_ONLY and APPEND_ONLY, ``'+h-c'`` sets
                HIDDEN and clears NO_CACHE, and any flag not named is left alone
                -- while an ``int``/:class:`JKeyFlag` replaces them outright.
                Passing this also makes the update-function form write even when
                the value is unchanged, so flags alone can be updated.
                :attr:`JKeyFlag.UNLOCK` (``'u'``) waives a lock for this call and
                :attr:`JKeyFlag.QUIET` (``'q'``) turns a refusal back into a
                ``None`` return. Defaults to None.

        Returns:
            Optional[Any]: The new value if written, the old value if unchanged (update-function case), or ``None`` if nothing was written.

        Raises:
            TypeError: If ``val`` is a callable with an invalid signature.
            JLockError: If the record is locked and neither ``'u'`` nor ``'q'``
                was given.
            JValueError: If ``key_flags`` names an unknown flag letter or an
                undefined bit.
        """
        if callable(val):
            func = val
            arg_cnt = func.__code__.co_argcount
            if arg_cnt != 2:
                raise TypeError
        else:
            func = None

        with self.open(read_only=True) as fp:
            if func:
                io = self.io
                key_table = io.key_table
                key_fp = fp[-1]
                row_id = key_table.get(key, -1, fp=key_fp)
                old_val = None if row_id < 0 else self.f_read(fp, key, row=row_id, copy=True)
                new_val = func(key, deepcopy(old_val))
                not_eq = new_val != old_val
                if not_eq or key_flags is not None:
                    if self.f_write(fp, key, new_val, flags=flags, max_wsize=max_wsize, overwrite=not_eq, key_flags=key_flags, ttl=ttl):
                        return new_val

                return old_val

            if self.f_write(fp, key, val, flags=flags, max_wsize=max_wsize, key_flags=key_flags, ttl=ttl):
                return val

        return None

    def set_n(self, records:Dict[str,Any], \
            default_val:Optional[Any]=None, \
            replace:bool=True, \
            insert:bool=True, **kwargs) -> Dict[str,Any]:
        """Write multiple records from a dict (equivalent to :meth:`add` with ``is_list=False``).

        Args:
            records (Dict[str, Any]): Mapping of key to value to write.
            default_val (Optional[Any], optional): Value used for keys mapped to ``None``. Defaults to None.
            replace (bool, optional): Overwrite existing records. Defaults to True.
            insert (bool, optional): Insert records that don't already exist. Defaults to True.
            **kwargs: Extra arguments passed through to :meth:`add`.

        Returns:
            Dict[str, Any]: The records that were actually written.

        Raises:
            TypeError: If ``records`` is not a valid mapping.
        """
        return self.add(records, default_val=default_val, replace=replace, insert=insert, is_list=False, **kwargs)

    def set_dc(self, data:Any, **kwargs) -> bool:
        """Public wrapper around :meth:`f_write_dc` that opens the database itself.

        Args:
            data (Any): The dataclass instance to store.
            **kwargs: Forwarded to :meth:`f_write_dc` (``ttl``, ``key_flags``, ...).

        Returns:
            bool: True if the record was written.

        Example:
            >>> jdb.set_dc(User(id='u1', name='Alice'))
            True
        """
        if not is_dc(data):
            raise TypeError(f'expected a dataclass instance, got {type(data).__name__}')

        with self.open(read_only=True) as fp:
            return self.f_write_dc(fp, data, **kwargs)

    def set_date(self, key:str, \
            cdate:Union[str,dt_date,datetime]=None, \
            mdate:Union[str,dt_date,datetime]=None, \
            ttl:Optional[Union[int,float,timedelta]]=0) -> bool:
        """Set the timestamp (``days``) of a single record.

        Args:
            key (str): The record key.
            cdate (Union[str, dt_date, datetime]): The created date
                
                - str : 'YYYY-MM-DD' or 'YYYY-MM-DD YYYY-MM-DD'

                    >>> jdb.set_days('key', "2000-01-01")
                    >>> jdb.set_days('key', "2000-01-01 2001-12-31")

                - date | datetime 

                    >>> jdb.set_days('key', date(2000, 1, 1))
                    >>> jdb.set_days('key', datetime(2000, 1, 1))

            mdate (Union[str, dt_date, datetime], optional): The modified date,
                in the same forms as ``cdate``. Must not fall before it.
                Defaults to None, leaving the stored value alone.
            ttl (Optional[int], optional): Days after ``mdate`` before the record
                expires; ``0`` never expires. This drives :attr:`JKeyFlag.EXPIRE`,
                which is re-derived from the stored ttl rather than set directly.
                Defaults to 0.

        Returns:
            bool: True if the timestamp was updated, False otherwise.
        """
        key = str(key) if not isinstance(key, str) else key
        cdays = None
        if cdate is not None:
            if isinstance(cdate, str):
                cdays = JIo.z_conv_str_to_days(cdate)
            elif isinstance(cdate, (dt_date, datetime)):
                cdays = int(JIo.z_conv_day_num(cdate))      # a creation stamp keeps no minute
            else:
                raise TypeError('invalid cdate type')

        mdays = None
        if mdate is not None:
            if isinstance(mdate, str):
                mdays = JIo.z_conv_str_to_days(mdate)
            elif isinstance(mdate, (dt_date, datetime)):
                mdays = JIo.z_conv_day_num(mdate)
            else:
                raise TypeError('invalid mdate type')

        ttl = None if ttl is None else conv_ttl(ttl)

        if cdays is not None or mdays is not None or ttl is not None:
            with self.open(read_only=True) as fp:
                io, fp, key_fp = self.f_get_fp(fp)
                n_records = io.n_records
                key_table = io.key_table
                row = key_table.get(key, -1, fp=key_fp)
                if n_records > row >= 0:
                    _key, file_id, offset, row_size, val_size, _ver, old_cdays, old_mdays, old_ttl, kflags = io.read_key(key_fp, row)
                    cdays = old_cdays if cdays is None else cdays
                    mdays = old_mdays if mdays is None else mdays
                    if cdays > mdays:
                        raise JValueError(f'mdate[{mdate}|{mdays}] must >= cdate[{cdate}|{cdays}]')

                    ttl = old_ttl if ttl is None else ttl
                    if cdays != old_cdays or mdays != old_mdays or ttl != old_ttl:
                        io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
                        io.notify_op = 'M'
                        try:
                            io.write_key(key_fp, row, key, file_id, offset, row_size, val_size, cdays=cdays, mdays=mdays, ttl=ttl, flags=kflags)
                        finally:
                            io.notify_op = None
                        kflags = (kflags | KF_EXPIRE) if ttl > 0 else (kflags & ~KF_EXPIRE)
                        io.key_table.set(key, row, kflags)
                        io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                        return True
        return False

    def insert(self, records:Dict[str,Any], default_val:Optional[Any]=None, **kwargs) -> Dict[str,Any]:
        """Insert records, without overwriting any that already exist.

        Args:
            records (Dict[str, Any]): Mapping of key to value to insert.
            default_val (Optional[Any], optional): Value used for keys mapped to ``None``. Defaults to None.
            **kwargs: Extra arguments passed through to :meth:`add`.

        Returns:
            Dict[str, Any]: The records that were actually inserted.
        """
        return self.add(records, default_val=default_val, replace=False, insert=True, is_list=False, **kwargs)

    def update(self, records:Dict[str,Any], default_val:Optional[Any]=None, **kwargs) -> Dict[str,Any]:
        """Update existing records, keeping only keys already present (inserts none).

        Args:
            records (Dict[str, Any]): Mapping of key to value to update.
            default_val (Optional[Any], optional): Value used for keys mapped to ``None``. Defaults to None.
            **kwargs: Extra arguments passed through to :meth:`add`.

        Returns:
            Dict[str, Any]: The records that were actually updated.
        """
        return self.add(records, default_val=default_val, replace=True, insert=True, is_list=False, **kwargs)

    def update_if(self, condition: Union[Condition,dict], \
            patch: Union[Dict[str,Any],Callable[[str,Any],Dict[str,Any]]], \
            with_hidden:bool=False) -> int:
        """Merge `patch` into every record (dict value) matching `condition`.

        This is a query-driven bulk mutation, so it honours
        :attr:`JKeyFlag.HIDDEN`: a hidden record is neither patched nor
        deleted unless ``with_hidden=True``. Hiding a record is therefore how
        you keep engine bookkeeping (or any derived state) out of reach of a
        ``Query()`` sweep. A *key-selector* write -- ``jdb[re.compile(...)] = v``
        -- is a mapping operation and still reaches hidden records.

        Args:
            condition (Condition | dict): Condition for key/date/value filtering.
            patch (dict | Callable[[str,Any],Dict[str,Any]]): if condition is matched, update the corresponding value.

                >>> patch = {'age': None} # delete 'age'
                >>> patch = {'age': 30'}  # update/insert 'age'
                >>> patch = None          # delete record

            with_hidden (bool, optional): Also patch records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.

        Returns:
            int: the number of records updated.

        Example:
            >>> jdb.update_if(Query().age <= 32, {'age':18, 'active':True})
            >>> jdb.update_if(Query().age <= 99, lambda k,v : {'age':v['age']+1, status:v['age']<40})
        """
        patch_func = None
        if callable(patch):
            k_arg_cnt = patch.__code__.co_argcount
            if k_arg_cnt != 2:
                raise TypeError('patch function must have 2 arguments (key, val)')
            patch_func = patch

        count = 0
        del_keys = []
        chg_keys = []
        with self.open(read_only=True) as fp:
            has_SIGINT = self.file_lock.has_SIGINT
            for key,val in self.find_iter(vals=condition, with_value=True, with_date=False, reverse=True, with_hidden=with_hidden):
                if not isinstance(val, dict): continue
                _patch = patch_func(key, val) if callable(patch_func) else patch
                if _patch != val:
                    if _patch is None:
                        del_keys.append(key)
                        continue

                    if not _patch or not isinstance(_patch, dict): continue
                    new_val = val.copy()
                    for kk,vv in _patch.items():
                        if vv is None:
                            new_val.pop(kk, None)
                        else:
                            new_val[kk] = vv

                    if new_val != val:
                        chg_keys.append((key, new_val))

            if chg_keys:
                f_write = self.f_write
                vfile_args = [None, -1, 0]  # one VAL cursor for the whole patch run
                for key,val in chg_keys:
                    if has_SIGINT(): break
                    f_write(fp, key, val, overwrite=True, key_flags=KF_QUIET, vfile_args=vfile_args)
                    count += 1

            if del_keys:
                io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
                key_table = io.key_table
                f_delete = self.f_delete
                del_keys = [(key_table.get(_key, -1, fp=key_fp), _key) for _key in del_keys]
                del_keys.sort(reverse=True)
                for _row,key in del_keys:
                    if has_SIGINT(): break
                    if _row >= 0:
                        f_delete(fp, key, read_value=False, key_flags=KF_QUIET)
                        count += 1

        return count

    def replace(self, records:Dict[str,Any], default_val:Optional[Any]=None, **kwargs) -> Dict[str,Any]:
        """Overwrite existing records, without inserting keys that don't already exist.

        Args:
            records (Dict[str, Any]): Mapping of key to value to replace.
            default_val (Optional[Any], optional): Value used for keys mapped to ``None``. Defaults to None.
            **kwargs: Extra arguments passed through to :meth:`add`.

        Returns:
            Dict[str, Any]: The records that were actually replaced.
        """
        return self.add(records, default_val=default_val, replace=True, insert=False, is_list=False, **kwargs)

    def append(self, records:List[Any], **kwargs) -> Dict[str, Any]:
        """Append list items as auto-keyed records.
        
        Each list item becomes a record with an auto-generated key (like ``'0'``, ``'1'``, etc.).

        Args:
            records (List[Any]): The values to append.
            **kwargs: Extra arguments passed through to :meth:`add`.

        Returns:
            Dict[str, Any]: Mapping of the generated keys to the values written.
        """
        return self.add(records, default_val=None, replace=True, insert=True, is_list=True, **kwargs)

    def insert_vals(self, records:List[Any], **kwargs) -> Dict[str,Any]:
        """Insert values as auto-keyed records, without overwriting existing auto-keyed records.

        Args:
            records (List[Any]): The values to insert.
            **kwargs: Extra arguments passed through to :meth:`add`.

        Returns:
            Dict[str, Any]: Mapping of the generated keys to the values written.
        """
        return self.add(records, default_val=None, replace=False, insert=True, is_list=True, **kwargs)

    def update_vals(self, records:List[Any], **kwargs) -> Dict[str,Any]:
        """Update or insert values as auto-keyed records.

        Args:
            records (List[Any]): The values to write.
            **kwargs: Extra arguments passed through to :meth:`add`.

        Returns:
            Dict[str, Any]: Mapping of the generated keys to the values written.
        """
        return self.add(records, default_val=None, replace=True, insert=True, is_list=True, **kwargs)

    def replace_vals(self, records:List[Any], **kwargs) -> Dict[str,Any]:
        """Replace auto-keyed records from a list.
        
        Like :meth:`append` but overwrites existing auto-keyed records instead of inserting new ones.

        Args:
            records (List[Any]): Input sequences collection mapping variables targets logs properties.
            **kwargs: Extra hardware processing configuration overrides.

        Returns:
            Dict[str, Any]: Updated objects matrix maps summary results array tracking modified items.
        """
        return self.add(records, default_val=None, replace=True, insert=False, is_list=True, **kwargs)

    def to_csv(self, csv_file:Union[str,IO], key:Optional[str]=None, with_hidden:bool=False, **kwargs) -> bool:
        """Export the database as CSV.

        Column layout comes from :meth:`f_table_columns`: ``dict`` records
        flatten into columns, scalars land in ``__1__``, other iterables spread
        over ``__V1__`` ... ``__Vn__``, and the record key leads as ``_id``
        (or ``key``).

        Records carrying :attr:`JKeyFlag.HIDDEN` are left out of both the
        column discovery pass and the rows, so hiding a record keeps engine
        bookkeeping out of the export without changing what ``jdb.items()``
        returns. Pass ``with_hidden=True`` for a faithful full dump.

        Args:
            csv_file (Union[str, IO]): Destination file path, or an open file-like object.
            key (Optional[str], optional): Name for the leading record-key column. Defaults to ``_id``.
            with_hidden (bool, optional): Also export records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.
            **kwargs: Extra arguments passed through to ``csv.DictWriter``.

        Returns:
            bool: True if the export succeeded, False if no record was exportable.
        """
        from csv import DictWriter
        with self.open(read_only=True) as fp:
            csv_fp,owns_it = (open(csv_file, 'w', newline='', encoding='utf-8'), True) \
                    if isinstance(csv_file, str) else (csv_file, False)

            try:
                csv_fp.seek(0)
                fields = self.f_table_columns(fp, key=key, with_hidden=with_hidden)
                if not fields:
                    return False

                writer = DictWriter(csv_fp, fieldnames=fields, **kwargs)
                writer.writeheader()
                # writerows() drains the generator inside _csv
                writer.writerows(self.f_table_iter(fp, fields, with_hidden=with_hidden))

            finally:
                if owns_it and csv_fp is not None:
                    csv_fp.close()
        return True

    def to_pandas(self, key:Optional[str]=None, with_hidden:bool=False, **kwargs) -> Any:
        """Export the database as a ``pandas.DataFrame``.
 
        Same table shape as :meth:`to_csv` -- ``dict`` records flatten into
        columns, scalars land in ``__1__``, other iterables spread over
        ``__V1__`` ... ``__Vn__``, and the record key is the leading column
        (``_id`` unless ``key`` overrides it), so
        ``jdb.to_pandas().to_csv(path, index=False)`` reproduces
        :meth:`to_csv`'s table. The key column stays a column rather than the
        index; call ``.set_index('_id')``

        An empty database yields an empty ``DataFrame`` with no columns.

        Args:
            key (Optional[str], optional): Name for the leading record-key column. Defaults to ``_id``.
            with_hidden (bool, optional): Also export records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.
            **kwargs: Extra arguments passed through to ``pandas.DataFrame``.

        Returns:
            Any: A ``pandas.DataFrame`` with one row per record.

        Raises:
            ImportError: If the optional ``pandas`` dependency is not installed.
        """
        try:
            from pandas import DataFrame
        except ImportError as e:
            raise ImportError("to_pandas() requires the 'pandas' package; install it with: pip install pandas") from e

        with self.open(read_only=True) as fp:
            fields, columns = self.f_table_columnar(fp, key=key, with_hidden=with_hidden)

        if not fields:
            return DataFrame(**kwargs)

        return DataFrame(columns, **kwargs)

    def to_polars(self, key:Optional[str]=None, with_hidden:bool=False, **kwargs) -> Any:
        """Export the database as a ``polars.DataFrame``.

        Column layout is identical to :meth:`to_csv` and :meth:`to_pandas`; see
        :meth:`to_pandas` for the flattening rules. A JDb column may hold a
        different type in every record, so the frame is built with
        ``strict=False`` and polars widens to a common dtype instead of
        raising; pass ``strict=True`` yourself to get that error back.

        An empty database yields an empty ``DataFrame`` with no columns.

        Args:
            key (Optional[str], optional): Name for the leading record-key column. Defaults to ``_id``.
            with_hidden (bool, optional): Also export records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.
            **kwargs: Extra arguments passed through to ``polars.DataFrame``.

        Returns:
            Any: A ``polars.DataFrame`` with one row per record.

        Raises:
            ImportError: If the optional ``polars`` dependency is not installed.
        """
        try:
            from polars import DataFrame
        except ImportError as err:
            raise ImportError("to_polars() requires the 'polars' package; install it with: pip install polars") from err

        with self.open(read_only=True) as fp:
            fields, columns = self.f_table_columnar(fp, key=key, with_hidden=with_hidden)

        if not fields:
            return DataFrame()

        kwargs.setdefault('strict', False)
        return DataFrame(columns, **kwargs)

    def from_csv(self, csv_file:Union[str,IO], key:Optional[str]=None, **kwargs) -> JDb:
        """Import records from a CSV file.
        
        If ``key`` is given, the CSV columns become a nested dict under that key; otherwise each CSV row becomes a top-level record.

        Args:
            csv_file (Union[str, IO]): Source file path, or an open file-like object.
            key (Optional[str], optional): If given, import as a single nested record under this key. Defaults to None.
            **kwargs: Extra arguments passed through to ``csv.DictReader``.

        Returns:
            JDb: This database, after the import.
        """
        from csv import DictReader
        csv_fp,owns_it = (open(csv_file, 'r', newline='', encoding='utf-8'), True) \
                if isinstance(csv_file, str) else (csv_file, False)

        csv_fp.seek(0)
        try:
            with self.open(read_only=False) as fp:
                has_SIGINT = self.file_lock.has_SIGINT
                io = self.io
                # [BUG: python 3.7] marshal.dumps(Ordereddict) throw exception
                fix_it = io.data_type_str.endswith('+M')
                reader = DictReader(csv_fp, **kwargs)
                f_extend = self.f_extend
                batch = {}
                for ii,row in enumerate(reader):
                    if has_SIGINT(): break

                    if key is None:
                        # Python 3.7: row is OrderedDict
                        fields = [field for field in row.keys()]
                        key = fields[0]

                    key_id = row.pop(key)
                    if fix_it or isinstance(row, OrderedDict):
                        row = dict(row)

                    batch[key_id] = row
                    if len(batch) >= IMPORT_BATCH_ROWS:
                        f_extend(fp, batch, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)
                        batch.clear()

                    if (ii % 1000) == 0:
                        print('.', end='', flush=True)

                f_extend(fp, batch, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)

        finally:
            if owns_it and csv_fp is not None:
                csv_fp.close()

        return self

    def from_parquet(self, parquet_file:Union[str,IO], \
            key:Optional[str]=None, \
            columns:Optional[List[str]]=None, \
            batch_size:int=65536, **kwargs) -> JDb:
        """Import records from a Parquet file.

        Rows are streamed via ``pyarrow``'s ``RecordBatch`` reader instead of being loaded
        fully into memory, so large files import with a small, constant memory footprint.
        Mirrors :meth:`from_csv`'s key semantics: if ``key`` is not given, the first column
        in the schema becomes the record key.

        Args:
            parquet_file (Union[str, IO]): Source file path, or an open file-like/``pyarrow.NativeFile`` object.
            key (Optional[str], optional): Column to use as the record key. Defaults to the first schema column.
            columns (Optional[List[str]], optional): Subset of columns to read (column pruning); reads all columns if None.
            batch_size (int, optional): Rows fetched per ``RecordBatch`` while streaming. Defaults to 65536.
            **kwargs: Extra arguments passed through to ``pyarrow.parquet.ParquetFile``.

        Returns:
            JDb: This database, after the import.

        Raises:
            ImportError: If the optional ``pyarrow`` dependency is not installed.
        """
        try:
            from pyarrow.parquet import ParquetFile
        except ImportError as err: # pragma: no cover
            raise ImportError("from_parquet() requires the 'pyarrow' package; install it with: pip install pyarrow") from err

        if columns is not None and key is not None and key not in columns:
            columns = [key, *columns]

        pf = ParquetFile(parquet_file, **kwargs)
        try:
            with self.open(read_only=False) as fp:
                has_SIGINT = self.file_lock.has_SIGINT
                f_extend = self.f_extend
                key_col = key
                ii = 0
                for batch in pf.iter_batches(batch_size=batch_size, columns=columns):
                    rows = {}
                    for row in batch.to_pylist():
                        if has_SIGINT(): break

                        if key_col is None:
                            key_col = next(iter(row))

                        key_id = row.pop(key_col)
                        rows[key_id] = row
                        if len(rows) >= IMPORT_BATCH_ROWS:
                            f_extend(fp, rows, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)
                            rows.clear()

                        ii += 1
                        if (ii % 1000) == 0:
                            print('.', end='', flush=True)

                    f_extend(fp, rows, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)

        finally:
            close = getattr(pf, 'close', None)
            if callable(close):
                close()

        return self

    def from_pandas(self, df:Any, key:Optional[str]=None, batch_size:int=65536) -> JDb:
        """Import records from a ``pandas.DataFrame``.

        Mirrors :meth:`from_csv` / :meth:`from_parquet` key semantics: if ``key``
        is not given, the first column becomes the record key and the remaining
        columns become that record's dict. The frame is consumed one
        ``batch_size`` slice at a time, so only the slice -- not a full
        list-of-dicts copy of the frame -- is materialised at once.

        A named index (including a named ``MultiIndex``) is materialised as a
        column first, so ``df.set_index('id')`` round-trips and ``key='id'``
        works; an unnamed ``RangeIndex`` is dropped, exactly as
        ``DataFrame.to_csv(index=False)`` would.

        Missing values (``NaN``, ``NaT``, ``pd.NA``) are stored as ``None``.
        Other pandas/numpy scalars are stored as-is, so a ``Timestamp`` column
        needs an explicit ``.astype(str)`` before import if the database's
        value codec cannot encode it.

        This method imports an object the caller already holds, so it never
        imports ``pandas`` itself.

        Args:
            df (Any): The source ``pandas.DataFrame``.
            key (Optional[str], optional): Column to use as the record key. Defaults to the first column.
            batch_size (int, optional): Rows converted per slice while streaming. Defaults to 65536.

        Returns:
            JDb: This database, after the import.

        Raises:
            TypeError: If ``df`` does not expose the ``pandas.DataFrame`` interface.
            KeyError: If ``key`` is given but is not a column of ``df``.
        """
        if not hasattr(df, 'iloc') or not hasattr(df, 'to_dict'):
            raise TypeError(f'from_pandas() expects a pandas.DataFrame, got {type(df).__name__}')

        if any(nn is not None for nn in df.index.names):
            df = df.reset_index()

        columns = list(df.columns)
        if not columns:
            return self

        if key is None:
            key = columns[0]

        elif key not in columns:
            raise KeyError(f'from_pandas(): key column {key!r} is not in {columns}')

        if batch_size <= 0:
            batch_size = 65536

        n_rows = len(df)
        others = [cc for cc in columns if cc != key]
        # hasnans is a cached per-Series flag
        has_na = any(df[cc].hasnans for cc in columns)
        with self.open(read_only=False) as fp:
            has_SIGINT = self.file_lock.has_SIGINT
            f_extend = self.f_extend
            rows = {}
            ii = 0
            for start in range(0, n_rows, batch_size):
                chunk = df.iloc[start:start+batch_size]
                if has_na:
                    # object dtype first: .mask() would fold None back into NaN on a float column
                    chunk = chunk.astype(object).mask(chunk.isna(), None)

                # column-at-a-time .tolist() + zip() beats DataFrame.to_dict('records') by ~60% at 200k rows
                key_vals = chunk[key].tolist()
                # zip(*[]) is empty, not len(chunk) empty tuples
                value_iter = zip(*[chunk[cc].tolist() for cc in others]) if others else repeat(())
                for key_id, values in zip(key_vals, value_iter):
                    if has_SIGINT(): break

                    rows[key_id] = dict(zip(others, values))
                    if len(rows) >= IMPORT_BATCH_ROWS:
                        f_extend(fp, rows, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)
                        rows.clear()

                    ii += 1
                    if (ii % 1000) == 0:
                        print('.', end='', flush=True)

            f_extend(fp, rows, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)

        return self

    def from_polars(self, df:Any, key:Optional[str]=None, batch_size:int=65536) -> JDb:
        """Import records from a ``polars.DataFrame`` or ``polars.LazyFrame``.

        Same key semantics as :meth:`from_pandas`: without ``key`` the first
        column becomes the record key. A ``LazyFrame`` is collected first.
        Rows are streamed with ``DataFrame.iter_slices()``, so the frame is
        converted to Python objects one ``batch_size`` slice at a time.

        Polars nulls arrive as ``None``; polars has no index, so nothing is
        materialised the way :meth:`from_pandas` materialises a named index.

        This method imports an object the caller already holds, so it never
        imports ``polars`` itself.

        Args:
            df (Any): The source ``polars.DataFrame`` or ``polars.LazyFrame``.
            key (Optional[str], optional): Column to use as the record key. Defaults to the first column.
            batch_size (int, optional): Rows converted per slice while streaming. Defaults to 65536.

        Returns:
            JDb: This database, after the import.

        Raises:
            JTypeError: If ``df`` does not expose the ``polars.DataFrame`` interface.
            JKeyError: If ``key`` is given but is not a column of ``df``.
        """
        collect = getattr(df, 'collect', None)
        if callable(collect) and not hasattr(df, 'iter_slices'):
            df = collect()

        if not hasattr(df, 'iter_slices') or not hasattr(df, 'columns'):
            raise TypeError(f'from_polars() expects a polars.DataFrame or LazyFrame, got {type(df).__name__}')

        columns = list(df.columns)
        if not columns:
            return self

        if key is None:
            key = columns[0]

        elif key not in columns:
            raise KeyError(f'from_polars(): key column {key!r} is not in {columns}')

        if batch_size <= 0:
            batch_size = 65536

        with self.open(read_only=False) as fp:
            has_SIGINT = self.file_lock.has_SIGINT
            f_extend = self.f_extend
            rows = {}
            ii = 0
            for chunk in df.iter_slices(n_rows=batch_size):
                for row in chunk.to_dicts():
                    if has_SIGINT(): break

                    key_id = row.pop(key)
                    rows[key_id] = row
                    if len(rows) >= IMPORT_BATCH_ROWS:
                        f_extend(fp, rows, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)
                        rows.clear()

                    ii += 1
                    if (ii % 1000) == 0:
                        print('.', end='', flush=True)

            f_extend(fp, rows, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)

        return self

    def from_sqlite(self, src:Union[str,Any], batch_size:int=-1) -> JDb:
        """Import all tables from a SQLite database.

        Each SQLite table becomes a top-level key in the JDb; ``batch_size`` controls commit frequency.

        Args:
            src (Union[str, Connection]): Path to the SQLite file, or an open ``sqlite3.Connection``.
            batch_size (int, optional): Number of rows to commit per batch; -1 commits once at the end. Defaults to -1.

        Returns:
            JDb: This database, after the import.

        Raises:
            TypeError: If ``src`` is not a valid path or ``sqlite3.Connection``.
        """
        from sqlite3 import connect as sql_connect, Row as sql_Row, Connection

        owns_conn = False
        if isinstance(src, str):
            conn = sql_connect(src)
            owns_conn = True
        else:
            conn = src

        if not isinstance(conn, Connection):
            raise TypeError

        org_row_factory = conn.row_factory
        conn.row_factory = sql_Row
        cursor = conn.cursor()
        try:
            cursor.execute("SELECT name FROM sqlite_master WHERE type='table';")
            tables = [row['name'] for row in cursor.fetchall() if row['name'] != 'sqlite_sequence']
            for tb_name in tables:
                group_jdb = self.add_group(tb_name)
                cursor.execute(f"PRAGMA table_info({tb_name})")
                columns_info = cursor.fetchall()

                pk_cols = [col['name'] for col in columns_info if col['pk'] > 0]
                all_cols = [col['name'] for col in columns_info]
                val_cols = [col for col in all_cols if col not in pk_cols]

                cursor.execute(f"SELECT * FROM {tb_name}")
                with group_jdb.open(read_only=False) as fp:
                    jio = group_jdb.io
                    if jio.n_records > 0:
                        group_jdb.remove_fast(group_jdb)

                    while True:
                        rows = cursor.fetchmany(batch_size) if batch_size > 0 else cursor.fetchall()
                        if not rows:
                            break

                        records = {}
                        for row in rows:
                            val = {col: row[col] for col in val_cols}
                            key = '|'.join(str(row[col]) for col in pk_cols) if pk_cols else str(jio.sync_id + len(records))
                            records[key] = val
                            if len(records) >= IMPORT_BATCH_ROWS:
                                group_jdb.f_extend(fp, records, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)
                                records.clear()

                        group_jdb.f_extend(fp, records, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)

            return self

        finally:
            conn.row_factory = org_row_factory
            if owns_conn:
                conn.close()

    def from_ini(self, src:Union[str,IO]) -> JDb:
        """Import data from an INI file.

        The INI structure is loaded into the database with its hierarchy preserved.

        Args:
            src (Union[str, IO]): Path to the INI file, or an open file-like object.

        Returns:
            JDb: This database, after the import.
        """
        from configparser import ConfigParser
        parser = ConfigParser()
        if isinstance(src, str):
            parser.read(src)
        else:
            parser.read_file(src)

        with self.open(read_only=False) as fp:
            records = {}
            for section in parser.sections():
                for key,val in parser.items(section):
                    records[f'{section}/{key}'] = val

            self.f_extend(fp, records, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)
            return self

    def from_toml(self, src:Union[str,IO]) -> JDb:
        """Import data from a TOML file.

        The TOML structure is loaded into the database with its hierarchy preserved.

        Args:
            src (Union[str, IO]): Path to the TOML file, or an open file-like object.

        Returns:
            JDb: This database, after the import.

        Raises:
            ModuleNotFoundError: If neither ``tomllib`` nor ``tomli`` is available.
        """
        try:
            from tomllib import loads as toml_loads
        except ImportError: # pragma: no cover
            try:
                from tomli import loads as toml_loads
            except ImportError as e:
                raise ModuleNotFoundError("It requires the 'tomli' package (pip install tomli)") from e

        if isinstance(src, str):
            with open(src, 'rt', encoding='utf-8') as fp:
                content = fp.read()
        else:
            _content = src.read()
            content = _content.decode('utf-8') if isinstance(_content, bytes) else _content

        data = toml_loads(content)
        with self.open(read_only=False) as fp:
            records = {}
            for section,attributes in data.items():
                if isinstance(attributes, dict):
                    for key,val in attributes.items():
                        records[f'{section}/{key}'] = val
                else:
                    records[f'/{section}'] = attributes

            self.f_extend(fp, records, key_flags=KF_QUIET, flags=0, max_wsize=0, replace=True)
            return self

    def reinit(self, records:Dict[str,Any], \
            default_val:Optional[Any]=None, \
            is_list:bool=False, agree:str='no', wait_sec:int=10, **kwargs) -> bool:
        """Clear the database and repopulate it with new records (destructive operation).
        
        Requires confirmation (``agree='yes'``). Useful for replacing all data at once.

        Args:
            records (Dict[str, Any]): The new records to populate the database with (or a list, if ``is_list=True``).
            default_val (Optional[Any], optional): Value used for entries mapped to ``None``. Defaults to None.
            is_list (bool, optional): If True, ``records`` is a list and keys are auto-generated. Defaults to False.
            agree (str, optional): Must be exactly ``'yes'`` to proceed. Defaults to ``'no'``.
            wait_sec (int, optional): Countdown in seconds before clearing, giving time to abort with Ctrl-C. Defaults to 10.
            **kwargs: Extra arguments passed through to :meth:`clear` and :meth:`add`.

        Returns:
            bool: True if the database was cleared and repopulated, False otherwise.
        """
        jdb = None
        if isinstance(records, JDbReader):
            if records == jdb:
                return True

            jdb = records

        elif isinstance(records, dict):
            pass

        elif is_list:
            if isinstance(records, str):
                records = [records]

            elif hasattr(records, '__iter__'):
                records = list(records)

            else:
                records = [records]

        else:
            if isinstance(records, str):
                records = {records: default_val}

            elif hasattr(records, '__iter__'):
                records = {kk: default_val for kk in records}

            else:
                records = {records: default_val}

        if not self.clear(agree=agree, wait_sec=wait_sec, **kwargs):
            return False

        if not records:
            return True

        with self.open(read_only=False, no_raise=True) as fp:
            swap_id = self.io.swap_id
            remv_id = self.io.remv_id
            self.io.reset(**kwargs)
            self.io.swap_id = (swap_id + 1) & 0X_7FF_FFFF_FFFF
            self.io.remv_id = (remv_id + 1) & 0X_7FF_FFFF_FFFF
            # the database was just cleared, so every key is new: append them all
            f_extend = self.f_extend
            has_SIGINT = self.file_lock.has_SIGINT
            batch = {}
            if not jdb:
                sync_id = self.io.sync_id
                for key in records:
                    if has_SIGINT():
                        break

                    if is_list:
                        val = key
                        key = str(sync_id)
                        sync_id += 1
                    else:
                        val = records[key]

                    batch[str(key) if not isinstance(key, str) else key] = val
                    if len(batch) >= IMPORT_BATCH_ROWS:
                        f_extend(fp, batch, flags=0, max_wsize=0, replace=True)
                        batch.clear()

                f_extend(fp, batch, flags=0, max_wsize=0, replace=True)

            else:
                with jdb.open(read_only=True) as fp1:
                    jdb_read = jdb.f_read
                    src_io, fp1, key_fp = jdb.f_get_fp(fp1)
                    for key,row in src_io.sorted_key_table_items(fp=key_fp):
                        if has_SIGINT():
                            break

                        batch[key] = jdb_read(fp1, key, row=row, copy=False)
                        if len(batch) >= IMPORT_BATCH_ROWS:
                            f_extend(fp, batch, flags=0, max_wsize=0, replace=True)
                            batch.clear()

                    f_extend(fp, batch, flags=0, max_wsize=0, replace=True)

            return self.io.n_records > 0

    def add(self, records:Dict[str,Any], \
            default_val:Optional[Any]=None, \
            replace:bool=True, insert:bool=True, is_list:bool=False, \
            flags:Optional[JFlag]=None, \
            max_wsize:Optional[int]=None, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> Dict[str,Any]:
        """Core batch-write method underlying :meth:`set_n`, :meth:`insert`, :meth:`update`, :meth:`replace`, :meth:`append`, and related helpers.

        Existing records are rewritten one at a time by :meth:`f_write`, which may
        reuse a DEAD row. Records whose key is new are collected and handed to
        :meth:`f_extend`, which appends them in a single pass and never reclaims a
        DEAD row.

        Args:
            records (Dict[str, Any]): Mapping of key to value (or a list of values, if ``is_list=True``) to write.
            default_val (Optional[Any], optional): Value used for entries mapped to ``None``. Defaults to None.
            replace (bool, optional): Overwrite records whose key already exists. Defaults to True.
            insert (bool, optional): Create records whose key doesn't yet exist. Defaults to True.
            is_list (bool, optional): If True, ``records`` is a list and keys are auto-generated. Defaults to False.
            flags (Optional[JFlag], optional): strategic behavioral modifiers. Defaults to None.
            max_wsize (Optional[int], optional): Maximum number of dead rows to search
                when reusing space. Only rewrites look for one; a new record is always
                appended. Defaults to None.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Flags to apply
                before the per-flag keywords below, which override it. A
                ``chmod``-style string is *relative* -- ``'ra'`` sets READ_ONLY and
                APPEND_ONLY, ``'+h-c'`` sets HIDDEN and clears NO_CACHE, and any
                flag not named keeps its current value. An ``int``/:class:`JKeyFlag`
                is *absolute*: the record ends up with exactly those bits.
                Defaults to None

        Returns:
            Dict[str, Any]: The records that were actually written.

        Raises:
            TypeError: If ``records`` is not a valid mapping or list.
        """
        if not insert and not replace:
            # not insert and not replace [do nothing]
            return {}

        _wr_flags = (key_flags + '+q') if isinstance(key_flags, str) else (int(key_flags or 0) | KF_QUIET)
        if isinstance(records, JDbReader):
            jdb = records
            if jdb is self or jdb.files_obj == self.files_obj:
                return {}
        else:
            jdb = None

        with self.open(read_only=True) as fp:
            io = self.io
            key_table = io.key_table
            #file_table = io.file_table
            chg_table = {}
            if jdb is not None:
                with jdb.open(read_only=True) as src_fp:
                    jio = jdb.io
                    if jio.n_records <= 0:
                        return chg_table

                    jio, src_fp, key_fp_s = jdb.f_get_fp(src_fp)
                    src_read = jdb.f_read
                    dst_write = self.f_write
                    has_SIGINT = self.file_lock.has_SIGINT
                    if not insert:
                        # replace only: every key copied is already here, nothing to append
                        for _key,row_id in jio.sorted_key_table_items(fp=key_fp_s):
                            if _key not in key_table: continue
                            _val = src_read(src_fp, _key, row=row_id, copy=False)
                            if dst_write(fp, _key, _val, flags=flags, max_wsize=max_wsize, key_flags=_wr_flags):
                                chg_table[_key] = _val
                            if has_SIGINT(): break

                        return chg_table

                    # keys this database does not have yet are appended in batches
                    batch = {}
                    f_extend = self.f_extend
                    for _key,row_id in jio.sorted_key_table_items(fp=key_fp_s):
                        if _key in key_table:
                            if replace:
                                _val = src_read(src_fp, _key, row=row_id, copy=False)
                                if dst_write(fp, _key, _val, flags=flags, max_wsize=max_wsize, key_flags=_wr_flags):
                                    chg_table[_key] = _val
                        else:
                            batch[_key] = src_read(src_fp, _key, row=row_id, copy=False)
                            if len(batch) >= IMPORT_BATCH_ROWS:
                                if f_extend(fp, batch, key_flags=_wr_flags, flags=flags, max_wsize=max_wsize, replace=replace):
                                    chg_table.update(batch)
                                batch.clear()

                        if has_SIGINT(): break

                    if batch:
                        if f_extend(fp, batch, key_flags=_wr_flags, flags=flags, max_wsize=max_wsize, replace=replace):
                            chg_table.update(batch)
                        batch.clear()

                return chg_table

            if isinstance(records, dict):
                if not records:
                    return {}

            elif is_list:
                if isinstance(records, str):
                    records = [records]

                elif hasattr(records, '__iter__'):
                    if not records:
                        return {}

                    records = list(records)

                else:
                    records = [records]

            else:
                if isinstance(records, str):
                    records = {records : default_val}

                elif hasattr(records, '__iter__'):
                    if not records:
                        return {}

                    records = {kk : default_val for kk in records}

                else:
                    records = {records : default_val}

            # quick replace and insert mode
            f_read = self.f_read
            f_write = self.f_write
            _cache = self._cache
            file_lock = self.file_lock
            has_SIGINT = file_lock.has_SIGINT
            new_records = {}
            sync_id = io.sync_id
            vfile_args = [None, -1, 0]  # one VAL cursor for every rewrite in this scan
            for key in records:
                if has_SIGINT():
                    break

                if is_list:
                    val = key
                    str_key = str(sync_id)
                    sync_id += 1
                    func = None
                else:
                    val = records[key]
                    if callable(val):
                        func = val
                        arg_cnt = func.__code__.co_argcount
                        if arg_cnt != 2:
                            raise TypeError

                    else:
                        func = None

                    str_key = key if isinstance(key, str) else str(key)

                key_fp = fp[-1]
                row = key_table.get(str_key, -1, fp=key_fp)
                if row >= 0:
                    if replace:
                        if func:
                            old_val = f_read(fp, str_key, row=row, copy=False)
                            new_val = func(str_key, deepcopy(old_val))
                            not_eq = new_val != old_val
                            if not_eq or key_flags is not None:
                                if f_write(fp, str_key, new_val, flags=flags, max_wsize=max_wsize, overwrite=not_eq, key_flags=_wr_flags, vfile_args=vfile_args):
                                    chg_table[str_key] = new_val

                            continue

                        if not (_cache and str_key in _cache and _cache[str_key] == val):
                            if f_write(fp, str_key, val, flags=flags, max_wsize=max_wsize, key_flags=_wr_flags, vfile_args=vfile_args):
                                chg_table[str_key] = val

                    continue

                if not insert:
                    continue

                if func:
                    val = func(str_key, None)

                if file_lock.mode != 'w':
                    # The first new record upgrades the lock, which reloads the KEY
                    # index, so a key that was missing a moment ago may exist by now --
                    # re-read it, or a concurrent writer ends up with two rows for one
                    # key. Every later lookup already runs under the write lock.
                    io, fp, key_fp, _sync_chg = self.f_get_write_fp(fp)
                    key_table = io.key_table
                    if key_table.get(str_key, -1, fp=key_fp) >= 0:
                        if replace and f_write(fp, str_key, val, flags=flags, max_wsize=max_wsize, key_flags=_wr_flags, vfile_args=vfile_args):
                            chg_table[str_key] = val

                        continue

                if isinstance(val, JDbReader):
                    # a group value cannot be pre-encoded: _set_group() must run first
                    if f_write(fp, str_key, val, flags=flags, max_wsize=max_wsize, key_flags=_wr_flags):
                        chg_table[str_key] = val

                    continue

                new_records[str_key] = val

            if new_records and self.f_extend(fp, new_records, key_flags=_wr_flags, flags=flags, max_wsize=max_wsize, replace=replace):
                chg_table.update(new_records)

            if is_list and io.sync_id < sync_id:
                # generated keys are reserved even when some of them were skipped
                io.sync_id = sync_id & 0X_7FF_FFFF_FFFF

        return chg_table

    def remove(self, *records:str, key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> Dict[str,Any]:
        """Delete records and return their values.

        Args:
            *records (str): Keys of the records to delete.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Only
                :attr:`JKeyFlag.UNLOCK` (``'u'``) waives the
                :data:`DELETE_LOCK_MASK` check for this one call, like ``sudo``;
                :attr:`JKeyFlag.QUIET` (``'q'``) keeps the lock but asks for the
                pre-3.1 silent skip instead of :class:`JLockError`. The record's
                stored flags are not changed. Defaults to None.

        Returns:
            Dict[str, Any]: Mapping of deleted key to its value. With ``'q'``,
            locked records are skipped and simply omitted from the result.

        Raises:
            JLockError: If one of the *named* keys is locked and neither ``'u'``
                nor ``'q'`` was given. The check runs before anything is deleted,
                so the batch either goes through or leaves the database untouched.
                Passing a whole :class:`JDbReader` is a sweep, not a list of
                names, and skips locked rows instead.

        Example:
            >>> jdb.remove('a', 'b')
            >>> jdb.remove('read_only_key', key_flags='u')     # sudo
        """
        keys = set()
        for key in records:
            if isinstance(key, str):
                keys.add(key)
            elif key.__hash__:
                keys.add(str(key))
            else:
                if isinstance(key, JDbReader) and key.files_obj == self.files_obj:
                    ret = {}
                    key_flags = (key_flags + '+q') if isinstance(key_flags, str) else (int(key_flags or 0) | KF_QUIET)
                    with self.open(read_only=False) as fp:
                        has_SIGINT = self.file_lock.has_SIGINT
                        f_delete = self.f_delete
                        io, fp, key_fp = self.f_get_fp(fp)
                        io_read_key = io.read_key
                        key_table = io.key_table
                        for row_id in range(io.n_records-1, -1, -1):
                            if has_SIGINT(): break
                            key, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, _ttl, _kflags = io_read_key(key_fp, row_id)
                            val = f_delete(fp, key, row=row_id, key_flags=key_flags)
                            if val is not LOCKED:
                                ret[key] = val
                    return ret

                for kk in key:
                    keys.add(kk if isinstance(kk, str) else str(kk))

        ret = {}
        if not keys:
            return ret

        with self.open(read_only=True) as fp:
            io = self.io
            if io.n_records == 0:
                return ret

            key_fp = fp[-1]
            key_table = io.key_table
            while True:
                keys = keys.intersection(key_table)
                if not keys:
                    return ret

                io, fp, key_fp, sync_chg = self.f_get_write_fp(fp)
                if not sync_chg:
                    break

            has_SIGINT = self.file_lock.has_SIGINT
            f_delete = self.f_delete
            files_obj = self.files_obj
            keys = [(key_table.get_both(_key, fp=key_fp) + (_key,)) for _key in keys]

            # pre-flight: refuse the whole batch rather than delete half of it
            if not (pop_transient_flags(key_flags)[0] if key_flags is not None else 0) & (KF_UNLOCK | KF_QUIET):
                for _row_id,_kflags,_key in keys:
                    if _row_id >= 0 and _kflags & DELETE_LOCK_MASK:
                        raise locked_error(_key, _kflags, DELETE_LOCK_MASK, 'delete')

            keys.sort(reverse=True)
            _wr_flags = (key_flags + '+q') if isinstance(key_flags, str) else (int(key_flags or 0) | KF_QUIET)
            for row_id,_kflags,key in keys:
                if has_SIGINT():
                    break

                try:
                    jdb = val = f_delete(fp, key, row=row_id, key_flags=_wr_flags)
                    if isinstance(jdb, JDb) and files_obj.is_group(jdb.files_obj, key):
                        # cleanup the sub database
                        jdb.remove_fast(jdb, key_flags=_wr_flags)

                    if val is not LOCKED:
                        ret[key] = val

                except OSError: # pragma: no cover
                    f_delete(fp, key, read_value=False, key_flags=_wr_flags)
                    ret[key] = None

                except (KeyError, ValueError, TypeError): # pragma: no cover
                    pass

            return ret

    def remove_fast(self, *records:str, key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> None:
        """Delete records without reading their values first (faster than :meth:`remove`).

        Args:
            *records (str): Keys of the records to delete.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional):
                :attr:`JKeyFlag.UNLOCK` (``'u'``) waives the
                :data:`DELETE_LOCK_MASK` check for this one call, like ``sudo``;
                :attr:`JKeyFlag.QUIET` (``'q'``) keeps the lock but asks for the
                pre-3.1 silent skip instead of :class:`JLockError`. The record's
                stored flags are not changed. Defaults to None.

        Raises:
            JLockError: If one of the *named* keys is locked and neither ``'u'``
                nor ``'q'`` was given; the check runs before anything is deleted.

        """
        keys = set()
        for key in records:
            if isinstance(key, str):
                keys.add(key)
            elif key.__hash__:
                keys.add(str(key))
            else:
                if isinstance(key, JDbReader) and key.files_obj == self.files_obj:
                    _quiet = (key_flags + '+q') if isinstance(key_flags, str) else (int(key_flags or 0) | KF_QUIET)
                    with self.open(read_only=False) as fp:
                        has_SIGINT = self.file_lock.has_SIGINT
                        f_delete = self.f_delete
                        files_obj = self.files_obj
                        io, fp, key_fp = self.f_get_fp(fp)
                        io_read_key = io.read_key
                        for row_id in range(io.n_records-1, -1, -1):
                            if has_SIGINT(): break
                            key, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, _ttl, _kflags = io_read_key(key_fp, row_id)
                            jdb = f_delete(fp, key, row=row_id, read_value=False, key_flags=_quiet)
                            if isinstance(jdb, JDb) and files_obj.is_group(jdb.files_obj, key):
                                jdb.remove_fast(jdb, key_flags=_quiet)
                    return

                for kk in key:
                    keys.add(kk if isinstance(kk, str) else str(kk))

        if not keys:
            return

        with self.open(read_only=True) as fp:
            io = self.io
            if io.n_records == 0:
                return

            key_fp = fp[-1]
            key_table = io.key_table
            while True:
                keys = keys.intersection(key_table)
                if not keys:
                    return

                io, fp, key_fp, sync_chg = self.f_get_write_fp(fp)
                if not sync_chg:
                    break

            has_SIGINT = self.file_lock.has_SIGINT
            f_delete = self.f_delete
            files_obj = self.files_obj
            keys = [(key_table.get_both(_key, fp=key_fp) + (_key,)) for _key in keys]

            # pre-flight: refuse the whole batch rather than delete half of it
            if not (pop_transient_flags(key_flags)[0] if key_flags is not None else 0) & (KF_UNLOCK | KF_QUIET):
                for _row_id,_kflags,_key in keys:
                    if _row_id >= 0 and _kflags & DELETE_LOCK_MASK:
                        raise locked_error(_key, _kflags, DELETE_LOCK_MASK, 'delete')

            keys.sort(reverse=True)
            _wr_flags = (key_flags + '+q') if isinstance(key_flags, str) else (int(key_flags or 0) | KF_QUIET)
            for row,_kflags,key in keys:
                if has_SIGINT():
                    break

                try:
                    jdb = f_delete(fp, key, row=row, read_value=False, key_flags=_wr_flags)
                    if isinstance(jdb, JDb) and files_obj.is_group(jdb.files_obj, key): # pragma: no cover
                        jdb.remove_fast(jdb, key_flags=_wr_flags) # NEVER

                # Not a gzip file
                except OSError: # pragma: no cover
                    f_delete(fp, key, read_value=False, key_flags=_wr_flags)

                except KeyError: # pragma: no cover
                    pass

    def rename(self, keys:Dict[str,str]) -> Dict[str,str]:
        """Rename records in the database.

        ``keys`` is a dict mapping old names to new names (e.g. ``{'user_1': 'alice', 'user_2': 'bob'}``).

        Args:
            keys (Dict[str, str]): Mapping of old key name to new key name.

        Returns:
            Dict[str, str]: The renames that were actually applied.

        Raises:
            TypeError: If ``keys`` is not a dict.
        """
        if not isinstance(keys, dict):
            raise TypeError(keys)

        ret = {}
        if keys:
            with self.open(read_only=True) as fp:
                has_SIGINT = self.file_lock.has_SIGINT
                f_rename = self.f_rename
                for key,new_key in keys.items():
                    if has_SIGINT():
                        break

                    if key != new_key:
                        try:
                            if f_rename(fp, key, new_key):
                                ret[key] = new_key

                        except KeyError:
                            print(Style(f'Exception: {key} -> {new_key} already exist', yellow=1))

        return ret

    def check_error(self, parent:str='', level:int=0, fix_it:bool=False, verbose:bool=True) -> dict:
        """Scan the database for index/data inconsistencies, optionally recursing into group databases.

        Args:
            parent (str, optional): Dotted path of the parent database, used for reporting. Defaults to ''.
            level (int, optional): Current recursion depth into group databases. Defaults to 0.
            fix_it (bool, optional): If True, attempt to repair errors found. Defaults to False.
            verbose (bool, optional): If True, print diagnostics as the scan runs. Defaults to True.

        Returns:
            dict: The errors found, keyed by database path.
        """
        error = {}
        del_parts = {}
        cache = []
        keys = {}
        cnt = 0
        is_unsync = self.fsize == 0
        with self.open(read_only=not fix_it) as fp:
            has_SIGINT = self.file_lock.has_SIGINT
            self._cache.clear()
            io, fp, key_fp = self.f_get_fp(fp)
            if verbose:
                print(Style(f'[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] checking #{io.n_records:,}/{io.n_lines:,} [fix:{"Y" if fix_it else "N"}]', bright=1))

            io_read_key = io.read_key
            f_get_group = self.f_get_group
            if level > 0: # pragma: no cover
                for grp_name in io.group_iter(key_fp):
                    if has_SIGINT(): return error
                    group = f_get_group(fp, grp_name)
                    if isinstance(group, JDb):
                        full_key = f'{SEP_SYM}{grp_name}' if not parent else f'{parent}{SEP_SYM}{grp_name}'
                        _error = group.check_error(parent=full_key, level=level-1, fix_it=fix_it, verbose=False)
                        for _row, _key in _error.items():
                            error[f'{full_key}#{_row}'] = _key

                        print(Style(f'[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{full_key}] #{group.n_records:,}/{group.n_lines:,}! {len(_error)} -> {len(error)}', red=len(_error) > 0, green=not _error, bright=1))

            for row_id in range(io.n_lines):
                if has_SIGINT():
                    return error

                try:
                    key, file_id, offset, row_size, val_size, _ver, _cdays, _mdays, _ttl, _kflags = io_read_key(key_fp, row_id)
                except TypeError as e: # pragma: no cover
                    print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|error: {row_id}/{io.n_records}/{io.n_lines} {e}', red=1))
                    if fix_it:
                        io.write_key(key_fp, row_id, '', 0, 0, 0, 0)
                        continue

                    raise e

                if row_size > 0:
                    cache.append((file_id, offset, offset+row_size, val_size, row_id, key))

                if row_id >= io.n_records:
                    continue

                if key in keys: # pragma: no cover
                    _row_id = keys.get(key, -1)
                    val_a = val_b = None
                    try:
                        val_a = self.f_read(fp, key, row=row_id, copy=False)

                    except:
                        error[row_id] = (key, f'{file_id}:{offset}+{val_size}/{row_size}' if row_size > 0 else '', -1, -_row_id)
                        del_parts[row_id] = (file_id, offset, row_size, key)

                    if _row_id >= 0:
                        _key, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, _ttl, _kflags = io_read_key(key_fp, _row_id)
                        try:
                            val_b = self.f_read(fp, _key, row=_row_id, copy=False)
                            if row_id not in error:
                                error[row_id] = (key, f'{file_id}:{offset}+{val_size}/{row_size}' if row_size > 0 else '', -1, -_row_id)
                                del_parts[row_id] = (file_id, offset, row_size, key)
                                val_a = None

                        except:
                            error[_row_id] = (_key, f'{_file_id}:{_offset}+{_val_size}/{_row_size}' if _row_size > 0 else '', -1, -row_id)
                            del_parts[_row_id] = (_file_id, _offset, _row_size, _key)

                    if val_b is None and val_a is not None:
                        keys[key] = row_id

                else:
                    keys[key] = row_id

            print(Style(f'CHK0 err:{len(error)} cache:{len(cache)} {io.n_records}/{io.n_lines}', red=len(error) > 0))
            keys.clear()
            cache.sort()
            total = len(cache)
            miss_parts = []
            # fail_parts = []
            chk_parts = {}
            rep_parts = {}
            if total > 1:
                curr_file_id = -1
                curr_vsize = curr_row = curr_offset = file_size = next_offset = record_cnt = 0
                curr_key = ''
                for ii in range(total):
                    if has_SIGINT():
                        return error

                    file_id1, head1, tail1, size1, row1, key1 = cache[ii]
                    if curr_file_id != file_id1:
                        if curr_file_id >= 0: # pragma: no cover
                            print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|finish file_id:{curr_file_id} offset:{next_offset:,} tb:{file_size:,} records:{record_cnt:,}', green=1, bg_red=file_size!=next_offset))

                        curr_file_id = file_id1
                        file_size = io.file_table[curr_file_id]
                        if head1 > 0:
                            print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|miss. file_id:{curr_file_id} expect:0 diff:{head1:,} tb:{file_size:,}', yellow=1))
                            miss_parts.append((curr_file_id, 0, head1))

                        curr_offset = head1
                        next_offset = tail1
                        curr_vsize = size1
                        curr_row = row1
                        curr_key = key1
                        record_cnt = 0
                        print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|check file_id:{curr_file_id} tb:{file_size:,}', cyan=0))

                    elif head1 == next_offset:
                        curr_offset = head1
                        next_offset = tail1
                        curr_vsize = size1
                        curr_row = row1
                        curr_key = key1
                    else:
                        if head1 > next_offset: # pragma: no cover
                            print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|miss.. file_id:{curr_file_id} expect:{next_offset:,} diff:{head1-next_offset:,} tb:{file_size:,}', yellow=1))
                            miss_parts.append((curr_file_id, next_offset, head1-next_offset))
                            curr_offset = head1
                            next_offset = tail1

                        elif head1 == curr_offset and tail1 == next_offset: # pragma: no cover
                            rep_parts[row1] = curr_file_id, head1, tail1-head1, key1

                        else: # pragma: no cover
                            val_size1 = val_size2 = 0
                            if row1 not in chk_parts:
                                try:
                                    if row1 < io.n_records:
                                        val1 = self.f_read(fp, key1, row=row1, copy=False)
                                        if size1 > 0:
                                            chk_parts[row1] = val_size1 = size1
                                        else:
                                            _bytes = io.dumps_with_zip(val1)
                                            chk_parts[row1] = val_size1 = len(_bytes)
                                            size1 = min(tail1-head1, val_size1)
                                    else:
                                        chk_parts[row1] = 0
                                except:
                                    chk_parts[row1] = -1
                            else:
                                val_size1 = chk_parts.get(row1, 0)

                            if curr_row not in chk_parts:
                                try:
                                    if curr_row < io.n_records:
                                        val2 = self.f_read(fp, curr_key, row=curr_row, copy=False)
                                        if curr_vsize > 0:
                                            chk_parts[curr_row] = val_size2 = curr_vsize
                                        else:
                                            _bytes = io.dumps_with_zip(val2)
                                            chk_parts[curr_row] = val_size2 = len(_bytes)
                                            curr_vsize = min(next_offset-curr_offset, val_size2)
                                    else:
                                        chk_parts[curr_row] = 0
                                except:
                                    chk_parts[curr_row] = -1
                            else:
                                val_size2 = chk_parts.get(curr_row, 0)

                            print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|fail file_id:{curr_file_id} prev:{curr_offset:,}~{next_offset:,}:{val_size2} vs {head1:,}~{tail1:,}:{val_size1} | records:{record_cnt+1} tb:{file_size:,}', red=1))

                            if val_size1 > 0 and val_size2 <= 0: # pylint: disable=R
                                # |xxxx]          [xxxxxxx]
                                #    [vvvv]          [vvv]
                                del_parts[curr_row] = (curr_file_id, curr_offset, head1-curr_offset, curr_key)
                                curr_offset = head1
                                next_offset = max(tail1, next_offset)
                                curr_vsize = size1
                                curr_row = row1
                                curr_key = key1

                            elif val_size1 <= 0 and val_size2 > 0: # pylint: disable=R
                                # |vvvv]          [vvvvvvv]
                                #    [xxxx]          [xxx]
                                del_parts[row1] = (curr_file_id, next_offset, tail1-next_offset, key1)

                            elif val_size1 <= 0 and val_size2 <= 0:
                                # [xxxx]           [xxxxxx]
                                #    [xxxx]          [xxx]
                                next_offset = max(tail1, next_offset)
                                del_parts[curr_row] = (curr_file_id, curr_offset, head1-curr_offset, curr_key)
                                del_parts[row1] = (curr_file_id, head1, next_offset-head1, key1)

                            else: # val_size1 > 0 and val_size2 > 0
                                del_parts[curr_row] = (curr_file_id, curr_offset, head1-curr_offset, curr_key)
                                del_parts[row1] = (curr_file_id, next_offset, tail1-next_offset, key1)
                                curr_offset = head1
                                next_offset = max(tail1, next_offset)
                                curr_vsize = size1
                                curr_row = row1
                                curr_key = key1

                            # fail_parts.append((curr_file_id, curr_offset, next_offset-curr_offset, curr_row, curr_key, curr_vsize, val_size2, head1, tail1-head1, row1, key1, size1, val_size1))

                    record_cnt += 1
                    jj = ii + 1
                    if jj < total:
                        file_id2, head2, tail2, size2, row2, key2 = cache[jj]
                        if file_id2 == file_id1 and head1 <= head2 < tail1: # pragma: no cover
                            val_size1 = val_size2 = 0
                            if row1 not in chk_parts:
                                try:
                                    if row1 < io.n_records:
                                        val1 = self.f_read(fp, key1, row=row1, copy=False)
                                        if size1 > 0:
                                            chk_parts[row1] = val_size1 = size1
                                        else:
                                            _bytes = io.dumps_with_zip(val1)
                                            chk_parts[row1] = val_size1 = len(_bytes)
                                            size1 = min(tail1-head1, val_size1)
                                    else:
                                        chk_parts[row1] = 0
                                except:
                                    chk_parts[row1] = -1
                            else:
                                val_size1 = chk_parts.get(row1, 0)
                                if size1 == 0:
                                    size1 = min(tail1-head1, val_size1)

                            if row2 not in chk_parts:
                                try:
                                    if row2 < io.n_records:
                                        val2 = self.f_read(fp, key2, row=row2, copy=False)
                                        if size2 > 0:
                                            chk_parts[row2] = val_size2 = size2
                                        else:
                                            _bytes = io.dumps_with_zip(val2)
                                            chk_parts[row2] = val_size2 = len(_bytes)
                                            size2 = min(tail2-head2, val_size2)
                                    else:
                                        if val_size1 > 0 and head1+size1 <= head2:
                                            if size2 > 0:
                                                chk_parts[row2] = val_size2 = size2
                                            else:
                                                chk_parts[row2] = tail2-head2
                                        else:
                                            chk_parts[row2] = 0
                                except:
                                    chk_parts[row2] = -1
                            else:
                                val_size2 = chk_parts.get(row2, 0)
                                if size2 == 0:
                                    size2 = min(tail2-head2, val_size2)

                            fix_offset1 = fix_size1 = -1
                            if val_size1 > 0:
                                if size1 < val_size1:
                                    pass
                                elif head1+size1 <= head2:
                                    fix_offset1 = head1
                                    fix_size1 = head2 - head1
                                else:
                                    fix_offset1 = head1
                                    fix_size1 = size1

                            fix_offset2 = fix_size2 = -1
                            if val_size2 > 0 :
                                if size2 < val_size2:
                                    pass
                                elif head2+size2 <= tail2:
                                    fix_offset2 = head2
                                    fix_size2 = tail2 - head2
                                else:
                                    fix_offset2 = head2
                                    fix_size2 = size2

                            if fix_offset1 >= 0:
                                _key, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, _ttl, _kflags = io.read_key(key_fp, row1)
                                fix_val_size = val_size1 if _val_size == 0 else _val_size
                                if file_id1 == _file_id and _offset == fix_offset1 and _row_size >= fix_size1 and _key == key1:
                                    if fix_it:
                                        io.write_key(key_fp, row1, key1, _file_id, _offset, fix_size1, fix_val_size, _ver, _cdays, _mdays, _ttl, flags=_kflags)
                                        print(Style(f'[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] FIX {_key} row:{row1} @{_file_id}:{_offset} size:{_val_size}/{_row_size} -> {fix_val_size}/{fix_size1} ', green=1, bright=1))
                                    else:
                                        print(Style(f'[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] TRY {_key} row:{row1} @{_file_id}:{_offset} size:{_val_size}/{_row_size} -> {fix_val_size}/{fix_size1} ', green=1))
                                else:
                                    error[row1] = (key1, f'{file_id1}:{head1}+{fix_size1 if fix_size1 > 0 else 0}/{tail1-head1}', fix_offset1, fix_size1)
                            else:
                                error[row1] = (key1, f'{file_id1}:{head1}+{fix_size1 if fix_size1 > 0 else 0}/{tail1-head1}', fix_offset1, fix_size1)

                            if fix_offset2 >= 0:
                                _key, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, _ttl, _kflags = io.read_key(key_fp, row2)
                                fix_val_size = val_size2 if _val_size == 0 else _val_size
                                if file_id2 == _file_id and _offset == fix_offset2 and _row_size >= fix_size2 and _key == key2:
                                    if fix_it:
                                        io.write_key(key_fp, row2, key2, _file_id, _offset, fix_size2, fix_val_size, _ver, _cdays, _mdays, _ttl, flags=_kflags)
                                        print(Style(f'[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] FIX {_key} row:{row1} @{_file_id}:{_offset} size:{_val_size}/{_row_size} -> {fix_val_size}/{fix_size2} ', green=1, bright=1))
                                    else:
                                        print(Style(f'[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] TRY {_key} row:{row1} @{_file_id}:{_offset} size:{_val_size}/{_row_size} -> {fix_val_size}/{fix_size2} ', green=1))
                                else:
                                    error[row2] = (key2, f'{file_id2}:{head2}+{fix_size2 if fix_size2 > 0 else 0}/{tail2-head2}', fix_offset2, fix_size2)

                            else:
                                error[row2] = (key2, f'{file_id2}:{head2}+{fix_size2 if fix_size2 > 0 else 0}/{tail2-head2}', fix_offset2, fix_size2)

                            if verbose and (row2 in error or row1 in error):
                                print(Style(f'[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] ERROR '\
                                    f'\n\t{row1}:{key1}({file_id1},{head1}+{size1}:{tail1})=>{fix_offset1}+{fix_size1}'\
                                    f'\n\t{row2}:{key2}({file_id2},{head2}+{size2}:{tail2})=>{fix_offset2},{fix_size2}',
                                    yellow=1, bright=(row1 < io.n_records or row2 < io.n_records)))

                            cnt += 1

                    if verbose and (ii % 1000) == 0:
                        print('.' if cnt == 0 else 'x', end='', flush=True)
                        cnt = 0

                print(Style(f'\nRESULT err:{len(error)} miss:{len(miss_parts)} del:{len(del_parts)} rep:{len(rep_parts)}', yellow=1))
                if fix_it and (miss_parts or del_parts or rep_parts):
                    for _ in range(10): # pragma: no cover
                        if has_SIGINT():
                            return error

                        sleep(10)

                if miss_parts:
                    if fix_it:
                        for (_file_id, _offset, _size) in miss_parts:  # pragma: no cover
                            io.write_key(key_fp, io.n_lines, '', _file_id, _offset, _size, 0)
                            print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] ADD row:{io.n_lines} @{_file_id}:{_offset}+{_size}', green=1, bright=1))
                            io.n_lines += 1
                            io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF

                    print('\nMISS:', miss_parts, '\nDEL:', del_parts, '\nCHK:', chk_parts, '\nREP:', rep_parts)

                key_table = io.key_table
                if del_parts:
                    if fix_it: # pragma: no cover
                        for row_id,(_file_id, _offset, _size, _key) in del_parts.items():
                            record_t = io.n_records-1
                            if row_id > record_t:
                                io.write_key(key_fp, row_id, '', 0, 0, 0, 0)
                                io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                                continue

                            if row_id < record_t:
                                key_table.pop(_key, fp=key_fp)
                                rec_args = io.copy_key(key_fp, record_t, row_id, decode=True)
                                key_table.set(rec_args[0], row_id, rec_args[-1])
                                io.swap_id = (io.swap_id + 1) & 0X_7FF_FFFF_FFFF

                            print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] DEL row:{row_id}/{record_t+1} @{_file_id}:{_offset}+{_size}', cyan=1, bright=1))
                            io.n_records = max(io.n_records - 1, 0) # must before write_key, after key_table.pop
                            io.write_key(key_fp, record_t, '', _file_id, _offset, _size, 0)
                            io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                            io.remv_id = (io.remv_id + 1) & 0X_7FF_FFFF_FFFF

                if rep_parts:
                    if fix_it: # pragma: no cover
                        for row_id,(_file_id, _offset, _size, _key) in rep_parts.items():
                            line_t = io.n_lines - 1
                            if row_id < line_t:
                                rec_args = io.read_key(key_fp, line_t)
                                io.write_key(key_fp, row_id, *rec_args)

                            print(Style(f'\n[{level}|{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io.key_limit_str}|{parent}] REP row:{row_id}/{line_t+1} @{_file_id}:{_offset}+{_size}', cyan=1, bright=1))
                            io.write_key(key_fp, line_t, '', 0, 0, 0, 0)
                            io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                            key_table.pop(_key, fp=key_fp)

        if is_unsync: # pragma: no cover
            self.unsync()

        return error

    def add_group(self, key:str) -> JDb:
        """Create a new group (nested sub-database) under this database.

        Args:
            key (str): Name of the group's subfolder. Must be alphanumeric/underscore only.

        Returns:
            JDb: The newly created group database.

        Raises:
            KeyError: If ``key`` contains characters other than letters, digits, or underscores.
        """
        if self.io._undo is not None and self.file_lock.mode == 'w':
            raise JValueError('cannot run inside transaction(): it is not reversible')

        if not re_match(r'^\w+$', key):
            raise KeyError

        with self.open(read_only=True) as fp:
            group = self.f_get_group(fp, key)
            if group is None:
                group = self.create_jdb(KEY_file=self.files_obj.add_group(key))
                self.f_write(fp, key, group)

            return group

    def del_group(self, key:str) -> Optional[JDb]:
        """Remove the group record ``key`` from this database.

        Only the record is removed; the group's own data is left intact so that
        :meth:`unremove` can bring it back. Destroying the group's storage is
        :meth:`remove`'s job -- it gates that on :meth:`JFilesBase.is_group` so a
        shared or linked group is never touched.
        
        Args:
            key (str): The group's key.

        Returns:
            Optional[JDb]: The removed group, or ``None`` if it doesn't exist.
        """
        if self.io._undo is not None and self.file_lock.mode == 'w':
            raise JValueError('cannot run inside transaction(): it is not reversible')

        if not re_match(r'^\w+$', key):
            raise KeyError

        with self.open(read_only=True) as fp:
            group = self.f_get_group(fp, key)
            if isinstance(group, JDb):
                self.f_delete(fp, key, read_value=False, flags=JFlag(0))
            return group

    @contextmanager
    def transaction(self) -> Generator[Dict[int,IO], None, None]:
        """Write session with all-or-nothing rollback.

        Everything written inside the block is undone if the block leaves through
        an exception, and kept otherwise. The whole block runs under one write
        lock, so no other thread or process ever observes a partial transaction.

        Rollback is *physical*: every KEY index row the block touches has its
        pre-image recorded the first time it changes, and the pre-images, the
        header counters, the index length and the VAL high-water marks are put
        back on the way out. It does not walk :meth:`revert` back over the parked
        history rows, so it also undoes deletes, batch inserts and renames, and it
        works on a database opened without :attr:`JFlag.REVERT`.

        For that to hold, the block writes **append-only**: no dead index row and
        no dead VAL slot is handed out while it is open (a ``flags`` argument is
        read as if it carried :attr:`JFlag.REVERT`), because the bytes in them are
        exactly what a rollback has to restore. A long transaction therefore grows
        the files more than the same writes outside one would; :meth:`recycle`
        takes the difference back.
 
        Nesting is a savepoint. An inner ``transaction()`` records its own
        pre-images, so an exception caught inside the outer block rolls back only
        what the inner block wrote; when the inner block succeeds its pre-images
        are handed to the outer level, so an outer rollback still reaches the
        state from before either block.

        Yields:
            Dict[int, IO]: The thread's file-pointer table. Index ``-1`` maps
            to the KEY file pointer; VAL file pointers are added on demand.

        Raises:
            JValueError: If an operation that cannot be undone is called inside
                the block (see the note below).

        Note:
            **Not crash safe.** The undo log lives in memory: an exception is
            undone, a ``kill -9`` is not. What survives a crash is unchanged
            from writing without a transaction.

            **VAL space is not reclaimed.** Rollback restores the KEY index only;
            bytes appended to the VAL files become dead space that
            :meth:`recycle` collects.

            **Irreversible operations are refused** inside the block, because
            they change things outside the KEY index -- :meth:`add_group`,
            :meth:`del_group`, :meth:`recycle`, :meth:`clear`,
            :meth:`resize_index_size` and :meth:`change_KEY` raise
            :class:`JValueError` rather than silently escaping the rollback.

            **Groups are not covered.** A group is a separate KEY file with its
            own index, so a write routed into one -- ``jdb['grp:::k'] = v``, or
            anything done through a group handle -- survives the rollback. Run a
            :meth:`transaction` on the group itself for that.

            **A widened index survives.** A key too long for the current
            ``index_size`` rebuilds the KEY file through :meth:`JIo.resize_keys`;
            the rows are rolled back but the wider row size stays, which changes
            nothing a caller can observe.

            **Rollback costs a full index reload** (``load_keys(force=True)``),
            so it is O(``n_lines``) -- fine on an error path, not something to
            drive a loop with.

        Example:
            >>> jdb['a'] = 1
            >>> try:
            ...     with jdb.transaction():
            ...         jdb['a'] = 99
            ...         jdb['b'] = 2
            ...         del jdb['a']
            ...         raise RuntimeError('nope')
            ... except RuntimeError:
            ...     pass
            >>> jdb['a'], 'b' in jdb
            (1, False)
        """
        error = None
        with self.open(read_only=False) as fp: # pylint: disable=contextmanager-generator-missing-cleanup
            io, fp, key_fp = self.f_get_fp(fp)
            safe_line = self.safe_line
            chg_keys = set(self.chg_keys)
            io.undo_begin()
            self.chg_keys.clear()
            try:
                yield fp

            except BaseException as e: # pylint: disable=broad-except
                # the rollback must finish *inside* open(), but the exception must leave *outside* it
                error = e

            cur_io, fp, key_fp = self.f_get_fp(fp)
            if cur_io is not io or io._undo is None: # pragma: no cover
                if error is None:
                    error = JValueError('transaction(): the KEY index was re-initialized, the undo log is gone')
            elif error is None:
                io.undo_commit()
            else:
                io.undo_rollback(key_fp)
                self._cache.clear()
                self.chg_keys.clear()
                self.chg_keys.update(chg_keys)
                self.safe_line = safe_line if io.n_lines > safe_line else io.n_lines
                self.fsize = io.file_size

        if error is not None:
            raise error

    def _get_dead_row(self, key_fp:IO, key:str, req_size:int, \
            flags:Optional[JFlag]=None, \
            max_wsize:Optional[int]=None) -> Tuple[int,int,int,int,int]:
        """Internal: find a reusable "dead" row in the index to reuse for a new write.

        Args:
            key_fp (IO): The open stream pointer of the KEY index file.
            key (str): The target key name currently undergoing the write operation.
            req_size (int): The space capacity required for the newly written binary data.
            flags (Optional[JFlag], optional): Operation flags controlling whether space Revert or Split is allowed.
            max_wsize (Optional[int], optional): The maximum search window length for finding dead lines.

        Returns:
            Tuple[int, int, int, int, int]: Contains (safe baseline row, found reusable row number, file ID, offset, block size).
            The reusable row number is ``-1`` when nothing may be reused -- including
            when the dead region is still inside the :attr:`min_safe` reserve -- and
            the caller then appends a fresh row.

        Note:
            This is the only place a row is taken *back* for reuse, which is why
            :attr:`min_safe` is enforced here alone. The other sites that derive a
            SAFE boundary (:meth:`f_write`, :meth:`f_delete`, :meth:`f_undelete`)
            only move rows within the index; none of them reclaims, so none of them
            can breach the reserve.
        """
        io = self.io
        n_lines = io.n_lines
        n_records = io.n_records
        if F_REVERT & flags:
            # min_safe holds the first `min_safe` rows out of reach, so a record's
            # previous versions survive long enough for history()/revert() to reach
            # them. Clamping to n_lines makes it self-limiting: while the region is
            # below the reserve there is nothing to reuse, so the write appends a row
            # and the region grows until it reaches the floor -- then reuse resumes.
            start_line = safe_line = min(max(self.safe_line, n_records + self.min_safe), n_lines)
            chg_keys = self.chg_keys
            if key not in chg_keys:
                chg_keys.add(key)
                self.safe_line = safe_line + 1
        else:
            start_line = safe_line = n_records

        if io._undo is not None:
            return start_line, -1, 0, 0, 0

        extra_rows = n_lines - safe_line
        if extra_rows > 0 and req_size >= 0:
            row, file_id, offset, row_size = io.get_dead_row(safe_line, req_size)
            if n_lines > row >= safe_line:
                if row_size >= req_size > 0:
                    if F_SPLIT & flags:
                        min_value_size = io.min_value_size
                        split_size = max(min_value_size, int(req_size * (1 + io.reserved_rate)))
                        if row_size >= (split_size + max(64, min_value_size)):
                            new_offset = offset + split_size
                            new_size = row_size - split_size
                            io.n_lines += 1
                            io.write_key(key_fp, n_lines, '', file_id, new_offset, new_size, 0, 0)
                            io.write_key(key_fp, row, '', file_id, offset, split_size, 0, 0)
                            row_size = split_size

                return start_line, row, file_id, offset, row_size

            max_wsize = self.max_wsize if max_wsize is None else max_wsize
            if max_wsize > 0:
                ext_row = -1
                window_size = min(max_wsize, io.window_size)
                start_row = safe_line + randint(0, extra_rows // window_size) * window_size
                row = min(n_lines, start_row + window_size)
                for (_dead_key, file_id, offset, row_size, __s, __v, __cd, __md, __tl, _kflags) in io.KEY_iter(key_fp, start_row, row, reverse=True, n_rows=window_size):
                    row -= 1
                    if req_size == 0:
                        if row_size == 0:
                            return start_line, row, file_id, offset, row_size

                    elif row_size >= req_size:
                        if F_SPLIT & flags:
                            min_value_size = io.min_value_size
                            split_size = max(min_value_size, int(req_size * (1 + io.reserved_rate)))
                            if row_size >= (split_size + max(64, min_value_size)):
                                new_offset = offset + split_size
                                new_size = row_size - split_size
                                if ext_row < 0:
                                    io.n_lines += 1
                                    io.write_key(key_fp, n_lines, '', file_id, new_offset, new_size, 0, 0)
                                else:
                                    io.write_key(key_fp, ext_row, '', file_id, new_offset, new_size, 0, 0)

                                io.write_key(key_fp, row, '', file_id, offset, split_size, 0, 0)
                                row_size = split_size

                        return start_line, row, file_id, offset, row_size

                    elif row_size == 0:
                        ext_row = row

        return start_line, -1, 0, 0, 0

    def f_link_write(self, fp_dict:Dict[int,IO], key:str, target:str, val:Any, \
            cdays:int=-1, mdays:int=-1, \
            ttl:Union[int,float,timedelta]=-1, \
            flags:Optional[int]=None, \
            max_wsize:int=0, \
            overwrite:bool=True, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> bool:
        """Internal: write through a link to whatever it points at.

        Walks the target path with :meth:`JDbReader.f_link_step`, descending
        into groups as needed, and performs the write in the database that
        actually owns the leaf record.

        Args:
            fp_dict (Dict[int, IO]): Open file handles of *this* database.
            key (str): The link's own key, for error messages.
            target (str): The target path, relative to this database.
            val (Any): The value to store.
            cdays (int, optional): Passed to :meth:`f_write`. Defaults to -1.
            mdays (int, optional): Passed to :meth:`f_write`. Defaults to -1.
            ttl (int, optional): Passed to :meth:`f_write`. Defaults to -1.
            flags (Optional[int], optional): Passed to :meth:`f_write`. Defaults to None.
            max_wsize (int, optional): Passed to :meth:`f_write`. Defaults to 0.
            overwrite (bool, optional): Passed to :meth:`f_write`. Defaults to True.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Passed to
                :meth:`f_write`, so it lands on the *target*, which is where the
                value lives. Use :attr:`JKeyFlag.NO_FOLLOW` on the link's own
                :meth:`f_write` to flag the link row instead. Defaults to None.

        Returns:
            bool: ``True`` if the target was written. ``False`` when the write is
            refused: a link to a folder cannot be overwritten by a value (use
            ``jdb[link][name] = ...`` instead), and no write through a link may
            turn its target into a group.
        """
        if isinstance(val, JDbReader):
            # a link must never end up pointing at a group it did not point at
            return False

        kind, obj, rest = self.f_link_step(fp_dict, key, target)
        if kind == 'group':
            return False

        if kind == 'descend':
            if isinstance(obj, JDb):
                with obj.open(read_only=False) as grp_fp:
                    return obj.f_link_write(grp_fp, key, rest, val, cdays=cdays, mdays=mdays, ttl=ttl, flags=flags, max_wsize=max_wsize, overwrite=overwrite, key_flags=key_flags)

            return False

        return self.f_write(fp_dict, obj, val, cdays=cdays, mdays=mdays, ttl=ttl, flags=flags, max_wsize=max_wsize, overwrite=overwrite, key_flags=key_flags)

    def f_write_key(self, fp_dict:Dict[int,IO], key:str, \
            new_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            ttl:Optional[Union[int,float,timedelta]]=None, \
            days:Optional[Union[int,float,str,dt_date,datetime]]=None, \
            mdays:Union[int,float]=-1) -> bool:
        """Rewrite one record's KEY index row -- its flags, TTL and/or dates -- leaving the value alone.

        Only the KEY index row is touched: the VAL files are untouched and no row is
        allocated, which is what :meth:`set_key_flags`, ``jdb.keys[key] = date`` and
        :meth:`f_write` all need when the stored value already matches. Every field
        defaults to "keep what is there", so a caller names only what it changes.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            key (str): The record key. Must already exist.
            new_flags (Optional[Union[str, int, JKeyFlag]], optional): The record's new
                :class:`JKeyFlag` bits. A ``chmod``-style string is *relative*
                (``'+h-c'`` sets HIDDEN and clears NO_CACHE); an ``int``/
                :class:`JKeyFlag` is *absolute*. :attr:`JKeyFlag.GROUP` /
                :attr:`JKeyFlag.LINK` describe what the value is, so they are kept
                from the row and never taken from here, and :attr:`JKeyFlag.EXPIRE` is
                re-derived from the stored ttl. ``None`` keeps the row's flags.
                Defaults to None.
            ttl (Optional[Union[int, float, timedelta]], optional): Days after the
                row's modified date; see :func:`conv_ttl`. ``0`` clears an existing
                TTL, ``None`` keeps it. Defaults to None.
            days (Optional[Union[int, float, str, dt_date, datetime]], optional): The
                record's dates, as ``'YYYY-MM-DD'``, ``'YYYY-MM-DD YYYY-MM-DD'``, a
                date/datetime or a packed day number. ``-1`` stamps today. Passing any
                value re-dates the record, which counts as a new version; ``None``
                keeps both dates and the version. Defaults to None.
            mdays (Union[int, float], optional): Modified day number, used when
                ``days`` is not given -- a sub-day TTL keeps the minute-of-day in the
                fraction. ``-1`` keeps the row's own. Defaults to -1.

        Returns:
            bool: True if the row was found and actually rewritten. A record that
            already holds the requested metadata is left alone and reports False.

        Example:
            >>> with jdb.open(read_only=False) as fp:
            ...     jdb.f_write_key(fp, 'audit', '+r', ttl=30)   # read-only, expires in 30d
            ...     jdb.f_write_key(fp, 'audit', days='2026-08-29')
            True
        """
        key = str(key) if not isinstance(key, str) else key
        if days is not None and not isinstance(days, int):
            try:
                days = JIo.z_conv_str_to_days(days) if isinstance(days, str) else JIo.z_conv_days(days)
            except ValueError: # pragma: no cover
                return False

        try:
            io, fp_dict, key_fp, _sync_chg = self.f_get_write_fp(fp_dict)
            key_table = io.key_table
            row = key_table.get(key, -1, fp=key_fp)
            if not io.n_records > row >= 0:
                return False

            _key, file_id, offset, row_size, val_size, ver, old_cdays, old_mdays, old_ttl, old_kflags = io.read_key(key_fp, row)
            if _key != key: # pragma: no cover
                return False

            if new_flags is None and ttl is None:
                new_ttl, new_kflags = old_ttl, old_kflags   # dates only: nothing to re-derive
            else:
                new_ttl = old_ttl if ttl is None else ((0 if ttl <= 0 else min(ttl, MAX_TTL_DAYS)) if ttl.__class__ is int else max(0, conv_ttl(ttl)))
                if isinstance(new_flags, str):
                    set_mask, clr_mask = conv_to_key_flags(new_flags)
                    new_kflags = (old_kflags | set_mask) & ~clr_mask
                else:
                    new_kflags = int(new_flags) if new_flags is not None else old_kflags

                new_kflags = (new_kflags & WRITABLE_FLAG_MASK) | (old_kflags & DERIVED_FLAG_MASK) | (KF_EXPIRE if new_ttl > 0 else 0)

            new_cdays = old_cdays
            if days is None:
                new_ver = ver                       # a metadata edit keeps the version
                new_mdays = old_mdays if mdays < 0 else mdays
            else:
                new_ver = None                      # re-dating a record is a new version
                if days < 0:
                    new_cdays = new_mdays = io.days # today

                elif not days & OLD_DAY_MASK and days & NEW_DAY_MASK:
                    # mdate only form (jdb.keys[key] = date): keep the cdate unless the new date precedes it
                    _delta = (days & NEW_DAY_MASK) >> NEW_DAY_SHIFT
                    new_cdays = old_cdays if _delta >= old_cdays else _delta
                    new_mdays = _delta
                else:
                    new_cdays = days & OLD_DAY_MASK
                    new_mdays = new_cdays + ((days & NEW_DAY_MASK) >> NEW_DAY_SHIFT)

            if new_kflags == old_kflags and new_ttl == old_ttl and new_mdays == old_mdays and new_cdays == old_cdays:
                return False

            io.notify_op = 'M'
            try:
                io.write_key(key_fp, row, key, file_id, offset, row_size, val_size, new_ver, new_cdays, new_mdays, new_ttl, flags=new_kflags)
            finally:
                io.notify_op = None

            io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
            if new_kflags != old_kflags:
                if new_kflags & KF_NO_CACHE:
                    self._cache.pop(key, None)

                key_table.set(key, row, new_kflags)

            return True

        except KeyError: # pragma: no cover
            return False

    def f_write_dc(self, fp_dict:Dict[int,IO], data:Any, \
            cdays:int=-1, mdays:int=-1, \
            ttl:Union[int,float,timedelta]=-1,\
            flags:Optional[JFlag]=None, \
            max_wsize:Optional[int]=None, \
            overwrite:bool=False,\
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            vfile_args:Optional[list]=None) -> bool:
        """Write one dataclass instance as a record, using its ``id`` field as the key.

        The instance is flattened into a plain ``dict`` -- ``id`` is lifted out to
        become the record key and is *not* duplicated inside the value -- then
        handed to :meth:`f_write`. Because the stored value is an ordinary dict,
        the record stays queryable by :class:`Query`, exportable by
        :meth:`to_csv`, and readable under every data_type.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            data (Any): The dataclass instance to store. Its class must declare an
                ``id`` field, and that field must be non-empty.
            cdays (int, optional): Creation day index; see :meth:`f_write`. Defaults to -1.
            mdays (int, optional): Last-modified day index; see :meth:`f_write`. Defaults to -1.
            ttl (int, optional): Lifetime in days; see :meth:`f_write`. Defaults to -1.
            flags (Optional[JFlag], optional): Behavioral modifiers. Defaults to None.
            max_wsize (Optional[int], optional): Max dead rows to scan when reusing space. Defaults to None.
            overwrite (bool, optional): Overwrite in place instead of parking the
                old version in a dead row. Defaults to False.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional):
                :class:`JKeyFlag` bits for the record's KEY row. Defaults to None.
            vfile_args (Optional[list], optional): A shared VAL allocation cursor
                passed straight to :meth:`f_write`; see there. Hand the same list
                to a whole run of :meth:`f_write_dc` calls to bump-allocate one
                contiguous span. Defaults to None.

        Returns:
            bool: True if the record was written, False if the write was refused
            (e.g. a :attr:`JKeyFlag.READ_ONLY` record).

        Raises:
            JTypeError: If ``data`` is not a dataclass instance, or holds a field
                type no codec can encode.
            JValueError: If the class has no ``id`` field, or ``id`` is empty.

        Example:
            >>> with jdb.open(read_only=False) as fp:
            ...     jdb.f_write_dc(fp, User(id='u1', name='Alice'), ttl=30)
            True
        """
        return self.f_write(fp_dict, dc_key(data), dc_to_dict(data), cdays=cdays, mdays=mdays,\
                            ttl=ttl, flags=flags, max_wsize=max_wsize, overwrite=overwrite,\
                            key_flags=key_flags, vfile_args=vfile_args)

    def f_write(self, fp_dict:Dict[int,IO], key:str, val:Any, \
            cdays:int=-1, mdays:int=-1, \
            ttl:Union[int,float,timedelta]=-1, \
            flags:Optional[JFlag]=None, \
            max_wsize:Optional[int]=None, \
            overwrite:bool=False, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            vfile_args:Optional[list]=None) -> bool:
        """Internal: serialize and write a value to the database (used by :meth:`set`, :meth:`add`, etc.).

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The record key.
            val (Any): The value to serialize and write.
            cdays (int, optional): Creation day index. ``-1`` (the default) stamps
                a new record with today and leaves an existing record's creation
                date alone. Also accepts a ``date``/``datetime`` or a
                ``'YYYY-MM-DD'`` string; a ``'from~to'`` string sets ``mdays`` too.
                Defaults to -1.
            mdays (int, optional): Last-modified day index; ``-1`` (the default)
                means today, so a rewrite touches the record without disturbing
                its creation date. Same accepted types as ``cdays``. Defaults to -1.
            ttl (int|float|timedelta, optional): Lifetime counted from ``mdays`` -- days as an
                int, days as a float, or a ``timedelta``; see :func:`conv_ttl`. Clamped
                to :data:`MAX_TTL_DAYS`. ``-1`` (the default) keeps whatever the
                record already has and starts a new record without a TTL; ``0``
                explicitly clears an existing TTL. Defaults to -1.
            flags (Optional[JFlag], optional): strategic behavioral modifiers flags. Defaults to None.
            max_wsize (Optional[int], optional): Maximum number of dead rows to search when reusing space. Defaults to None.
            overwrite (bool, optional) : overwrite old value and new value before writing it. Defaults to False
            key_flags (Optional[Union[str, int, JKeyFlag]], optional):
                :class:`JKeyFlag` bits to store on the record's KEY row. ``None`` (the default) keeps whatever the row
                already has, and starts a new record at ``0``. A ``chmod``-style
                string is applied *relative* to those flags -- ``'ra'`` sets
                READ_ONLY and APPEND_ONLY, ``'+h-c'`` sets HIDDEN and clears
                NO_CACHE, and any flag not named is left alone -- while an
                ``int``/:class:`JKeyFlag` *replaces* them outright.
                :attr:`JKeyFlag.GROUP` and :attr:`JKeyFlag.LINK` are never taken
                from here: they describe what the value is, so they are re-derived
                and any such bit passed in is ignored.
            vfile_args (Optional[list], optional): A caller-owned VAL allocation
                cursor, ``[val_fp, file_id, offset]``, shared across a run of
                writes so the run bump-allocates one contiguous span instead of
                asking :meth:`f_get_val_fp` where to put every record. ``None``
                (the default) lets this call pick the file itself, which is the
                unbatched behaviour. When a list is passed, fresh space is taken
                from ``offset`` while the cursor still holds (its file pointer is
                still open and ``offset + row`` still fits ``max_file_size``);
                when it does not, a VAL file is picked as usual and the cursor
                refilled -- so ``max_file_size`` is honoured exactly as before.
                **The list is updated in place** and is meant to be handed
                straight to the next call. Start one with ``[None, -1, 0]``.
                It is consumed only by a write that allocates *new* VAL space: a
                rewrite that reuses its own row, a reclaimed DEAD row, a
                header-inline value and a no-op all leave it untouched. It is
                never forwarded to a link target or a group, which own their own
                storage. Defaults to None.

        Returns:
            bool: True if the write succeeded, False otherwise. A write is
            *refused* -- nothing is written -- when the stored record carries
            :attr:`JKeyFlag.READ_ONLY`, or when it carries
            :attr:`JKeyFlag.APPEND_ONLY` and ``val`` is neither equal to nor a
            strict extension of the stored value -- see
            :func:`is_value_extension`. The refusal raises :class:`JLockError`
            unless ``key_flags`` carries :attr:`JKeyFlag.QUIET` (``'q'``), which
            returns ``False`` the way every version before 3.1 did, or
            :attr:`JKeyFlag.UNLOCK` (``'u'``), which waives the lock instead.
            Enforcing an APPEND_ONLY row costs one extra value read, paid only by
            records that opted in.

            A record carrying :attr:`JKeyFlag.NO_REVERT` is rewritten in place
            instead of parking its previous version in a dead row, even when
            :attr:`JFlag.REVERT` is active. This applies only where the row can
            be reused (header->header, or value->value that still fits); a write
            that changes the storage class must move the row and still parks the
            old value, because that dead row is what makes the old VAL bytes
            reclaimable. The decision is per-row and never touches
            :attr:`safe_line`, so the pending history of other keys survives.

        Raises:
            TypeError: If ``write_hook`` rejects the key/value.
            JLockError: If the record is locked and ``key_flags`` carries neither
                :attr:`JKeyFlag.UNLOCK` nor :attr:`JKeyFlag.QUIET`.
            JValueError: If ``key_flags`` names an unknown flag letter or an
                undefined bit.
        """
        key = str(key) if not isinstance(key, str) else key
        val = bytes(val) if isinstance(val, bytearray) else val

        if self.write_hook and not isinstance(val, JDbReader) and not self.write_hook(key, val):
            raise JTypeError(f'invalid format: key="{key}" val_type={type(val)})')

        if len(key) > MAX_KEY_SIZE:
            raise JKeyError(f'key[{key}] too long (max={MAX_KEY_SIZE})')

        io = self.io
        if not isinstance(cdays, int):
            try:
                cdays = int(io.z_conv_day_num(cdays))       # a creation stamp keeps no minute
            except (ValueError, TypeError): # pragma: no cover
                cdays = -1

        if not isinstance(mdays, int):
            try:
                mdays = io.z_conv_day_num(mdays)
            except (ValueError, TypeError): # pragma: no cover
                mdays = -1

        if cdays > 0 and cdays & NEW_DAY_MASK:
            # a 'from~to' string packs the modified delta above the creation day
            _delta = (cdays & NEW_DAY_MASK) >> NEW_DAY_SHIFT
            cdays &= OLD_DAY_MASK
            mdays = (cdays + _delta) if mdays < 0 else mdays

        flags = int(self.flags) if flags is None else int(flags)
        if io._undo is not None:
            flags |= F_REVERT

        _cache = self._cache
        cache_limit = self._cache_limit
        checked = overwrite
        key_table = io.key_table
        key_fp = fp_dict[-1] if fp_dict else None
        row, old_kflags = key_table.get_both(key, fp=key_fp)
        transient, key_flags = pop_transient_flags(key_flags)
        while True:
            if row >= 0:
                # (Exist + Value|Header)
                # EXCL refuses before anything else, and again after a sync_chg retry
                if transient & KF_EXCL:
                    return False

                if old_kflags & KF_READ_ONLY and not transient & KF_UNLOCK:
                    if not transient & KF_QUIET:
                        raise locked_error(key, old_kflags, WRITE_LOCK_MASK)

                    return False

                if not checked and cache_limit != 0 and key in _cache:
                    if _cache[key] == val:
                        _cache.move_to_end(key, last=True)
                        return False

                    checked = True

                io, fp_dict, key_fp = self.f_get_fp(fp_dict)
                _key, file_id, offset, row_size, val_size, _ver, old_cdays, old_mdays, old_ttl, old_kflags = row_info = io.read_key(key_fp, row)
                if old_kflags & KF_LINK:
                    if not transient & KF_NO_FOLLOW:
                        target = self._f_decode_value(fp_dict, key, file_id, offset, row_size, val_size)
                        return self.f_link_write(fp_dict, key, target, val, cdays=cdays, mdays=mdays, ttl=ttl, flags=flags, max_wsize=max_wsize, overwrite=overwrite, key_flags=key_flags)

                    # NO_FOLLOW: write the link row itself, i.e. retarget it
                    if not isinstance(val, str):
                        raise JTypeError(f'link[{key}] retarget needs a str target, got {type(val)}')

                if old_kflags & KF_APPEND_ONLY and not transient & KF_UNLOCK:
                    _old_val = self.f_decode_value(fp_dict, key, file_id, offset, row_size, val_size, old_kflags, update_cache=False, copy=False)
                    if not is_value_extension(_old_val, val):
                        # rewriting the identical value changes nothing, so it is a no-op, not a refusal
                        if not transient & KF_QUIET and _old_val != val:
                            raise locked_error(key, old_kflags, WRITE_LOCK_MASK)

                        return False

                if isinstance(key_flags, str):
                    set_mask, clr_mask = conv_to_key_flags(key_flags)
                    new_kflags = (old_kflags | set_mask) & ~clr_mask
                else:
                    new_kflags = int(key_flags) if key_flags is not None else old_kflags

                _ttl = (ttl if ttl < 0 else min(ttl, MAX_TTL_DAYS)) if ttl.__class__ is int else conv_ttl(ttl)
                new_ttl = old_ttl if _ttl < 0 else _ttl     # ttl itself may be a timedelta
                new_mdays = mdays if mdays >= 0 else old_mdays if transient & KF_NO_ATIME else (io.days if new_ttl >= 1 else io.live_now) if new_ttl > 0 else io.days
                new_cdays = old_cdays if cdays < 0 else cdays

                new_kflags = (new_kflags & WRITABLE_FLAG_MASK) | (KF_EXPIRE if new_ttl > 0 else 0) | (old_kflags & PAYLOAD_FLAG_MASK if transient & KF_NO_FOLLOW else 0)
                if isinstance(val, JDbReader):
                    new_kflags |= KF_GROUP
                    val = self._set_group(key, val)

                if new_kflags != old_kflags:
                    key_table.set(key, row, new_kflags)

                row_revert = F_REVERT & flags and (new_kflags & KF_NO_REVERT) == 0
                safe_line = min(max(self.safe_line, io.n_records), io.n_lines)
                _type_id, _type_val, _type_size = self._encode_row(key, val)
                # (Exist + Header)
                if row_size == 0:
                    if not checked and _type_id == file_id and _type_val == offset and _type_size == val_size:
                        # (Exist + Header == CHG + Header)
                        if cache_limit != 0:
                            self._update_cache(key, val, copy=True, key_flags=new_kflags)

                        return self.f_write_key(fp_dict, key, new_kflags, ttl=new_ttl, mdays=new_mdays) \
                            if new_kflags != old_kflags or new_ttl != old_ttl or (new_ttl and new_mdays != old_mdays) else False

                    # (Exist + Header != CHG + Header/Value)
                    io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
                    if sync_chg: # pragma: no cover
                        row = key_table.get(key, -1, fp=key_fp)
                        if not io.n_records > row >= 0:
                            continue

                        _row_info = io.read_key(key_fp, row)
                        if _row_info != row_info:
                            continue

                    if _type_id >= 0:
                        # (Exist + Header != CHG + Header) -> use dead/new row
                        if not row_revert or key in self.chg_keys:
                            # use same row
                            n_lines = io.n_lines
                            io.write_key(key_fp, row, key, _type_id, _type_val, 0, _type_size, cdays=new_cdays, mdays=new_mdays, ttl=new_ttl, flags=new_kflags)

                        else:
                            safe_line, dead_row, dead_file_id, dead_offset, dead_row_size = self._get_dead_row(key_fp, key, 0, flags=flags, max_wsize=max_wsize)
                            n_lines = io.n_lines
                            if dead_row < 0: # use new row
                                dead_row = n_lines
                                io.n_lines = n_lines = n_lines + 1 # MUST call write_key first

                            dead_h = safe_line
                            if dead_row > dead_h:
                                # DEAD[h] -> DEAD[t+1] or DEAD[m]
                                _dead_bytes = io.copy_key(key_fp, dead_h, dead_row)

                            # old value -> DEAD[h] (=SAFE[t+1])
                            # new value -> REC[n]
                            io.write_key(key_fp, dead_h, key, file_id, offset, row_size, val_size, cdays=old_cdays, mdays=old_mdays, ttl=old_ttl, flags=old_kflags&USER_FLAG_MASK)
                            io.write_key(key_fp, row, key, _type_id, _type_val, 0, _type_size, cdays=new_cdays, mdays=new_mdays, ttl=new_ttl, flags=new_kflags)

                        # without change key table and file table
                        io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                        if cache_limit != 0:
                            self._update_cache(key, val, copy=True, key_flags=new_kflags)
                        return True

                    # (Exist + Header != CHG + Value) -> use dead/new row
                    data = _type_val
                    new_val_size = len(data)
                    safe_line, dead_row, dead_file_id, dead_offset, dead_row_size = self._get_dead_row(key_fp, key, new_val_size, flags=flags, max_wsize=max_wsize)
                    n_lines = io.n_lines
                    safe_h = io.n_records # = n_records
                    if dead_row < 0: # use new_row
                        dead_row = n_lines
                        io.n_lines = n_lines = n_lines + 1 # MUST call write_key first
                        data = io.pad(data, max_size=0)
                        new_row_size = len(data)
                        val_fp, new_file_id, new_offset = self.f_get_val_fp(fp_dict, req_size=new_row_size, vfile_args=vfile_args) # create new space

                    else: # use dead row
                        new_file_id = dead_file_id
                        new_offset = dead_offset
                        new_row_size = dead_row_size
                        val_fp, __i, __o = self.f_get_val_fp(fp_dict, new_file_id)

                    if val_fp.tell() != new_offset:
                        val_fp.seek(new_offset)

                    _write_size = val_fp.write(data)
                    dead_h = safe_line
                    if dead_row > dead_h:
                        # DEAD[h] -> DEAD[t+1] or DEAD[m]
                        _dead_bytes = io.copy_key(key_fp, dead_h, dead_row)

                    # old value -> DEAD[h]
                    # new value -> REC[n]
                    io.write_key(key_fp, dead_h, key, file_id, offset, row_size, val_size, cdays=old_cdays, mdays=old_mdays, ttl=old_ttl, flags=old_kflags&USER_FLAG_MASK)
                    io.write_key(key_fp, row, key, new_file_id, new_offset, new_row_size, new_val_size, cdays=new_cdays, mdays=new_mdays, ttl=new_ttl, flags=new_kflags)
                    io.file_table[new_file_id] = max(io.file_table[new_file_id], new_offset + new_row_size)
                    io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                    if cache_limit != 0:
                        self._update_cache(key, val, copy=True, key_flags=new_kflags)
                    return True

                new_row_size = row_size
                # (Exist + Value)
                if _type_id >= 0:
                    # (Exist + Value != CHG + Header) -> use dead/new row
                    io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
                    if sync_chg: # pragma: no cover
                        row = key_table.get(key, -1, fp=key_fp)
                        if not io.n_records > row >= 0:
                            continue

                        _row_info = io.read_key(key_fp, row)
                        if _row_info != row_info:
                            continue

                    safe_line, dead_row, dead_file_id, dead_offset, dead_row_size = self._get_dead_row(key_fp, key, 0, flags=flags, max_wsize=max_wsize)
                    n_lines = io.n_lines
                    if dead_row < 0: # use new row
                        dead_row = n_lines
                        io.n_lines = n_lines = n_lines + 1 # MUST call write_key first

                    dead_h = safe_line
                    if dead_row > dead_h:
                        # DEAD[h] -> DEAD[t+1] or DEAD[m]
                        _dead_bytes = io.copy_key(key_fp, dead_h, dead_row)

                    # old value -> DEAD[h]
                    # new value -> REC[n]
                    io.write_key(key_fp, dead_h, key, file_id, offset, row_size, val_size, cdays=old_cdays, mdays=old_mdays, ttl=old_ttl, flags=old_kflags&USER_FLAG_MASK)
                    io.write_key(key_fp, row, key, _type_id, _type_val, 0, _type_size, cdays=new_cdays, mdays=new_mdays, ttl=new_ttl, flags=new_kflags)

                    # without change key table and file table
                    io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                    if cache_limit != 0:
                        self._update_cache(key, val, copy=True, key_flags=new_kflags)
                    return True

                # (Exist + Value vs CHG + Value)
                data = _type_val
                new_val_size = len(data)
                if new_row_size >= new_val_size and val_size == new_val_size:
                    # (Exist + Value vs CHG + Value)
                    if not checked:
                        is_same = True
                        rd_size = min(MAX_BLOCK_SIZE, new_val_size)
                        buf = bytearray(rd_size)
                        try:
                            val_fp, __i, __o = self.f_get_val_fp(fp_dict, file_id)
                            val_fp.seek(offset)
                            if new_val_size > 0:
                                _ix = 0
                                n_block = new_val_size // rd_size
                                for ii in range(n_block):
                                    val_fp.readinto(buf)
                                    _next_ix = _ix + rd_size
                                    if buf != data[_ix:_next_ix]:
                                        if ii == 0 and new_val_size >= 16 and io.zip_type_str == 'gz':
                                            # [FIX] gzip random at 5th+4 bytes
                                            # len(gzip.compress(b'')) == 20 bytes
                                            buf[4:8] = data[4:8]
                                            if buf != data[_ix:_next_ix]:
                                                is_same = False
                                                break
                                        else:
                                            is_same = False
                                            break

                                    _ix = _next_ix

                        except KeyError: # pragma: no cover
                            pass

                        if is_same:
                            rd_size = new_val_size - _ix
                            is_same = (val_fp.read(rd_size) == data[_ix:_ix+rd_size]) if rd_size > 0 else (rd_size == 0)
                            # (Exist + Value == CHG + Value)
                            if is_same:
                                if cache_limit != 0:
                                    self._update_cache(key, val, copy=True, key_flags=new_kflags)

                                # the value is unchanged, but an explicit key_flags still must land
                                return self.f_write_key(fp_dict, key, new_kflags, ttl=new_ttl, mdays=new_mdays) \
                                    if new_kflags != old_kflags or new_ttl != old_ttl or (new_ttl and new_mdays != old_mdays) else False

                # (Exist + Value != CHG + Value) use dead/new row
                io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
                if sync_chg: # pragma: no cover
                    row = key_table.get(key, -1, fp=key_fp)
                    if not io.n_records > row >= 0:
                        continue

                    _row_info = io.read_key(key_fp, row)
                    if _row_info != row_info:
                        continue

                if row_size >= new_val_size and io._undo is None and (not row_revert or key in self.chg_keys):
                    # use same row
                    n_lines = io.n_lines
                    val_fp, __i, __o = self.f_get_val_fp(fp_dict, file_id)
                    if val_fp.tell() != offset:
                        val_fp.seek(offset)

                    _write_size = val_fp.write(data)
                    io.write_key(key_fp, row, key, file_id, offset, row_size, new_val_size, cdays=new_cdays, mdays=new_mdays, ttl=new_ttl, flags=new_kflags)
                    io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                    if cache_limit != 0:
                        self._update_cache(key, val, copy=True, key_flags=new_kflags)
                    return True

                safe_line, dead_row, dead_file_id, dead_offset, dead_row_size = self._get_dead_row(key_fp, key, new_val_size, flags=flags, max_wsize=max_wsize)
                n_lines = io.n_lines
                if dead_row < 0: # use new row
                    dead_row = n_lines
                    io.n_lines = n_lines = n_lines + 1  # MUST before call write_key
                    data = io.pad(data, max_size=0)
                    new_row_size = len(data)
                    val_fp, new_file_id, new_offset = self.f_get_val_fp(fp_dict, req_size=new_row_size, vfile_args=vfile_args)

                else: # use dead row
                    new_file_id = dead_file_id
                    new_offset = dead_offset
                    new_row_size = dead_row_size
                    val_fp, __i, __o = self.f_get_val_fp(fp_dict, new_file_id)

                if val_fp.tell() != new_offset:
                    val_fp.seek(new_offset)

                _write_size = val_fp.write(data)
                dead_h = safe_line
                if dead_row > dead_h:
                    # DEAD[h] -> DEAD[t+1] or DEAD[m]
                    _dead_bytes = io.copy_key(key_fp, dead_h, dead_row)

                # old value -> DEAD[h]
                # new value -> REC[n]
                io.write_key(key_fp, dead_h, key, file_id, offset, row_size, val_size, cdays=old_cdays, mdays=old_mdays, ttl=old_ttl, flags=old_kflags&USER_FLAG_MASK)
                io.write_key(key_fp, row, key, new_file_id, new_offset, new_row_size, new_val_size, cdays=new_cdays, mdays=new_mdays, ttl=new_ttl, flags=new_kflags)
                io.file_table[new_file_id] = max(io.file_table[new_file_id], new_offset + new_row_size)
                io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
                if cache_limit != 0:
                    self._update_cache(key, val, copy=True, key_flags=new_kflags)
                return True

            # (Not Exist)
            io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
            if sync_chg: # pragma: no cover
                row = key_table.get(key, -1, fp=key_fp)
                if row >= 0:
                    continue

            break

        # (Not Exist)
        if transient & KF_MUST_EXIST:
            return False

        new_ttl = (0 if ttl < 0 else min(ttl, MAX_TTL_DAYS)) if ttl.__class__ is int else max(0, conv_ttl(ttl))
        if isinstance(key_flags, str):
            set_mask, clr_mask = conv_to_key_flags(key_flags)
            new_kflags = set_mask & ~clr_mask
        else:
            new_kflags = int(key_flags) if key_flags else 0

        new_kflags = (new_kflags & WRITABLE_FLAG_MASK) | (KF_EXPIRE if new_ttl > 0 else 0)
        if isinstance(val, JDbReader):
            new_kflags |= KF_GROUP
            val = self._set_group(key, val)

        _type_id, _type_val, _type_size = self._encode_row(key, val)
        if _type_id >= 0:
            # [Not Exist, ADD + Header] -> use dead/new row
            safe_line, dead_row, dead_file_id, dead_offset, dead_row_size = self._get_dead_row(key_fp, key, 0, flags=flags, max_wsize=max_wsize)
            safe_h = io.n_records
            n_lines = io.n_lines
            if dead_row < 0: # use new row
                dead_row = n_lines
                io.n_lines = n_lines = n_lines + 1  # MUST call write_key first

            dead_h = safe_line
            if dead_row > dead_h:
                # DEAD[h] -> DEAD[t+1] or DEAD[m]
                _dead_bytes = io.copy_key(key_fp, dead_h, dead_row)

            if dead_h > safe_h:
                # SAFE[h] -> DEAD[h]
                _safe_bytes = io.copy_key(key_fp, safe_h, dead_h)

            # new key -> SAFE[h] (=REC[t+1]) | may trigger io.resize_keys() -> io.load_keys()
            io.write_key(key_fp, safe_h, key, _type_id, _type_val, 0, _type_size, cdays=cdays, mdays=mdays, ttl=new_ttl, flags=new_kflags)

        else:
            # (Not Exist, ADD + Value) -> use dead/new row
            data = _type_val
            new_val_size = len(data)
            safe_line, dead_row, new_file_id, new_offset, new_row_size = self._get_dead_row(key_fp, key, new_val_size, flags=flags, max_wsize=max_wsize)
            safe_h = io.n_records
            n_lines = io.n_lines
            if dead_row < 0: # use new row
                dead_row = n_lines
                io.n_lines = n_lines = n_lines + 1  # MUST call write_key first
                data = io.pad(data, max_size=0)
                new_row_size = len(data)
                val_fp, new_file_id, new_offset = self.f_get_val_fp(fp_dict, req_size=new_row_size, vfile_args=vfile_args)

            else: # use dead row
                val_fp, __i, __o = self.f_get_val_fp(fp_dict, new_file_id)

            if val_fp.tell() != new_offset:
                val_fp.seek(new_offset)

            _write_size = val_fp.write(data)

            dead_h = safe_line
            if dead_row > dead_h:
                # DEAD[h] -> DEAD[t+1] or DEAD[m]
                _dead_bytes = io.copy_key(key_fp, dead_h, dead_row)

            if dead_h > safe_h:
                # SAFE[h] -> DEAD[h]
                _safe_bytes = io.copy_key(key_fp, safe_h, dead_h)

            # new key -> SAFE[h] (= REC[t+1]) | may trigger io.resize_keys() -> io.load_keys()
            io.write_key(key_fp, safe_h, key, new_file_id, new_offset, new_row_size, new_val_size, cdays=cdays, mdays=mdays, ttl=new_ttl, flags=new_kflags)
            io.file_table[new_file_id] = max(io.file_table[new_file_id], new_offset + new_row_size)

        if cache_limit != 0:
            self._update_cache(key, val, copy=True, key_flags=new_kflags)

        self.safe_line += (1 if not F_REVERT & flags else 0)
        io.n_records += 1
        io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
        io.key_table.set(key, safe_h, new_kflags|KF_EXCL)
        return True

    def f_extend(self, fp_dict:Dict[int,IO], records:Dict[str,Any], \
            ttl:Union[int,float,timedelta]=-1, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            flags:Optional[int]=None, \
            max_wsize:Optional[int]=None, \
            replace:bool=False) -> bool:
        """Internal: append many brand-new records to the index in a single pass.

        This is the batch counterpart of :meth:`f_write`. A key that is not in the
        index yet is *appended*: unlike :meth:`f_write` the append never takes a row
        back from the DEAD area, so a record's previous versions and the free VAL
        blocks left by :meth:`f_delete` stay untouched, and :attr:`n_lines` grows by
        exactly one row per appended record. A key that is already there is skipped,
        or handed to :meth:`f_write` when ``replace`` says so -- that rewrite is an
        ordinary one and may reclaim a DEAD row.

        Four things make the append faster than the same records written one at a
        time: values are serialized and padded ahead of the writes, the padded bytes
        are flushed to each VAL file in one write instead of one write per record,
        the KEY rows are encoded into one block and written with a single ``write()``
        instead of a :meth:`JIo.write_key` call each, and the DEAD rows the
        batch displaces are rotated as raw bytes by :meth:`JIo.rotate_keys` rather
        than decoded and re-encoded row by row. The work is done in passes of at most
        ``MAX_BATCH_ROWS`` rows / ``MAX_BATCH_SIZE`` padded bytes, so memory stays
        bounded however long ``records`` is.

        Nothing in a pass touches the KEY file until the whole pass is serialized, so
        a deferred ``SIGINT`` simply ends the pass early and the records that were
        already encoded are still written -- there is no half-written row to undo.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table. The
                write-mode lock is acquired here, so the caller does not need it.
            records (Dict[str, Any]): Mapping of key to value to write.
                **On return this mapping holds exactly the records that were
                written**, so a caller can report them without a second pass. Records
                rewritten by ``replace`` are moved to the end of it.
            ttl (Union[int, float, timedelta], optional): Lifetime shared by every
                record, as :func:`conv_ttl` reads it. ``-1`` means no TTL, and leaves
                a record rewritten by ``replace`` with the ttl it already had.
                Defaults to -1.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Flags shared by
                every record. A ``chmod``-style string is relative, an
                ``int``/:class:`JKeyFlag` is absolute. Defaults to None.
            flags (Optional[int], optional): :class:`JFlag` modifiers. Only
                :attr:`JFlag.REVERT` reaches the append, which reclaims nothing;
                a ``replace`` rewrite honours them all. ``None`` uses :attr:`flags`.
                Defaults to None.
            max_wsize (Optional[int], optional): Dead-row search window for the
                ``replace`` rewrites and for a group value, which :meth:`f_write`
                handles. The append never searches. ``None`` uses :attr:`max_wsize`.
                Defaults to None.
            replace (bool, optional): Overwrite a key that is already in the index,
                instead of leaving it alone -- which turns the call into a bulk
                upsert. Defaults to False.

        Returns:
            bool: True if at least one record was written.

        Example:
            >>> with jdb.open(read_only=False) as fp:
            ...     new = {'a': 1, 'b': [2, 3]}
            ...     jdb.f_extend(fp, new, ttl=7)
            True
        """
        if not records:
            return False

        io, fp_dict, key_fp, _sync_chg = self.f_get_write_fp(fp_dict)
        flags = int(self.flags) if flags is None else int(flags)
        if io._undo is not None:
            flags |= F_REVERT
        new_ttl = (0 if ttl < 0 else min(ttl, MAX_TTL_DAYS)) if ttl.__class__ is int else max(0, conv_ttl(ttl))
        if isinstance(key_flags, str):
            set_mask, clr_mask = conv_to_key_flags(key_flags)
            new_kflags = set_mask & ~clr_mask
        else:
            new_kflags = int(key_flags) if key_flags else 0

        new_kflags = (new_kflags & WRITABLE_FLAG_MASK) | (KF_EXPIRE if new_ttl > 0 else 0)
        encode_row = self._encode_row
        key_table = io.key_table
        io_pad = io.pad
        drop = []   # already in the index: `replace` decides whether they are rewritten
        fail = []   # never written, and retrying them would not help
        items = []
        write_hook = self.write_hook
        for key, val in records.items():
            if key_table.get(key, -1, fp=key_fp) >= 0:
                drop.append(key)
                continue

            if isinstance(val, JDbReader):
                # a group value cannot be pre-encoded: _set_group() must run first
                if not self.f_write(fp_dict, key, val, ttl=ttl, flags=flags, max_wsize=max_wsize, key_flags=key_flags):
                    fail.append(key)

                key_fp = fp_dict[-1]
                continue

            if write_hook and not self.write_hook(key, val):
                raise JTypeError(f'invalid format: key="{key}" val_type={type(val)})')

            items.append((key, val))

        n_done = 0
        has_SIGINT = self.file_lock.has_SIGINT
        if items:
            is_revert = bool(F_REVERT & flags)
            min_safe = self.min_safe
            chg_keys = self.chg_keys
            cache_on = self._cache_limit != 0
            max_file_size = io.max_file_size
            file_table = io.file_table
            update_cache = self._update_cache
            get_val_fp = self.f_get_val_fp
            rotate_keys = io.rotate_keys
            copy_key = io.copy_key
            KEY_dumps = io.KEY_dumps
            n_records = io.n_records
            n_lines = io.n_lines
            n_dead = n_lines - n_records
            bulk = not is_revert or min(max(self.safe_line, n_records + min_safe), n_lines) == n_records
            total = len(items)
            gap_open = val_fp = buf = None
            buf_pos = file_id = offset = free = start = 0
            try:
                while start < total:
                    index_size = io.index_size
                    today = io.days
                    ver = io.sync_id
                    kbuf = bytearray()
                    rows = []
                    stop = start
                    n_chunk = n_size = wide_row = sigint = 0
                    while stop < total and n_chunk < MAX_BATCH_ROWS and n_size < MAX_BATCH_SIZE:
                        if has_SIGINT():
                            sigint = True
                            break

                        key, val = items[stop]
                        type_id, payload, n_bytes = encode_row(key, val)
                        if type_id < 0:
                            val_size = len(payload)     # encoded size, n_bytes is the raw one
                            payload = io_pad(payload, max_size=0)
                            row_size = len(payload)
                            if row_size > free:
                                if buf:
                                    if val_fp.tell() != buf_pos:
                                        val_fp.seek(buf_pos)

                                    val_fp.write(buf)

                                val_fp, file_id, offset = get_val_fp(fp_dict, req_size=row_size)
                                buf_pos = offset
                                buf = bytearray()
                                free = max_file_size - offset

                            data = KEY_dumps(key, file_id, offset, row_size, val_size, ver, today, today, new_ttl, new_kflags)
                        else:
                            data = KEY_dumps(key, type_id, payload, 0, n_bytes, ver, today, today, new_ttl, new_kflags)

                        pad_size = index_size - len(data) - 1
                        if pad_size < 0:
                            # this key needs a wider index, and io.resize_keys() rewrites every row
                            wide_row = len(data) + 1
                            break

                        if type_id < 0:                 # the VAL space is claimed only now
                            buf += payload
                            offset += row_size
                            free -= row_size
                            file_table[file_id] = max(file_table.get(file_id, 0), offset)
                            if len(buf) >= MAX_BLOCK_SIZE:
                                val_fp.seek(buf_pos)
                                val_fp.write(buf)
                                buf_pos = offset
                                buf = bytearray()

                        kbuf += data + b' ' * pad_size + b'\n'
                        rows.append((key, val))
                        ver = (ver + 1) & 0X_7FF_FFFF_FFFF  # f_write bumps sync_id per record
                        n_chunk += 1
                        stop += 1

                    if not n_chunk:
                        if not wide_row:
                            break                       # SIGINT arrived before the first record

                        io.resize_keys(key_fp, wide_row)
                        key_fp = fp_dict[-1]
                        continue

                    last_new = -1
                    if bulk:
                        # free n_chunk rows at n_records
                        if n_dead > 0 and n_chunk > 0:
                            gap_open = True
                            rotate_keys(key_fp, n_records, n_dead, n_chunk)

                        if is_revert:
                            for jj, (key, _val) in enumerate(rows):
                                if key not in chg_keys:
                                    last_new = jj
                        else:
                            self.safe_line += n_chunk
                    else:
                        # A history row is parked between SAFE and DEAD
                        gap_open = True
                        for jj, (key, _val) in enumerate(rows):
                            safe_h = n_records + jj
                            dead_row = n_lines + jj
                            dead_h = min(max(self.safe_line, safe_h + min_safe), dead_row)
                            if key not in chg_keys:
                                self.safe_line = dead_h + 1

                            if dead_row > dead_h:
                                # DEAD[h] -> DEAD[t+1]
                                copy_key(key_fp, dead_h, dead_row)

                            if dead_h > safe_h:
                                # SAFE[h] -> DEAD[h]
                                copy_key(key_fp, safe_h, dead_h)

                    _offset = HEADER_SIZE + n_records * index_size
                    if io._undo is not None:
                        # kbuf goes straight to the file, past write_key()'s hook
                        io.undo_rows(key_fp, n_records, n_chunk)

                    if key_fp.tell() != _offset:
                        key_fp.seek(_offset)
                    key_fp.write(kbuf)
                    gap_open = False
                    io._KEY_rows.clear()
                    io._DEAD_rows.clear()
                    if bulk and is_revert and last_new >= 0:
                        self.safe_line = n_records + last_new + 1

                    for jj, (key, val) in enumerate(rows):
                        if is_revert:
                            chg_keys.add(key)

                        if cache_on:
                            update_cache(key, val, copy=True, key_flags=new_kflags)

                        key_table.set(key, n_records + jj, new_kflags|KF_EXCL)

                    sink = io.notify_sink   # kbuf went straight to the file, past write_key()
                    if sink is not None:
                        ver0 = (ver - n_chunk) & 0X_7FF_FFFF_FFFF
                        want = io.notify_want
                        for jj, (key, _val) in enumerate(rows):
                            if want is None or want(key):
                                sink[key] = ('C', ver0 + jj, new_kflags, '')

                        if len(sink) > NOTIFY_SINK_LIMIT: # pragma: no cover
                            sink.clear()    # a bulk load wants one re-read, not 10M events
                            sink[''] = ('Z', ver, 0, '')

                    io.n_records = n_records = n_records + n_chunk
                    io.n_lines = n_lines = n_lines + n_chunk
                    io.sync_id = ver
                    n_done = start + n_chunk
                    start = stop
                    if wide_row:
                        io.resize_keys(key_fp, wide_row)
                        key_fp = fp_dict[-1]
                    elif sigint:
                        break

            finally:
                if buf:
                    if val_fp.tell() != buf_pos:
                        val_fp.seek(buf_pos)

                    val_fp.write(buf)

                if gap_open: # pragma: no cover
                    # a gap that never got its rows
                    key_fp.truncate(HEADER_SIZE + io.n_lines * io.index_size)
                    io._KEY_rows.clear()
                    io._DEAD_rows.clear()

            fail.extend(key for key, _val in items[n_done:]) # SIGINT stopped the pass

        for key in fail:
            records.pop(key, None)

        f_write = self.f_write
        vfile_args = [None, -1, 0]
        for key in drop:
            val = records.pop(key, MISSING)
            if val is not MISSING and replace and not has_SIGINT():
                if f_write(fp_dict, key, val, ttl=ttl, flags=flags, max_wsize=max_wsize, overwrite=True, key_flags=key_flags, vfile_args=vfile_args):
                    records[key] = val

        return bool(records)

    def f_append(self, fp_dict:Dict[int,IO], key:str, val:Any, \
            ttl:Union[int,float,timedelta]=-1, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            vfile_args:Optional[list]=None) -> bool:
        """Internal: append ``val`` to a record, adding a new row at the tail if needed.

        An existing key is forwarded to :meth:`f_write` with ``overwrite=True``;
        a missing one is written as a brand-new row without going through the
        dead-row search, which is what makes this the cheap path for bulk loads.

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The record key.
            val (Any): The value to serialize and write.
            ttl (int|float|timedelta, optional): Lifetime counted from ``mdays`` -- days as an
                int, days as a float, or a ``timedelta``; see :func:`conv_ttl`. Clamped
                to :data:`MAX_TTL_DAYS`. ``-1`` (the default) keeps whatever the
                record already has and starts a new record without a TTL; ``0``
                explicitly clears an existing TTL. Defaults to -1.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional):
                :class:`JKeyFlag` bits to store on the new record's KEY row.
                ``None`` (the default) means no flags. Accepts a ``chmod``-style
                string (``'ra'``, ``'+h'``) as well as an ``int``/:class:`JKeyFlag`;
                the record is new, so both forms simply set the named bits.
                :attr:`JKeyFlag.GROUP` and :attr:`JKeyFlag.LINK` are never taken from
                here -- they describe what the value is, so they are re-derived and
                any such bit passed in is ignored.
            vfile_args (Optional[list], optional): A shared VAL allocation cursor,
                ``[val_fp, file_id, offset]``; see :meth:`f_write`. Hand the same
                list to a whole run of appends and they bump-allocate one
                contiguous span instead of re-picking a VAL file per record.
                Start one with ``[None, -1, 0]``. Defaults to None.

        Returns:
            bool: True if the write succeeded, False otherwise.

        Raises:
            JTypeError: If ``write_hook`` rejects the key/value.
            JKeyError: If key length too long
        """
        io = self.io
        if self.write_hook and not isinstance(val, JDbReader) and not self.write_hook(key, val):
            raise JTypeError(f'invalid format: key="{key}" val_type={type(val)})')

        if len(key) > MAX_KEY_SIZE:
            raise JKeyError(f'key[{key}] too long (max={MAX_KEY_SIZE})')

        key_table = io.key_table
        key_fp = fp_dict[-1] if fp_dict else None
        row, old_kflags = key_table.get_both(key, fp=key_fp)
        if row >= 0:
            transient, _key_flags = pop_transient_flags(key_flags)
            if transient & KF_EXCL:
                return False

            if old_kflags & KF_READ_ONLY and not transient & KF_UNLOCK:
                if not transient & KF_QUIET:
                    raise locked_error(key, old_kflags, WRITE_LOCK_MASK, 'append')

                return False

            return self.f_write(fp_dict, key, val, flags=0, max_wsize=0, overwrite=True, key_flags=key_flags, ttl=ttl, vfile_args=vfile_args)

        key_fp = fp_dict[-1] if fp_dict else None
        n_lines = io.n_lines
        n_records = io.n_records
        safe_row = min(max(self.safe_line, n_records), n_lines)
        dead_row = n_lines
        io.n_lines = n_lines + 1
        if dead_row > safe_row:
            # DEAD[h] -> DEAD[t+1]
            _dead_bytes = io.copy_key(key_fp, safe_row, dead_row)

        if safe_row > n_records: # pragma: no cover
            # SAFE[h] -> DEAD[h]
            _safe_bytes = io.copy_key(key_fp, n_records, safe_row)

        _type_id, data, _type_size = self._encode_row(key, val)
        if isinstance(key_flags, str):
            set_mask, clr_mask = conv_to_key_flags(key_flags)
            new_kflags = set_mask & ~clr_mask
        else:
            new_kflags = int(key_flags) if key_flags else 0

        new_ttl = (0 if ttl < 0 else min(ttl, MAX_TTL_DAYS)) if ttl.__class__ is int else max(0, conv_ttl(ttl))
        new_kflags = new_kflags & WRITABLE_FLAG_MASK | (KF_EXPIRE if new_ttl > 0 else 0)
        if isinstance(val, JDbReader):
            new_kflags |= KF_GROUP
            val = self._set_group(key, val)

        if _type_id >= 0:
            # [Not Exist, ADD + Header] -> new row
            # new key -> DEAD[h] (=REC[t+1])
            io.write_key(key_fp, n_records, key, _type_id, data, 0, _type_size, flags=new_kflags, ttl=new_ttl)
        else:
            # [Not Exist, ADD + Value] -> new row
            new_val_size = len(data)
            data = io.pad(data, max_size=0)
            new_row_size = len(data)
            val_fp, new_file_id, new_offset = self.f_get_val_fp(fp_dict, req_size=new_row_size, vfile_args=vfile_args)
            if val_fp.tell() != new_offset:
                val_fp.seek(new_offset)

            _write_size = val_fp.write(data)

            # new_key -> DEAD[h] (=REC[t+1]) | may trigger io.resize_keys() -> io.load_keys()
            io.write_key(key_fp, n_records, key, new_file_id, new_offset, new_row_size, new_val_size, flags=new_kflags, ttl=new_ttl)
            io.file_table[new_file_id] = max(io.file_table[new_file_id], new_offset + new_row_size)

        self.safe_line += 1
        io.n_records += 1
        io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
        io.key_table.set(key, n_records, new_kflags|KF_EXCL)
        return True

    def f_delete(self, fp_dict:Dict[int,IO], key:str, \
            read_value:bool=True, \
            row:Optional[int]=None, \
            flags:Optional[JFlag]=None, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None):
        """ Internal write-level deletion: mark a record as deleted and optionally compact the index.

        When ``read_value=True``, the deleted value is read and returned; ``row`` can specify the row id to skip lookup.

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The record key.
            read_value (bool, optional): If True, read and return the value before deleting it. Defaults to True.
            row (Optional[int], optional): Row id, if already known (skips lookup). Defaults to None.
            flags (Optional[JFlag], optional): strategic behavioral modifiers flags. Defaults to None.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Two flags
                are meaningful here. :attr:`JKeyFlag.UNLOCK` (``'u'``) waives the
                :data:`DELETE_LOCK_MASK` check for this one call, like ``sudo``;
                :attr:`JKeyFlag.QUIET` (``'q'``) keeps the lock but asks for the
                pre-3.1 ``LOCKED`` sentinel instead of :class:`JLockError`. The
                record's stored flags are not changed. Defaults to None.

        Returns:
            Any: The deleted value, or the group :class:`JDb` if the key was a
            group. With ``'q'`` a locked record returns the ``LOCKED`` sentinel
            and deletes nothing; callers that report what was removed must then
            test ``val is not LOCKED`` rather than ``val is not None``, because
            ``None`` is a legal stored value.

        Raises:
            JLockError: If the record carries a :data:`DELETE_LOCK_MASK` bit and
                ``key_flags`` carries neither :attr:`JKeyFlag.UNLOCK` nor
                :attr:`JKeyFlag.QUIET`.
        """
        key = str(key) if not isinstance(key, str) else key
        self._cache.pop(key, None)
        io = self.io
        key_fp = fp_dict[-1] if fp_dict else None
        key_table = io.key_table
        if row is None or key:
            row = key_table.get(key, -1, fp=key_fp)
            if row < 0:
                raise JKeyError(key)

        io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
        if sync_chg and key: # pragma: no cover
            row = key_table.get(key, -1, fp=key_fp)
            if row < 0:
                # already deleted
                return None

        transient, key_flags = pop_transient_flags(key_flags)
        _key, file_id, offset, row_size, val_size, _ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row)
        if kflags & DELETE_LOCK_MASK and not transient & KF_UNLOCK:
            if not transient & KF_QUIET:
                raise locked_error(key, kflags, DELETE_LOCK_MASK, 'delete')

            return LOCKED

        if not key:
            key = _key

        elif _key != key: # pragma: no cover
            raise JKeyError(key)

        set_key_table = []
        is_group_key = key in io.groups or bool(kflags & KF_GROUP)
        val = self.f_decode_value(fp_dict, key, file_id, offset, row_size, val_size, kflags, update_cache=False, copy=False, follow_link=False) \
                            if read_value or is_group_key else None
        if is_group_key:
            try:
                self.files_obj.unlink_group(key)
            except (NotImplementedError, TypeError, KeyError, ValueError, IOError): # pragma: no cover
                pass

        flags = self.flags if flags is None else JFlag(flags)
        if io._undo is not None: # pragma: no cover
            flags = JFlag(int(flags) | F_REVERT)
        io.groups.pop(key, None)
        swap_id = io.swap_id
        n_lines = io.n_lines
        _safe_h = n_records = io.n_records
        dead_h = min(max(self.safe_line, n_records), n_lines)
        safe_t = dead_h - 1
        record_t = io.n_records = max(io.n_records - 1, 0) # must before write_key
        if row  < record_t:
            # it is not last record, swap it
            # REC[t] -> REC[r]
            key_table.pop(key, fp=key_fp)
            rec_args = io.copy_key(key_fp, record_t, row, decode=True)
            set_key_table.append((rec_args[0], row, rec_args[-1]))
            swap_id = (swap_id + 1) & 0X_7FF_FFFF_FFFF

        if safe_t != record_t:
            # safe_t > record_t
            if not F_REVERT & flags:
                safe_t = record_t

            elif key not in self.chg_keys:
                # del key -> REC[t] (=SAFE[h])
                safe_t = record_t

            else:
                # SAFE[t] -> REC[t]
                # del key -> SAFE[t]
                _safe_bytes = io.copy_key(key_fp, safe_t, record_t)

        # del key -> SAFE[t]
        io.write_key(key_fp, safe_t, key, file_id, offset, row_size, val_size, cdays=cdays, mdays=mdays, ttl=ttl, flags=kflags&USER_FLAG_MASK)
        io.swap_id = swap_id
        io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
        io.remv_id = (io.remv_id + 1) & 0X_7FF_FFFF_FFFF
        for _key, _row_id, _kflags in set_key_table:
            key_table.set(_key, _row_id, _kflags)
        key_table.pop(key, fp=key_fp)
        return val

    def f_undelete(self, fp_dict:Dict[int,IO], key:str, \
            row:Optional[int]=None, \
            flags:Optional[JFlag]=None) -> Optional[Tuple[int,int,int,int,int]]:
        """ Internal :meth:`unremove` — restore a deleted record by marking it active again.

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The record key to restore.
            row (Optional[int], optional): Row id, if already known (skips lookup). Defaults to None.
            flags (Optional[JFlag], optional): strategic modifiers flags. Defaults to None.

        Returns:
            Optional[Tuple[int,int,int,int,int]]: ``(row, file_id, offset, row_size, val_size)`` of the restored record, or None if nothing was restored.
        """
        key = str(key) if not isinstance(key, str) else key
        if key == '':
            return None

        self._cache.pop(key, None)
        tmp_row = row
        io = self.io
        file_id = offset = row_size = val_size = cdays = mdays = ttl = 0
        while True:
            if key in io.key_table:
                return None

            io, fp_dict, key_fp = self.f_get_fp(fp_dict)
            io_read_key = io.read_key
            if row is None:
                _row = io.n_records
                for (_key, file_id, offset, row_size, val_size, _ver, cdays, mdays, ttl, kflags) in io.KEY_iter(key_fp, _row, io._n_lines):
                    if _key == key:
                        row = _row
                        break
                    _row += 1

                if row is None:
                    return None
            else:
                _key, file_id, offset, row_size, val_size, _ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row)
                if _key != key:
                    return None

            io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
            if sync_chg: # pragma: no cover
                row = tmp_row
                continue

            break

        flags = self.flags if flags is None else flags
        if io._undo is not None: # pragma: no cover
            flags = JFlag(int(flags) | F_REVERT)
        dead_row = row
        n_lines = io.n_lines
        safe_h = n_records = io.n_records
        dead_h = safe_line = min(max(self.safe_line, n_records), n_lines) if F_REVERT & flags else n_records
        if dead_row >= dead_h:
            if F_REVERT & flags:
                self.chg_keys.add(key)
                self.safe_line = safe_line = safe_line + 1
            else:
                self.safe_line = safe_line = n_records

            if dead_row > dead_h:
                # DEAD[h] -> DEAD[m]
                _dead_bytes = io.copy_key(key_fp, dead_h, dead_row)

            if dead_h > safe_h:
                # SAFE[h] -> DEAD[h]
                _safe_bytes = io.copy_key(key_fp, safe_h, dead_h)

        # dead_row < dead_h
        else:
            if key in self.chg_keys:
                self.chg_keys.remove(key)

            if dead_row > safe_h: # pragma: no cover
                # SAFE[h] -> DEAD[m]
                _safe_bytes = io.copy_key(key_fp, safe_h, dead_row)

        self._cache.pop(key, None)

        if file_id == 0x10 and row_size == 0: # pragma: no cover
            io.groups[key] = self.create_jdb(KEY_file=self.files_obj.add_group(key))
            kflags = (kflags & USER_FLAG_MASK) | KF_GROUP
        else:
            io.groups.pop(key, None)
            kflags &= USER_FLAG_MASK

        # undelete key -> SAFE[h] (=REC[t+1]) | may trigger io.resize_keys() -> io.load_keys()
        io.write_key(key_fp, safe_h, key, file_id, offset, row_size, val_size, cdays=cdays, mdays=mdays, ttl=ttl, flags=kflags)

        io.n_records += 1
        io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
        io.key_table.set(key, safe_h, kflags|KF_EXCL)
        return safe_h, file_id, offset, row_size, val_size

    def f_unwrite(self, fp_dict:Dict[int,IO], key:str, \
            row:Optional[int]=None, \
            flags:Optional[JFlag]=None) -> Optional[Tuple[int,int,int,int,int]]:
        """Internal: revert a record to its previous version (used by :meth:`revert`,
        :meth:`unmodify`, :meth:`unremove` and ``jdb ^= keys``).

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The record key.
            row (Optional[int], optional): Row id, if already known (skips lookup). Defaults to None.
            flags (Optional[JFlag], optional): strategic modifiers behavioral flags. Defaults to None.

        Returns:
            Optional[Tuple[int,int,int,int,int]]: ``(row, file_id, offset, row_size, val_size)`` of the reverted record, or None if nothing was reverted.
        """
        key = str(key) if not isinstance(key, str) else key
        if key == '':
            return None

        _flags = flags # self.flags if flags is None else JFlag(flags)
        self._cache.pop(key, None)
        file_id = offset = row_size = val_size = cdays = mdays = ttl = _kflags = 0
        tmp_row = row
        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        io_read_key = io.read_key
        key_table = io.key_table
        while True:
            if key not in key_table:
                return None

            if row is None:
                _row = io.n_records
                for (_key, file_id, offset, row_size, val_size, _ver, cdays, mdays, ttl, _kflags) in io.KEY_iter(key_fp, _row, io._n_lines):
                    if _key == key:
                        row = _row
                        break
                    _row += 1

                if row is None:
                    return None
            else:
                if row < io.n_records:
                    return None

                _key, file_id, offset, row_size, val_size, _ver, cdays, mdays, ttl, _kflags = io_read_key(key_fp, row)
                if _key != key:
                    return None

            io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
            if sync_chg: # pragma: no cover
                row = tmp_row
                continue

            break

        dead_row = row
        # REC[n]

        old_row = key_table.get(key, -1, fp=key_fp)
        if not io.n_records > old_row >= 0:
            return None

        _key, old_file_id, old_offset, old_row_size, old_val_size, _old_ver, old_cdays, old_mdays, old_ttl, old_kflags = io_read_key(key_fp, old_row)
        if _key != key or old_kflags & WRITE_LOCK_MASK:
            # reverting an APPEND_ONLY record would shrink it through the back door
            return None

        io_write_key = io.write_key
        # preferences (READ_ONLY, HIDDEN, ...) belong to the record, so they stay
        new_kflags = (old_kflags & USER_FLAG_MASK & ~PAYLOAD_FLAG_MASK) | (_kflags & PAYLOAD_FLAG_MASK)
        if file_id == 0x10 and row_size == 0: # pragma: no cover
            io.groups[key] = self.create_jdb(KEY_file=self.files_obj.add_group(key))
            new_kflags |= KF_GROUP
        else:
            io.groups.pop(key, None)

        # old value: REC[n]-> DEAD[n]
        # new value -> REC[n]
        io_write_key(key_fp, dead_row, key, old_file_id, old_offset, old_row_size, old_val_size, cdays=old_cdays, mdays=old_mdays, ttl=old_ttl, flags=old_kflags&USER_FLAG_MASK)
        io_write_key(key_fp, old_row, key, file_id, offset, row_size, val_size, cdays=cdays, mdays=mdays, ttl=ttl, flags=new_kflags)
        new_kflags = (new_kflags | KF_EXPIRE) if ttl > 0 else (new_kflags & ~KF_EXPIRE)
        io.key_table.set(key, old_row, new_kflags)
        io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
        if key in self.chg_keys:
            self.chg_keys.remove(key)

        return old_row, file_id, offset, row_size, val_size

    def f_rename(self, fp_dict:Dict[int,IO], key:str, new_key:str) -> bool:
        """ Internal :meth:`rename` — atomically update a record's key name in the index.

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The existing key.
            new_key (str): The new key name.

        Returns:
            bool: True if the rename succeeded, False otherwise.

        Raises:
            KeyError: If ``new_key`` already exists.
        """
        key = str(key) if not isinstance(key, str) else key
        new_key = str(new_key) if not isinstance(new_key, str) else new_key

        if key == new_key:
            return False

        self._cache.pop(key, None)
        io = self.io
        key_table = io.key_table
        key_fp = fp_dict[-1] if fp_dict else None
        while True:
            if new_key in key_table:
                raise JKeyError(f'{new_key} already exist')

            row = key_table.get(key, -1, fp=key_fp)
            if row < 0:
                raise JKeyError(f'{key} not exist')

            io, fp_dict, key_fp, sync_chg = self.f_get_write_fp(fp_dict)
            if not sync_chg:
                break

        _key, file_id, offset, row_size, val_size, _ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row)
        if io.write_key(key_fp, row, new_key, file_id, offset, row_size, val_size, cdays=cdays, mdays=mdays, ttl=ttl, flags=kflags) > 0:
            sink = io.notify_sink
            if sink is not None:
                # the row is rewritten in place, so write_key() never sees the old name
                prev = sink.pop(key, None)
                sink[new_key] = ('C', io.sync_id, kflags, '') if prev is not None and prev[0] == 'C' else \
                                ('R', io.sync_id, kflags, key)
            io.sync_id = (io.sync_id + 1) & 0X_7FF_FFFF_FFFF
            io.swap_id = (io.swap_id + 1) & 0X_7FF_FFFF_FFFF
            key_table.pop(key, fp=key_fp)
            key_table.set(new_key, row, kflags)
            return True

        return False

    def f_get_write_fp(self, fp_dict:Dict[int,IO]) -> Tuple[JIo,Dict[int,IO],IO,bool]:
        """ Get write-mode file pointers, creating/truncating the KEY file if needed.
        
        Args:
            fp_dict (Dict[int, IO]): Currently open file handles.

        Returns:
            Tuple[JIo, Dict[int, IO], IO, bool]: ``(io, fp_dict, key_fp, created_new)``.

        Raises:
            RuntimeError: If the write-mode file lock cannot be acquired.
        """
        sync_id = self.io.sync_id
        file_lock = self.file_lock
        if file_lock.mode == 'w':
            io, fp_dict, key_fp = self.f_get_fp(fp_dict)
            return io, fp_dict, key_fp, sync_id != io.sync_id

        ident = file_lock.acquire(read_only=False, switch=True)
        if ident is None: # pragma: no cover
            raise RuntimeError

        if fp_dict is None:
            thd = self.th_table.get(ident, None)
            fp_dict = thd['fp'] if thd is not None else {-1: None}

        # Must close all files due to OS Cache issue
        for fp in fp_dict.values():
            if fp is None: continue
            fp.close()

        fp_dict.clear()
        io = self.io
        io.update_days()
        key_fp = None
        is_latest = self.files_obj.KEY_size() == io.file_size
        try:
            key_fp = fp_dict[-1] = self.files_obj.KEY_open('rb+', buffering=KEY_FILE_BUF_SIZE)
            data_type = io._data_type
            io.read_header(key_fp)
            if not is_latest or not io.is_updated():
                io.load_keys(key_fp, force=data_type==0)
                self.fsize = io.file_size
                self._cache.clear()

        except FileNotFoundError:
            if key_fp is not None:
                key_fp.close()

            io, key_fp = self._init_KEY()
            fp_dict[-1] = key_fp

        self.safe_line = io.n_records
        return io, fp_dict, key_fp, sync_id != io.sync_id

    def f_table_columns(self, fp_dict:Optional[Dict[int,IO]], \
            key:Optional[str]=None, with_hidden:bool=False) -> List[str]:

        """Discover the flat column layout of the database (pass 1 of a tabular export).

        Walks every KEY row once and folds each record into a column set: a
        ``dict`` record contributes its own keys, a scalar record contributes
        ``__1__``, and any other non-empty iterable contributes ``__V1__`` ...
        ``__Vn__``. The record key itself becomes the leading column, named
        ``_id`` unless ``key`` overrides it; ``$`` is appended until that name
        no longer clashes with a data column.

        Shared column pass behind :meth:`to_csv`, :meth:`to_pandas` and
        :meth:`to_polars`, so all three produce the same table shape.

        Args:
            fp_dict (Optional[Dict[int, IO]]): The thread's already-open file-pointer table.
            key (Optional[str], optional): Name for the leading record-key column. Defaults to ``_id``.
            with_hidden (bool, optional): Also visit records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.

        Returns:
            List[str]: The ordered column names, empty if no record is exportable.
        """
        fields = []
        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        f_decode_value = self.f_decode_value
        patterns = set()
        row_id = 0
        for (_key, file_id, offset, size, vsize, _ver, _cdays, _mdays, _ttl, kflags) in io.KEY_iter(key_fp, 0, io.n_records):
            if not with_hidden and kflags & KF_HIDDEN:
                continue

            # update_cache=False: a full-table scan must not evict the hot set
            val = f_decode_value(fp_dict, _key, file_id, offset, size, vsize, kflags, update_cache=False, copy=False)
            row_id += 1
            if (row_id % 1000) == 0:
                print('-', end='', flush=True)

            if isinstance(val, dict):
                kk = '|'.join(val)
                if kk not in patterns:
                    patterns.add(kk)
                    for kk in val:
                        if kk not in fields:
                            fields.append(kk)

            elif isinstance(val, (str, bytes, bytearray, int, float, bool)):
                kk = '__1__'
                if kk not in patterns:
                    patterns.add(kk)
                    fields.insert(0, kk)

            elif hasattr(val, '__iter__') and val:
                nn = len(val)
                kk = f'__V{nn}__'
                offset = 2 if '__1__' in patterns else 1
                if kk not in patterns:
                    patterns.add(kk)
                    for ii in range(nn):
                        kk = f'__V{ii+1}__'
                        patterns.add(kk)
                        if kk not in fields:
                            fields.insert(ii+offset, kk)

        if not fields:
            return fields

        kk = '_id' if not key else key
        while kk in fields and kk != fields[0]:
            kk += '$'

        if kk != fields[0]:
            fields.insert(0, kk)

        return fields

    def f_table_iter(self, fp_dict:Optional[Dict[int,IO]], fields:List[str], \
            with_hidden:bool=False) -> Generator[Dict[str,Any],None,None]:
        """Yield one flat row dict per record (pass 2 of a tabular export).

        ``fields`` must come from :meth:`f_table_columns` on the same database.
        Every yielded dict carries exactly those keys, with ``None`` for the
        columns a record does not fill; a fresh dict is built per row, so the
        consumer may keep it.

        Args:
            fp_dict (Optional[Dict[int, IO]]): The thread's already-open file-pointer table.
            fields (List[str]): Column names from :meth:`f_table_columns`; ``fields[0]`` receives the record key.
            with_hidden (bool, optional): Also yield records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.

        Yields:
            Dict[str, Any]: One row, keyed by column name.
        """
        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        f_decode_value = self.f_decode_value
        n_records = io.n_records
        id_field = fields[0]
        row_id = 0
        for (_key, file_id, offset, size, vsize, _ver, _cdays, _mdays, _ttl, kflags) in io.KEY_iter(key_fp, 0, n_records):
            if not with_hidden and kflags & KF_HIDDEN:
                continue

            val = f_decode_value(fp_dict, _key, file_id, offset, size, vsize, kflags, update_cache=False, copy=False)
            csv_row = {field:None for field in fields}
            csv_row[id_field] = _key

            if isinstance(val, dict):
                for field,vv in val.items():
                    csv_row[field] = val.get(field, None)

            elif isinstance(val, (str, bytes, bytearray, int, float, bool)):
                csv_row['__1__'] = val

            elif hasattr(val, '__iter__'):
                for ii,vv in enumerate(val):
                    csv_row[f'__V{ii+1}__'] = vv

            else:
                csv_row['__1__'] = str(val)

            yield csv_row
            row_id += 1
            if (row_id % 1000) == 0:
                print('.', end='', flush=True)

    def f_table_columnar(self, fp_dict:Optional[Dict[int,IO]], \
            key:Optional[str]=None, with_hidden:bool=False) -> Tuple[List[str],Dict[str,List[Any]]]:
        """Materialise the whole database as column lists (shared DataFrame builder).

        Runs :meth:`f_table_columns` then :meth:`f_table_iter`, transposing the
        rows into one list per column so a DataFrame constructor never has to
        walk a list of per-row dicts.

        Args:
            fp_dict (Optional[Dict[int, IO]]): The thread's already-open file-pointer table.
            key (Optional[str], optional): Name for the leading record-key column. Defaults to ``_id``.
            with_hidden (bool, optional): Also include records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.

        Returns:
            Tuple[List[str], Dict[str, List[Any]]]: ``(fields, columns)``; both are empty when no record is exportable.
        """
        fields = self.f_table_columns(fp_dict, key=key, with_hidden=with_hidden)
        if not fields:
            return fields, {}

        columns = {field:[] for field in fields}
        appends = [columns[field].append for field in fields]
        for row in self.f_table_iter(fp_dict, fields, with_hidden=with_hidden):
            for field,append in zip(fields, appends):
                append(row[field])

        return fields, columns

    @staticmethod
    def z_upgrade_API(KEY_path:Union[str,JDb]) -> JDb: # pragma: no cover
        """Convert an older database format to the latest API version.
        
        This method reads the existing database schema, resizes the index structure if necessary,
        migrates all tracking properties and physical indices to match the specifications of `API_LATEST`,
        and overwrites the legacy header. It ensures backward compatibility for older `.jdb` files by 
        re-encoding the storage pipelines.

        Args:
            KEY_path (Union[str, JDb]): The file path string to the legacy database, or an already 
                initialized JDb instance that requires upgrading.

        Returns:
            JDb: The fully upgraded database controller instance running on the newest API format.

        Raises:
            TypeError: If the provided `KEY_path` cannot be resolved into a valid JDb instance, 
                or if the current API version is missing/invalid.

        Example:
            >>> from omni_json_db import JDb
            >>> # Upgrade a legacy database file to the latest API
            >>> upgraded_db = JDb.z_upgrade_API('db/legacy_data.jdb')
            >>> print(upgraded_db.io.api_ver)
        """
        if isinstance(KEY_path, JDb):
            jdb = KEY_path
        else:
            jdb = JDb(KEY_path)

        if not isinstance(jdb, JDb):
            raise TypeError

        if not isinstance(jdb.io.api_ver, int):
            raise TypeError

        KEY_path = jdb.files_obj.get_path()
        if jdb.io.api_ver >= API_LATEST:
            print(f'[JDb|v{jdb.io.api_ver}] {KEY_path} uses the latest API')
            return jdb

        print(Style(f'[JDb|v{jdb.io.api_ver}] Start to upgrade {KEY_path}, DON\'T STOP until finish !!!', yellow=1))
        with jdb.open(read_only=False) as fp:
            src_io, fp, key_fp = jdb.f_get_fp(fp)
            zip_type    = src_io.zip_type_str
            data_type   = src_io.data_type_str
            index_size  = old_index_size = src_io.index_size
            n_records   = src_io.n_records
            n_lines     = src_io.n_lines
            extra_size  = 8 if jdb.io.api_ver > 0 else 24

            src_io.seek(key_fp, 0)
            line = bytearray(old_index_size)
            for row_id in range(n_lines):
                rd_size = key_fp.readinto(line)
                if rd_size == old_index_size:
                    row = line.rstrip(b'\n \x00')
                    index_size = max(index_size, len(row)+extra_size)

            if index_size > src_io.index_size:
                src_io.resize_keys(key_fp, index_size)

            src_io      = jdb.io
            index_size  = src_io.index_size
            print(f'[JDb|v{src_io.api_ver}|{data_type}({zip_type})|i{index_size}|#{n_records}/{n_lines}] upgrading {KEY_path} to v{API_LATEST}')

            if data_type == 'L+J':
                data_type = 'J+J'

            dst_io = JIo(
                files_obj=src_io.files_obj.copy(), # due to JNetFiles
                data_type=data_type,
                zip_type=zip_type,
                key_limit=src_io._key_limit,
                api_ver=src_io.api_ver,
                index_size=index_size,
                sync_id=0,
                min_value_size=src_io.min_value_size,
                max_file_size=src_io.max_file_size,
                reserved_rate=src_io.reserved_rate,
                key_codec=src_io._key_codec,
                val_codec=src_io._val_codec)

            dst_io.change_APIs(API_LATEST, dst_io._data_type, dst_io._zip_type) # use latest API
            dst_io.sync_id      = (src_io.sync_id + 1) & 0X_7FF_FFFF_FFFF
            dst_io.n_records    = n_records
            dst_io.n_lines      = n_lines
            dst_io.swap_id      = src_io.swap_id
            dst_io.remv_id      = src_io.remv_id

            src_read_key = src_io.read_key
            dst_write_key = dst_io.write_key
            for row_id in range(n_lines):
                row_data = src_read_key(key_fp, row_id)
                dst_write_key(key_fp, row_id, *row_data)

            dst_io.write_header(key_fp)
            dst_io.file_size = key_fp.seek(0,2) + 1
            key_fp.write(b'\n')

            dst_io.key_table = src_io.key_table
            dst_io.file_table = src_io.file_table
            jdb.io = dst_io

        print(Style(f'[JDb|v{jdb.io.api_ver}|{jdb.io.data_type_str}({jdb.io.zip_type_str})|i{jdb.io.index_size}|#{jdb.io.n_records}/{jdb.io.n_lines}] {KEY_path} is finished to upgrade !!!', green=1))
        return jdb

    @staticmethod
    def z_upgrade_KEY_day(KEY_path:Union[str,JDbReader]) -> JDb:
        """
        Fix legacy pre-2000 date offsets stored in the database index.

        Older databases stored days relative to a different epoch; this scans all rows,
        corrects the timestamp field via bitwise masks, and rewrites the file header.

        Args:
            KEY_path (Union[str, JDbReader]): Path to the database, or an existing JDb/JDbReader instance.

        Returns:
            JDb: The database, with corrected timestamps.

        Raises:
            TypeError: If ``KEY_path`` is not a valid path or JDb/JDbReader instance.

        Example:
            >>> from omni_json_db import JDb
            >>> fixed_db = JDb.z_upgrade_KEY_day('db/old_timestamps.jdb')
        """
        if isinstance(KEY_path, JDbReader):
            jdb = KEY_path
        else:
            jdb = JDb(KEY_path)

        if not isinstance(jdb, JDb):
            raise TypeError

        KEY_path = jdb.files_obj.get_path()
        if not path_exists(KEY_path):
            return jdb

        stats = os_stat(KEY_path)
        if stats.st_mtime > 1769506826:
            print(f'[JDb|v{jdb.io.api_ver}] {KEY_path} uses the latest API')
            return jdb

        year_2000  = 730119
        print(Style(f'[JDb|v{jdb.io.api_ver}] Start to upgrade {KEY_path}, DON\'T STOP until finish !!!', yellow=1))
        with jdb.open(read_only=False) as fp:
            io, fp, key_fp = jdb.f_get_fp(fp)
            read_key = io.read_key
            write_key = io.write_key
            for row_id in range(io.n_lines):
                key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags = read_key(key_fp, row_id)
                if cdays < year_2000:
                    _shift = year_2000 & OLD_DAY_MASK
                    write_key(key_fp, row_id, key, file_id, offset, row_size, val_size, ver, cdays+_shift, mdays+_shift, ttl, flags=kflags)

                if (row_id+1)%1000 == 0:
                    print('.', end='', flush=True)

            io.write_header(key_fp)
            io.file_size = key_fp.seek(0,2) + 1
            key_fp.write(b'\n')

        print(Style(f'[JDb|v{jdb.io.api_ver}|{jdb.io.data_type_str}({jdb.io.zip_type_str})|i{jdb.io.index_size}|#{jdb.io.n_records}/{jdb.io.n_lines}] {KEY_path} is finished to upgrade !!!', green=1))
        return jdb

    @staticmethod
    def z_dumps(data:Union[Any,JDbReader], ret_type:Optional[str]=None) -> bytes:
        """
        convert any data into Json/Marshal/Pickle/Msgpack/YAML format
        
        Args:
            data (Any): target Python data
                
                - support str/bytes/int/float/bool/None/dict/list/set/tuple/JDb
            
            ret_type (str, optional): return format                
                
                - "J" = JSON format (default)
                - "U" = User format
                - "M" = Marshal format
                - "P" = Pickle format
                - "S" = Msgpack format
                - "Y" = YAML format                

        Returns:
            bytes: converted data 
        
        Raises:
            ValueError: invalid ret_type

        Example:
            >>> dumps([1,2], 'J')
            >>> dumps([1,2], 'M') 
            >>> dumps([1,2], 'P') 
            >>> dumps([1,2], 'S') 
            >>> dumps([1,2], 'Y')
        """
        if isinstance(data, JDbReader):
            ret_type = data.data_type[-1] if ret_type is None else ret_type
            data = dict(data)

        if ret_type is None:
            ret_type = 'J'

        ret_type_u = ret_type.upper()
        if ret_type_u not in 'JUMPSY':
            raise ValueError('date_type must be (J)son/(M)arshal/(P)ickle/M(S)gpack/(Y)aml/(U)ser')

        dumps = g_VAL_J.dumps if ret_type_u == 'J' else \
            g_VAL_U.dumps if ret_type_u == 'U' else \
            g_VAL_M.dumps if ret_type_u == 'M' else \
            g_VAL_P.dumps if ret_type_u == 'P' else \
            g_VAL_S.dumps if ret_type_u == 'S' else \
            g_VAL_Y.dumps

        return dumps(data)

    @staticmethod
    def z_loads(data:bytes, ret_type:str='J') -> Any:
        """
        convert Json/Marshal/Pickle/Msgpack/YAML bytes into Python data
        
        Args:
            data (Any): Json/Msgpack/Marshal/Pickle bytes                
            ret_type (str, optional): return format

                - "J" = JSON format
                - "U" = User format
                - "M" = Marshal format
                - "P" = Pickle format
                - "S" = Msgpack format
                - "Y" = YAML format                

        Returns:
            bytes: Python data
        
        Raises:
            ValueError: invalid ret_type

        Example:
            >>> loads(dumps([1,2], 'J'), 'J') # Output: [1,2]
            >>> loads(dumps([1,2], 'M'), 'M') # Output: [1,2] 
            >>> loads(dumps([1,2], 'P'), 'P') # Output: [1,2]
            >>> loads(dumps([1,2], 'S'), 'S') # Output: [1,2]
            >>> loads(dumps([1,2], 'Y'), 'J') # Output: [1,2]
        """
        ret_type_u = ret_type.upper()
        if ret_type_u not in 'JUMPSY':
            raise ValueError('date_type must be (J)son/(M)arshal/(P)ickle/M(S)gpack/(Y)aml/(U)ser')

        loads = g_VAL_J.loads if ret_type_u == 'J' else \
            g_VAL_U.loads if ret_type_u == 'U' else \
            g_VAL_M.loads if ret_type_u == 'M' else \
            g_VAL_P.loads if ret_type_u == 'P' else \
            g_VAL_S.loads if ret_type_u == 'S' else \
            g_VAL_Y.loads

        return loads(data)

#
