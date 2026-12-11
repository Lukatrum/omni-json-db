# pylint: disable=too-many-lines, unnecessary-comprehension, contextmanager-generator-missing-cleanup, consider-using-with, too-many-boolean-expressions
from __future__ import annotations
from contextlib import contextmanager
from collections import OrderedDict
from datetime import date as dt_date, datetime, timedelta
from re import compile as re_compile, match as re_match, Pattern
from threading import RLock, Thread, get_ident
from struct import Struct
from time import perf_counter
from typing import Any, Union, Optional, Tuple, Set, List, Dict, Callable, Generator, IO
#-----------------------------------------------------------------------------
from .jdb_io import JIo, DictKeyTable, KEY_FILE_BUF_SIZE, VAL_FILE_BUF_SIZE, THE_1ST_DATE, HEADER_SIZE
from .jdb_notify import JNotify, JEvent, Selector, compile_match, ALL_OPS, DEFAULT_OPS, RING_LIMIT
from .jdb_file import JFilesBase, JMemFiles, JDiskFiles
from .jdb_net import JNetFiles
from .jdb_dc import dc_fill, is_dc
from .jdb_codec import HALF_MIN_DAYS
from .jdb_query import QUERY_OPS, Condition, \
            sorted_by_rules, parse_group_by, grouped_by_rules, \
            match_KEY_rules, match_DATE_rules, match_VAL_rules
from .utils import FileLock, Style, JError, JKeyError, JValueError, JAttributeError, \
            JFlag, JKeyFlag, JTypeError, JDbBase, deepcopy, MISSING, EXPIRED, KEY_FLAG_MASK, \
            TRANSIENT_FLAG_MASK, conv_to_key_flags, pop_transient_flags, \
            KF_GROUP, KF_LINK, KF_HIDDEN, KF_NO_CACHE, KF_EXPIRE, KF_UNLOCK, \
            KF_NO_FOLLOW, F_REVERT, F_FSYNC, get_display_width, print_table
#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
#-----------------------------------------------------------------------------
_Float64_pack = Struct("<d").pack   # sizeof() == 8 thread-safe  | <d = little-endian
_Float64_unpack = Struct("<d").unpack
_Int64_pack = Struct("q").pack      # sizeof() == 8 thread-safe
_Int64_unpack = Struct("q").unpack
_UInt64_pack = Struct("Q").pack     # sizeof() == 8 thread-safe
_UInt64_unpack = Struct("Q").unpack
_UInt64_x2_pack = Struct("QQ").pack # thread-safe
_UInt64_x2_unpack = Struct("QQ").unpack

SEP_SYM = ':::' # ignore to use re symbols (+-*?.{}()[]^$|\)
SEP_LEN = len(SEP_SYM)

#---------------------------------------------------------------------
#---------------------------------------------------------------------
#---------------------------------------------------------------------
#---------------------------------------------------------------------
class JDbKey:
    """A lightweight, read-only interface for interacting strictly with the keys of a :class:`JDbReader` instance."""
    __slots__ = ('jdb', )

    def __init__(self, jdb:JDbReader):
        """Initialize the JDbKey instance.

        Args:
            jdb (JDbReader): The parent database reader instance to bind to.
        """
        self.jdb:JDbReader = jdb

    def __repr__(self) -> str:
        """Return the string representation of the JDbKey instance.

        Returns:
            str: The object's memory address and class name.
        """
        return f'<{type(self).__name__} at {hex(id(self))}>'

    def __getitem__(self, key:Any) -> Union[dict,tuple,None]:
        """Retrieve key metadata or filter keys based on a variety of condition types.

        Args:
            key (Any): The filter criteria.
                
                - str | bool | bytes

                    - val = jdb.keys['name']

                - Condition

                    - val = jdb.keys[Query().name.startswith('A')]

                - slice | date | datetime | float | int

                    >>> matches = jdb.keys[date(2020,1,1)::r'key[0-9]'] # get date from 2020-1-1 to now key and match r'key[0-9]'
                    >>> matches = jdb.keys[:100:r'key[0-9]'] # get 1-100th row keys and match r'key[0-9]'
                    >>> matches = jdb.keys[date.today()]     # get today modified/new keys
                    >>> matches = jdb.keys[datetime.now()]   # get today new keys
                    >>> matches = jdb.keys[1:10:2]   # get 2nd - 9th and step=2 key info
                    >>> matches = jdb.keys[-10.:]    # keys written in the last 10 write sessions
                    >>> matches = jdb.keys[:]        # get all key info
                    >>> matches = jdb.keys[0]        # get 1st key info
                    >>> matches = jdb.keys[-1]       # get last key info
                    >>> matches = jdb.keys[-1.]      # get all key info which sync_id is matched

                - re.Pattern

                    >>> matches = jdb.keys[re.compile(r'key[0-9]')]

                - function(k,v)

                    >>> matches = jdb.keys[lambda k,v: k.startswith('key')]
                    >>> matches = jdb.keys[lambda k,v: v == 10]

                - function(k)

                    >>> matches = jdb.keys[lambda k: k[0] == 'k']

                - tuple | set | list | dict

                    >>> matches = jdb.keys[1, 2, 3, 'a']
                    >>> matches = jdb.keys[(1, 2, 3, 'a')]
                    >>> matches = jdb.keys[{1, 2, 3, 'a'}]
                    >>> matches = jdb.keys[[1, 2, 3, 'a']]
                    >>> matches = jdb.keys[{1:0, 2:1, 3:2, 'a':3}]

        Returns:
            dict | tuple | None: Metadata tuple if a single string is passed, a dictionary of matched keys to their metadata, or ``None`` if not found.

        """
        if isinstance(key, str):
            if key.find(SEP_SYM) >= 0 and key not in self.jdb:
                return {k:v for k,v in self.item_iter(key)}

        elif isinstance(key, (bytes, bytearray)): # pragma: no cover
            key = bytes(key) if isinstance(key, bytearray) else key
            try:
                key = key.decode('utf8')
            except (UnicodeDecodeError, ValueError):
                key = str(key)

        elif isinstance(key, Condition):
            jdb = self.jdb
            matches = {}
            with jdb.open(read_only=True) as fp:
                io, fp, key_fp = jdb.f_get_fp(fp)
                key_table = io.key_table
                io_read_key = io.read_key
                for _key,_val in jdb.find_iter(key):
                    row_id = key_table.get(_key, -1, fp=key_fp)
                    _k, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                    cdate = THE_1ST_DATE + timedelta(days=cdays)
                    mdate = THE_1ST_DATE + timedelta(days=mdays)
                    matches[_key] = (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

            return matches

        elif isinstance(key, (int, float, slice, dt_date, datetime, Pattern)) \
                or callable(key) \
                or hasattr(key, '__iter__'):
            return {k:v for k,v in self.item_iter(key)}

        jdb = self.jdb
        with jdb.open(read_only=True) as fp:
            io, fp, key_fp = jdb.f_get_fp(fp)
            key = str(key) if not isinstance(key, str) else key
            key_table = io.key_table
            row_id = key_table.get(key, -1, fp=key_fp)
            if io.n_records > row_id >= 0:
                _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row_id)
                cdate = THE_1ST_DATE + timedelta(days=cdays)
                mdate = THE_1ST_DATE + timedelta(days=mdays)
                return (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

        return None

    def __setitem__(self, key:Any, val:Any) -> None:
        """Prevent item modification on a read-only key interface.

        Args:
            key (Any): The storage key or identifier.
            val (Any): The value payload to assign.

        Raises:
            JAttributeError: Always raised to enforce read-only integrity.
        """
        raise JAttributeError('read only') # pragma: no cover

    def __delitem__(self, key:Any):
        """Prevent item deletion from a read-only key interface.

        Args:
            key (Any): The storage key to remove.

        Raises:
            JAttributeError: Always raised to enforce read-only integrity.
        """
        raise JAttributeError('read only')

    def __len__(self) -> int:
        """Get the total number of records in the associated database.

        Returns:
            int: The record count.
        """
        return len(self.jdb)

    def __call__(self, \
            keys:Optional[Any]=None, \
            vals:Optional[Any]=None, \
            date:Optional[Any]=None, \
            limit:int=0, \
            skip:int=0, \
            with_hidden:bool=False, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            **kwargs) -> Generator[str, None, None]:
        """Execute a search query returning matching keys as a generator.
        
        Args:
            keys (Any, optional): Condition for filtering keys. Defaults to ``None``.
            vals (Any, optional): Condition for filtering values. Defaults to ``None``.
            date (Any, optional): Date range filter. Defaults to ``None``.
            limit (int, optional): Maximum number of results to yield. Defaults to 0 (no limit).
            skip (int, optional): skip number of matched records, Defaults to 0.
            with_hidden (bool, optional): Include records carrying
                :attr:`JKeyFlag.HIDDEN`. This is a query API, so like
                :meth:`JDbReader.find` and :meth:`JDbReader.show` it hides them
                by default. Defaults to ``False``.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Filter on the
                record's :class:`JKeyFlag` bits. A ``chmod``-style string puts each
                flag in one of three states: ``'+r'`` requires it, ``'-r'`` forbids
                it, ``'*r'`` explicitly leaves it unconstrained, and a flag you
                don't name keeps this method's default. So ``'+0-r'`` means "tagged
                USER0 and not read-only". An ``int``/:class:`JKeyFlag` requires
                every bit it names. ``h`` is the only flag with a non-neutral
                default. Defaults to None.
            **kwargs: Additional filtering arguments.

        Yields:
            str: Matched key.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'key1':[0,1], 'key2':[1,2], 'key3':[3,4,5]}
            >>> print(set(jdb.keys(r'[12]$', ANY=2)))
            {'key2'}
            >>> print(set(jdb.keys(HAS=3))) # any record contains 3
            {'key3'}
        """
        jdb = self.jdb
        # The key-table shortcut below is only equivalent to a full scan when
        # NOTHING constrains the result. Testing just the filter arguments made
        # ``keys(limit=2)``, ``keys(skip=4)`` and ``keys()`` (which must hide
        # HIDDEN records, this being a query API) silently return every key.
        if keys or vals or date or key_flags or kwargs or limit or skip or not with_hidden:
            for key, _val in jdb.find_iter(keys=keys, vals=vals, date=date, limit=limit, skip=skip, with_value=False, with_date=False, with_hidden=with_hidden, key_flags=key_flags, **kwargs):
                yield key

        else:
            # unconstrained AND hidden records are wanted: the key table is the
            # whole answer, so skip the per-row reads.
            yield from self

    def __iter__(self) -> Generator[str, None, None]:
        """Iterate over all keys present in the database.
        
        Yields:
            str: The next key in the database.
        """
        jdb = self.jdb
        with jdb.open(read_only=True):
            yield from jdb.io.key_table

    def __contains__(self, keys:Set[str]) -> bool:
        """Check if the current key table is a superset of the provided keys.
        
        Args:
            keys (Set[str]): A set of keys to check.

        Returns:
            bool: ``True`` if all provided keys exist in the database, ``False`` otherwise.

        Example:
            >>> jdb = JDb()
            >>> jdb['user_1', 'user_2', 'user_3'] = 0
            >>> {'user_1', 'user_2'} in jdb.keys
            True
        """
        return self.is_superset(keys)

    def __eq__(self, keys:Union[set,dict,JDbReader,JDbKey]) -> bool:
        """Compare with another collection or database (delegates to the
        parent database's ``==``).

        Args:
            keys (set | dict | JDbReader | JDbKey): The target to compare
                against. A ``set`` or :class:`JDbKey` compares keys only;
                a ``dict`` or :class:`JDbReader` compares keys AND values.

        Returns:
            bool: ``True`` if equal, ``False`` otherwise.

        Example:
            >>> jdb = JDb()
            >>> jdb['user_1', 'user_2'] = 0
            >>> jdb.keys == {'user_1', 'user_2'}
            True
        """
        return self.jdb == keys

    def __sub__(self, keys:Set[str]) -> Set[str]:
        """
        Return the difference between current keys and the provided set.

        Args:
            keys (Set[str]): The keys to subtract.

        Returns:
            Set[str]: The resulting difference set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {f'user_{v+1}':v for v in range(3)}
            >>> jdb.keys - {'user_1'}
            {'user_2', 'user_3'}
        """
        return self.difference(keys)

    def __add__(self, keys:Set[str]) -> Set[str]:
        """
        Return the union of current keys and the provided set.

        Args:
            keys (Set[str]): The keys to add.

        Returns:
            Set[str]: The resulting union set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.keys + {'new_user'}
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __or__(self, keys:Set[str]) -> Set[str]:
        """
        Return the union of current keys and the provided set using the bitwise OR operator.

        Args:
            keys (Set[str]): The keys to unify.

        Returns:
            Set[str]: The union set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.keys | {'new_user'}
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __and__(self, keys:Set[str]) -> Set[str]:
        """
        Return the intersection of current keys and the provided set.

        Args:
            keys (Set[str]): The keys to intersect with.

        Returns:
            Set[str]: The intersection set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.keys & {'user_1', 'missing_user'}
            {'user_1'}
        """
        return self.intersection(keys)

    def __xor__(self, keys:Set[str]) -> Set[str]:
        """
        Return the symmetric difference between current keys and the provided set.

        Args:
            keys (Set[str]): The keys to compare.

        Returns:
            Set[str]: The symmetric difference set.
        
        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.keys ^ {'user_1', 'new_user'}
            {'user_2', 'new_user'}
        """
        return self.non_intersection(keys)

    def __rsub__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side subtraction (difference) operation.

        Args:
            keys (Set[str]): The baseline set.

        Returns:
            Set[str]: Elements in the given set but not in the database.
    
        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'user_1', 'new_user'} - jdb.keys
            {'new_user'}
        """
        return self.jdb.__rsub__(keys)

    def __radd__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side addition (union) operation.

        Args:
            keys (Set[str]): The set to add.

        Returns:
            Set[str]: The union set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'new_user'} + jdb.keys
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __ror__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side bitwise OR (union) operation.

        Args:
            keys (Set[str]): The set to unify.

        Returns:
            Set[str]: The union set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'new_user'} | jdb.keys
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __rand__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side bitwise AND (intersection) operation.

        Args:
            keys (Set[str]): The set to intersect.

        Returns:
            Set[str]: The intersection set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'user_1', 'missing_user'} & jdb.keys
            {'user_1'}
        """
        return self.intersection(keys)

    def __rxor__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side bitwise XOR (symmetric difference) operation.

        Args:
            keys (Set[str]): The set to compare.

        Returns:
            Set[str]: The symmetric difference set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'user_1', 'new_user'} ^ jdb.keys
            {'user_2', 'new_user'}
        """
        return self.symmetric_difference(keys)

    def non_joint(self, keys:Set[str]) -> Set[str]:
        """
        Return the keys from the provided set that do NOT exist in the database.

        Note: this is the reverse of :meth:`difference` — ``non_joint(x)`` is
        ``x - db.keys`` while ``difference(x)`` is ``db.keys - x``.

        Args:
            keys (Set[str]): The keys to check.

        Returns:
            Set[str]: Keys from ``keys`` that are not present in the database.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.keys.non_joint({'user_1', 'new_user'})
            {'new_user'}
        """
        return self.jdb.non_joint(keys)

    def joint(self, keys:Set[str]) -> Set[str]:
        """
        Find the intersection (joint) between this database keys and the provided set.

        Args:
            keys (Set[str]): The set of keys to check.

        Returns:
            Set[str]: The intersected set of keys.
        """
        return self.jdb.joint(keys)

    def union(self, keys:Set[str]) -> Set[str]:
        """
        Combine current database keys with the provided set.

        Args:
            keys (Set[str]): The keys to unite.

        Returns:
            Set[str]: The combined set.
        """
        return self.jdb.union(keys)

    def intersection(self, keys:Set[str]) -> Set[str]:
        """
        Calculate the intersection between database keys and the provided set.

        Args:
            keys (Set[str]): The set to intersect.

        Returns:
            Set[str]: The intersected set.
        """
        return self.jdb.intersection(keys)

    def non_intersection(self, keys:Set[str]) -> Set[str]:
        """
        Calculate the non-intersecting elements (symmetric difference).

        Args:
            keys (Set[str]): The set to compare.

        Returns:
            Set[str]: Elements in either sets but not both.
        """
        return self.jdb.non_intersection(keys)

    def symmetric_difference(self, keys:Set[str]) -> Set[str]:
        """
        Alias for non_intersection. Calculate the symmetric difference.

        Args:
            keys (Set[str]): The set to compare.

        Returns:
            Set[str]: The symmetric difference set.
        """
        return self.jdb.symmetric_difference(keys)

    def difference(self, keys:Set[str]) -> Set[str]:
        """
        Calculate the difference between database keys and the provided set.

        Args:
            keys (Set[str]): The set to subtract.

        Returns:
            Set[str]: The difference set.
        """
        return self.jdb.difference(keys)

    def is_superset(self, keys:Set[str]) -> bool:
        """
        Check if the database key table contains all keys in the provided set.

        Args:
            keys (Set[str]): The set to check.

        Returns:
            bool: True if it is a superset, False otherwise.
        """
        return self.jdb.is_superset(keys)

    def is_subset(self, keys:Set[str]) -> bool:
        """
        Check if all database keys exist within the provided set.

        Args:
            keys (Set[str]): The set to check against.

        Returns:
            bool: True if it is a subset, False otherwise.
        """
        return self.jdb.is_subset(keys)

    def is_disjoint(self, keys:Set[str]) -> bool:
        """
        Check if the database key table and the provided set have no keys in common.

        Args:
            keys (Set[str]): The set to check.

        Returns:
            bool: True if disjoint, False otherwise.
        """
        return self.jdb.is_disjoint(keys)

    def has(self, key:str) -> bool:
        """
        Check if a specific key exists in the database.

        Args:
            key (str): The key to locate.

        Returns:
            bool: True if the key exists, False otherwise.
        """
        return self.jdb.has(key)

    def has_any(self, keys:Set[str]) -> bool:
        """
        Check if at least one key from the provided set exists in the database.

        Args:
            keys (Set[str]): The keys to search for.

        Returns:
            bool: True if any key matches, False otherwise.
        """
        return self.jdb.has_any(keys)

    def has_all(self, keys:Set[str]) -> bool:
        """
        Check if all keys from the provided set exist in the database.

        Args:
            keys (Set[str]): The keys to search for.

        Returns:
            bool: True if all keys match, False otherwise.
        """
        return self.jdb.has_all(keys)

    def get_flags(self, key:Union[str,Any]=None) -> Dict[str,Tuple[int,Union[int,float]]]:
        """Read the :class:`JKeyFlag` bits stored on every record matching ``key``.

        Thin wrapper over :meth:`JDbReader.get_key_flags`; see there for the
        full contract.

        Args:
            key (Union[str, Any], optional): Selector accepted by
                :meth:`item_iter`. ``None`` matches every record. Defaults to None.

        Returns:
            Dict[str, Tuple[int, int]]: ``{key: (flags, ttl)}``, always a dict
            even for a single key name. ``flags`` is a plain int; wrap it in
            :class:`JKeyFlag` to test individual bits. ``ttl`` is 0 for a record
            without one.

        Example:
            >>> jdb.keys.get_flags('audit/2026-08')
            {'audit/2026-08': (20, 0)}
        """
        return self.jdb.get_key_flags(key)

    def set_flags(self, key:Union[str,Any]=None,\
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
                        user3:Optional[bool]=None,\
                        ttl:Optional[Union[int,float,timedelta]]=None) -> Dict[str,Tuple[int,Union[int,float]]]:
        """Set or clear :class:`JKeyFlag` bits on every record matching ``key``.

        Thin wrapper over :meth:`JDb.set_key_flags`; see there for the full
        contract. Raises :class:`JAttributeError` on a read-only database.

        Args:
            key (Union[str, Any], optional): Selector accepted by
                :meth:`item_iter`. ``None`` matches every record. Defaults to None.
            flags (Optional[Union[str, int, JKeyFlag]], optional): Flags to apply
                before the per-flag keywords below; a ``chmod``-style string such as
                ``'ra'`` or ``'+h-c'`` is relative, an ``int``/:class:`JKeyFlag` is
                absolute. See :meth:`JDb.set_key_flags`. Defaults to None.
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
            ttl (Optional[int], optional): Lifetime in days from the record's
                *modified* date, clamped to :data:`MAX_TTL_DAYS` (511). ``0``
                removes the TTL and restores the wide 22-bit modified-delta
                layout; ``None`` (the default) leaves it as it is. Defaults to None.

        Returns:
            Dict[str, Tuple[int, int]]: ``{key: (new_flags, new_ttl)}`` for the
            records that changed.

        Example:
            >>> jdb.keys.set_flags('audit/2026-08', append_only=True, no_revert=True)
            {'audit/2026-08': (20,0)}
        """
        return self.jdb.set_key_flags(key, flags, read_only=read_only, append_only=append_only,
                        no_cache=no_cache, no_revert=no_revert, no_delete=no_delete, hidden=hidden,
                        user0=user0, user1=user1, user2=user2, user3=user3, ttl=ttl)

    def item_iter(self, \
            key:Optional[Any]=None, \
            with_hidden:bool=True, \
            with_expired:bool=True) -> Generator[Tuple[str,tuple], None, None]:
        """
        Iterate over keys and their corresponding metadata tuples based on filter criteria.

        Args:
            key (Optional[Any], optional): Filtering criteria (slice, date, regex, etc.). Defaults to None.

                - str | bool | bytes
                    >>> matches = jdb.keys['name']
                    >>> matches = jdb.keys['group:::name']   # key 'name' inside group DB 'group'
                    >>> matches = jdb.keys[':::name']        # key 'name' inside any group DB

                - int (row index)
                    >>> matches = jdb.keys[1]        # 2nd row's key info
                    >>> matches = jdb.keys[-1]       # last row's key info

                - float (sync_id / version)
                    >>> matches = jdb.keys[-1.]      # keys written in the latest write session
                    >>> matches = jdb.keys[5.]       # keys whose version == 5

                - slice | date | datetime | Condition
                    >>> matches = jdb.keys[date(2020,1,1)::r'key[0-9]'] # get date from 2020-1-1 to now key and match r'key[0-9]'
                    >>> matches = jdb.keys[:100:r'key[0-9]'] # get 1-100th row keys and match r'key[0-9]'
                    >>> matches = jdb.keys[date.today()]     # get today modified/new keys
                    >>> matches = jdb.keys[datetime.now()]   # get today new keys
                    >>> matches = jdb.keys[1:10:2]   # get 2nd - 9th and step=2 key info
                    >>> matches = jdb.keys[-10.:]    # keys written in the last 10 write sessions
                    >>> matches = jdb.keys[:]        # get all key info
                    >>> matches = jdb.keys[Query().name.endswith('e')]

                - re.Pattern
                    >>> matches = jdb.keys[re.compile(r'key[0-9]')]

                - function(k,v)
                    >>> matches = jdb.keys[lambda k,v: k.startswith('key')]
                    >>> matches = jdb.keys[lambda k,v: v == 10]

                - function(k)
                    >>> matches = jdb.keys[lambda k: k[0] == 'k']

                - tuple | set | list | dict
                    >>> matches = jdb.keys[1, 2, 3, 'a']
                    >>> matches = jdb.keys[(1, 2, 3, 'a')]
                    >>> matches = jdb.keys[{1, 2, 3, 'a'}]
                    >>> matches = jdb.keys[[1, 2, 3, 'a']]
                    >>> matches = jdb.keys[{1:0, 2:1, 3:2, 'a':3}]

                - None: get all items
                    >>> all_keys = dict(jdb.keys.item_iter(None))

            with_hidden (bool, optional): Let scanning forms match records
                carrying :attr:`JKeyFlag.HIDDEN` too. Pass ``False`` to skip
                them, the way :meth:`find` and :meth:`show` do.
                Defaults to ``True``.
            with_expired (bool, optional): Yield records whose TTL has run out.
                This is the metadata view, so it defaults to ``True``: an
                expired record no longer answers :meth:`JDbReader.get`, and
                being able to still see its row -- and its ``ttl`` -- is the
                point. Pass ``False`` for a listing that agrees with what
                reads will actually return. Defaults to ``True``.

        Yields:
            (str, tuple):

                - [0] key
                - [1] tuple

                    - [0] row_id:int
                    - [1] file_id:int
                    - [2] offset:int
                    - [3] row_size:int
                    - [4] val_size:int
                    - [5] version:int
                    - [6] cdays:int - created day index
                    - [7] mdays:int|float - last modified day index; a sub-day ttl carries the minute-of-day in the fraction
                    - [8] ttl:int|float - lifetime in days from mdays; below 1.0 it is a minute ttl (0 = no TTL)
                    - [9] kflags:int - key flags
                    - [10] modified date: str (eg. '2000-01-01')
                    - [11] created date: str  (eg. '2000-01-01')
        """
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
            key = slice(0,None) if key is None else key

        jdb = self.jdb

        with jdb.open(read_only=True) as fp:
            io, fp, key_fp = jdb.f_get_fp(fp)
            key_table = io.key_table
            io_now, io_days = io.live_now - HALF_MIN_DAYS, io.days
            skip = (lambda _mdays, _ttl, _kflags: False) if with_hidden and with_expired else \
                (lambda _mdays, _ttl, _kflags: _ttl and (io_days > _mdays + _ttl if _ttl >= 1 else io_now > _mdays + _ttl)) if with_hidden else \
                (lambda _mdays, _ttl, _kflags: _kflags & KF_HIDDEN) if with_expired else \
                (lambda _mdays, _ttl, _kflags: _kflags & KF_HIDDEN or _ttl and (io_days > _mdays + _ttl if _ttl >= 1 else io_now > _mdays + _ttl))
            if isinstance(key, str):
                idx = key.find(SEP_SYM)
                if idx < 0:
                    row_id = key_table.get(key, -1, fp=key_fp)
                    if io.n_records > row_id >= 0:
                        _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row_id)
                        if not skip(mdays, ttl, kflags):
                            cdate = THE_1ST_DATE + timedelta(days=cdays)
                            mdate = THE_1ST_DATE + timedelta(days=mdays)
                            yield _key, (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

                    return

                grp_name, jdb_key = key[:idx], key[idx+SEP_LEN:]
                f_get_group = jdb.f_get_group
                if not grp_name:
                    for grp_name in io.group_iter(key_fp):
                        _rid, kflags = key_table.get_both(grp_name, fp=key_fp)
                        if kflags >= 0 and (with_hidden or not kflags & KF_HIDDEN):
                            group_jdb = f_get_group(fp, grp_name)
                            if isinstance(group_jdb, JDbReader):
                                for _key,_info in group_jdb.keys.item_iter(jdb_key, with_hidden=with_hidden, with_expired=with_expired):
                                    yield grp_name+SEP_SYM+_key, _info
                else:
                    _rid, kflags = key_table.get_both(grp_name, fp=key_fp)
                    if kflags >= 0 and (with_hidden or not kflags & KF_HIDDEN):
                        group_jdb = f_get_group(fp, grp_name)
                        if isinstance(group_jdb, JDbReader):
                            for _key,_info in group_jdb.keys.item_iter(jdb_key, with_hidden=with_hidden, with_expired=with_expired):
                                yield grp_name+SEP_SYM+_key, _info

                return

            if isinstance(key, int) and not isinstance(key, bool):
                n_records = io.n_records
                row_id = (n_records + key) if key < 0 else key
                if n_records > row_id >= 0:
                    _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row_id)
                    if not skip(mdays, ttl, kflags):
                        cdate = THE_1ST_DATE + timedelta(days=cdays)
                        mdate = THE_1ST_DATE + timedelta(days=mdays)
                        yield _key, (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

                return

            if isinstance(key, float):
                sync_id = int(key)
                sync_id = (io.sync_id + sync_id) if sync_id < 0 else sync_id
                if not (sync_id >= io.sync_id or sync_id < 0):
                    row_id = 0
                    for (_key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags) in io.KEY_iter(key_fp, row_id, io.n_records):
                        if ver == sync_id and not skip(mdays, ttl, kflags):
                            cdate = THE_1ST_DATE + timedelta(days=cdays)
                            mdate = THE_1ST_DATE + timedelta(days=mdays)
                            yield _key, (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))
                        row_id += 1

                return

            if isinstance(key, (slice, dt_date, datetime, Condition)):
                yield from jdb.f_key_iter(fp, key, with_hidden=with_hidden, with_expired=with_expired)
                return

            if k_arg_cnt > 0:
                io_read_key = io.read_key
                if k_arg_cnt == 2:
                    row_id = 0
                    for (_key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags) in io.KEY_iter(key_fp, row_id, io.n_records):
                        if not skip(mdays, ttl, kflags):
                            cdate = THE_1ST_DATE + timedelta(days=cdays)
                            mdate = THE_1ST_DATE + timedelta(days=mdays)
                            val = (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))
                            if is_matched(_key, val):
                                yield _key, val
                        row_id += 1

                elif k_arg_cnt == 1:
                    for _key,row_id in io.key_table.items():
                        if io.n_records > row_id >= 0 and is_matched(_key):
                            key_fp = fp[-1]
                            _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                            if not skip(mdays, ttl, kflags):
                                cdate = THE_1ST_DATE + timedelta(days=cdays)
                                mdate = THE_1ST_DATE + timedelta(days=mdays)
                                yield _key, (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

                return

            if isinstance(key, (bytes, bytearray)): # pragma: no cover
                key = bytes(key) if isinstance(key, bytearray) else key
                try:
                    key = key.decode('utf8')
                except (UnicodeDecodeError, ValueError):
                    key = str(key)

            elif hasattr(key, '__iter__'):
                done = set()
                io_read_key = io.read_key
                for _key in key:
                    if isinstance(_key, (int, float)): # pragma: no cover
                        row_id = int(_key)
                        if row_id < 0:
                            row_id = io.n_records + row_id

                        if io.n_records > row_id >= 0:
                            key_fp = fp[-1]
                            _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row_id)
                            if not skip(mdays, ttl, kflags):
                                cdate = THE_1ST_DATE + timedelta(days=cdays)
                                mdate = THE_1ST_DATE + timedelta(days=mdays)
                                yield _key, (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

                        continue

                    _key = str(_key)
                    if _key not in done: # pragma: no cover
                        done.add(_key)
                        row_id = key_table.get(_key, -1, fp=key_fp)
                        if row_id < 0:
                            if _key.find(SEP_SYM) >= 0: # pragma: no cover
                                for kk,_info in self.item_iter(_key, with_hidden=with_hidden, with_expired=with_expired):
                                    yield kk,_info

                            continue

                        if row_id < io.n_records:
                            _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                            if not skip(mdays, ttl, kflags):
                                cdate = THE_1ST_DATE + timedelta(days=cdays)
                                mdate = THE_1ST_DATE + timedelta(days=mdays)
                                yield _key, (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

                return

            # bytes | bytearray | bool
            key = str(key)
            row_id = key_table.get(key, -1, fp=key_fp)
            if io.n_records > row_id >= 0:
                _key, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row_id)
                if not skip(mdays, ttl, kflags):
                    cdate = THE_1ST_DATE + timedelta(days=cdays)
                    mdate = THE_1ST_DATE + timedelta(days=mdays)
                    yield _key, (row_id, file_id, offset, size, vsize, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

    def items(self, with_hidden:bool=True) -> Generator[Tuple[str,tuple], None, None]:
        """
        Iterate over all keys and their metadata tuples.

        Yields:
            (str, tuple):
            
                - [0] key
                - [1] tuple

                    - [0] row_id:int
                    - [1] file_id:int
                    - [2] offset:int
                    - [3] row_size:int
                    - [4] val_size:int
                    - [5] version:int
                    - [6] cdays:int - created day index
                    - [7] mdays:int|float - last modified day index; a sub-day ttl carries the minute-of-day in the fraction
                    - [8] ttl:int|float - lifetime in days from mdays; below 1.0 it is a minute ttl (0 = no TTL)
                    - [9] kflags:int - key flags
                    - [10] modified date: str (eg. '2000-01-01')
                    - [11] created date: str  (eg. '2000-01-01')
        """
        yield from self.item_iter(with_hidden=with_hidden)

    def values(self, with_hidden:bool=True) -> Generator[tuple, None, None]:
        """
        Iterate over all metadata tuples without their keys.

        Yields:
            tuple: The metadata tuple for each key.
                
                - [0] row_id:int
                - [1] file_id:int
                - [2] offset:int
                - [3] row_size:int
                - [4] val_size:int
                - [5] version:int
                - [6] cdays:int - created day index
                - [7] mdays:int|float - last modified day index; a sub-day ttl carries the minute-of-day in the fraction
                - [8] ttl:int|float - lifetime in days from mdays; below 1.0 it is a minute ttl (0 = no TTL)
                - [9] kflags:int - key flags
                - [10] modified date: str (eg. '2000-01-01')
                - [11] created date: str  (eg. '2000-01-01')
        """
        for _key,val in self.item_iter(with_hidden=with_hidden):
            yield val

#---------------------------------------------------------------------
#---------------------------------------------------------------------
#---------------------------------------------------------------------
#---------------------------------------------------------------------
class JDbReader(JDbBase):
    """Read-only base class for JDb operations.

    Handles data retrieval, filtering, and caching logic without allowing 
    data modification. Designed for safe, concurrent read operations.
    """
    __slots__ = ('files_obj', 'lock', '_cache_limit', '_cache', 'file_lock', 'keys',
                'io', 'fsize', 'th_table', 'safe_line', 'min_safe', 'chg_keys',
                'write_hook', 'max_wsize', 'flags', '_warm_th', '_warm_err', '_notify')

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
                flags:Optional[JFlag]=None, \
                val_codec:Optional[Any]=None, \
                key_codec:Optional[Any]=None, \
                warm_up:bool=False, \
                index_cache:bool=False, **kwargs):
        """
        Initialize the JDbReader instance with specific backend storage and formatting options.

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
            api_ver (Optional[int], optional): API version to use.
                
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
                (J+U, S+U, U+U), e.g. a different encryption key per JDb instance. Must already
                be registered via ``JIoVAL_U().register(dumps, loads)``. Defaults to the
                process-wide codec set by ``register_user_val_codec()``.
            key_codec (Optional[JIoKEY_U], optional): Per-instance KEY codec for the 'U+U'
                data type. Analogous to ``val_codec`` but for the row index. Defaults to the
                process-wide codec set by ``register_user_key_codec()``.
            warm_up (bool, optional): Build the key table on a background thread as soon
                as the instance is created, so the first :meth:`open` does not pay for it.
                See :meth:`warm_up`. Defaults to ``False``.
            index_cache (bool, optional): Keep a key-table snapshot beside the KEY file
                so a later handle skips the full index scan (``<KEY>.KIX`` on disk, a
                shared buffer for :class:`JMemFiles`, a server-side sidecar over
                :class:`JNetFiles`). Costs about 25 bytes per key and only applies to
                ``key_limit='no'``/``'bt'``. See :meth:`save_index`. Defaults to ``False``.
            **kwargs: Extra arguments passed to internal components. ``min_kix_rows``
                overrides :data:`~omni_json_db.jdb_io.KIX_MIN_ROWS` for this instance,
                the record count below which ``index_cache`` neither writes nor reads
                a snapshot (lower it only in tests).
        
        Raises:
            TypeError: Raised if provided arguments are of the incorrect type.
        """
        JDbKey_obj = kwargs.pop('JDbKey_obj', None)
        min_kix_rows = kwargs.pop('min_kix_rows', None) # must pop: kwargs is forwarded to JMemFiles()

        if isinstance(KEY_file, JDbReader):
            jdb = KEY_file
            jio = jdb.io
            index_size = jio.index_size if index_size is None else index_size
            reserved_rate = jio.reserved_rate if reserved_rate is None else reserved_rate
            write_hook = jdb.write_hook if write_hook is None else write_hook
            max_wsize = jdb.max_wsize if max_wsize is None else max_wsize
            min_safe = jdb.min_safe if min_safe is None else min_safe
            flags = jdb.flags if flags is None else flags
            val_codec = jio._val_codec if val_codec is None else val_codec
            key_codec = jio._key_codec if key_codec is None else key_codec

            # override
            api_ver = jio.api_ver
            zip_type = jio._zip_type
            data_type = jio._data_type
            files_obj = jdb.files_obj.copy()

        elif isinstance(KEY_file, str):
            if not KEY_file or KEY_file.startswith('<MEM') and KEY_file[-1] == '>': # pragma: no cover
                name = KEY_file[5:-1] if KEY_file else ''
                files_obj = JMemFiles(None, name=name, **kwargs)
            elif re_match(r'^([12]?\d\d?[:.]){4}(?<=:)\d{1,5}$', KEY_file): # pragma: no cover
                server_ip, server_port = KEY_file.split(':')
                server_port = int(server_port)
                if not 65535 >= server_port > 0 or not all(255 >= int(vv) >= 0 for vv in server_ip.split('.')): # pragma: no cover
                    raise TypeError
                files_obj = JNetFiles((server_ip, server_port))
            else:
                files_obj = JDiskFiles(KEY_file)

        elif KEY_file is None or isinstance(KEY_file, bytearray):
            files_obj = JMemFiles(KEY_file, **kwargs)

        elif isinstance(KEY_file, JFilesBase):
            copy_files_obj = kwargs.get('copy_files_obj', True)
            files_obj = KEY_file.copy() if copy_files_obj else KEY_file

        else:
            raise TypeError

        if not isinstance(files_obj, JFilesBase):
            raise TypeError

        if write_hook is not None:
            if not callable(write_hook):
                raise TypeError('write_hook must be function')

            if write_hook.__code__.co_argcount != 2:
                raise TypeError('write_hook must have 2 args (key, val)')

        if max_wsize is not None:
            if not isinstance(max_wsize, int):
                raise TypeError('max_wsize must be integer')

        if min_safe is not None:
            if not isinstance(min_safe, int): # pragma: no cover
                raise TypeError('min_safe must be integer')

        self.files_obj:JFilesBase = files_obj
        self.file_lock:FileLock = FileLock(rlock=files_obj.LCK_rlock, \
                                        wlock=files_obj.LCK_wlock, \
                                        unlock=files_obj.LCK_unlock, \
                                        close=files_obj.LCK_close, \
                                        remove=files_obj.LCK_remove)
        self.lock = RLock() # solve iter issue [cannot use Lock]
        self._warm_th = self._warm_err = self._notify = None
        self.fsize = self.safe_line = 0
        self.th_table:Dict[int,dict] = {}
        self.chg_keys:Set = set()
        self._cache:Dict[str,Any] = OrderedDict()
        self._cache_limit = cache_limit
        self.keys:JDbKey = JDbKey(self) if JDbKey_obj is None else JDbKey_obj
        self.write_hook:Callable[[str,Any],bool] = write_hook
        self.flags:JFlag = F_REVERT if flags is None else JFlag(flags)
        self.max_wsize:int = 4 if max_wsize is None else max_wsize
        self.min_safe:int = 0 if min_safe is None else max(0, min_safe)
        self.io:JIo = JIo(
                files_obj=files_obj,
                data_type=data_type,
                zip_type=zip_type,
                key_limit=key_limit,
                api_ver=api_ver,
                index_size=index_size,
                min_value_size=min_value_size,
                max_file_size=max_file_size,
                reserved_rate=reserved_rate,
                val_codec=val_codec,
                key_codec=key_codec,
                index_cache=index_cache,
                min_kix_rows=min_kix_rows)

        if warm_up:
            self.warm_up(block=False, timeout=None)

    def __del__(self):
        """
        Destructor to ensure all internal file descriptors and locks are safely released upon garbage collection.
        """
        with self.lock:
            th_table = self.th_table
            if th_table: # pragma: no cover
                for _ident,thd in th_table.items():
                    fp_dict = thd.get('fp', {})
                    for fp in fp_dict.values():
                        if fp is not None:
                            fp.close()

                    fp_dict.clear()

                th_table.clear()

            self.file_lock.release()

    def __repr__(self) -> str:
        """
        Return the string representation showing core parameters of the JDbReader instance.

        Returns:
            str: Descriptive text about the DB instance state and pointers.
        """
        io = self.io
        io_str = '-' if not io.file_size <= 0 else f'{io.n_records}+{io.n_lines-io.n_records}|k:{io.file_size:,}|s:{io.sync_id}/{io.swap_id}/{io.remv_id}'
        return f'<{type(self).__name__}|{type(self.files_obj).__name__[1]}|v{io.api_ver}|{io.data_type_str}|{io.zip_type_str}|{io.key_limit_str}|{io.index_size:3d}|{io_str}|{"H" if self.write_hook else "_"}{"c" if self._cache_limit > 0 else "C" if self._cache_limit < 0 else "_"}{str(self.flags)}] at {hex(id(self))}>'

    def __len__(self) -> int:
        """
        Get the current number of active records by re-reading the KEY
        file header from storage (in-memory counters are left untouched).

        Returns:
            int: Total active record count.
        """
        with self.KEY_fopen() as key_fp:
            io = self.io
            sync_id =io.sync_id
            swap_id =io.swap_id
            remv_id =io.remv_id
            io.read_header(key_fp)
            io.sync_id = sync_id
            io.swap_id = swap_id
            io.remv_id = remv_id

            return io.n_records

    def __iter__(self) -> Generator[str, None, None]:
        """
        Iterate over the keys present in the database.

        Yields:
            str: A database key.
        """
        with self.open(read_only=True):
            yield from self.io.key_table

    def __getitem__(self, key:Set[str]) -> Union[Dict[str,Any],Any]:
        """
        Retrieve data by key or filter data dynamically.

        Args:
            key (Set[str]): The identifier or condition mapping to locate specific values.
                
                - str | int | float | bool | bytes
                    >>> val = jdb['name']

                - Condition
                    >>> user = Query()
                    >>> data = jdb[user.name == 'Alice']

                - slice | date | datetime
                    >>> data = jdb[1:10:2]
                    >>> data = jdb[-10.:]
                    >>> data = jdb[:]
                    >>> data = jdb[dt.date(2020,1,1)::r'key[0-9]']
                    >>> data = jdb[:100:r'key[0-9]']

                - function(k,v)
                    >>> data = jdb[lambda k,v: k.startswith('key')]
                    >>> data = jdb[lambda k,v: v == 10]

                - function(k)
                    >>> data = jdb[lambda k: k[0] == 'k']

                - tuple | set | list | dict
                    >>> data = jdb[1, 2, 3, 'a']
                    >>> data = jdb[(1, 2, 3, 'a')]
                    >>> data = jdb[{1, 2, 3, 'a'}]
                    >>> data = jdb[[1, 2, 3, 'a']]
                    >>> data = jdb[{1:0, 2:1, 3:2, 'a':3}]

        Returns:
            Union[Dict[str, Any], Any]: The target value, or a dictionary of matched keys and values.
                
                - dict: multiple keys with values
                - Any: target key's value        
        """
        if isinstance(key, str):
            with self.open(read_only=True) as fp:
                if key.find(SEP_SYM) >= 0:
                    if key not in self.io.key_table:
                        return {k:v for k,v in self.item_iter(key)}

                return self.f_read(fp, key, copy=True, default_val=MISSING)

        if isinstance(key, (bytes, bytearray)): # pragma: no cover
            key = bytes(key) if isinstance(key, bytearray) else key
            try:
                key = key.decode('utf8')
            except (UnicodeDecodeError, ValueError):
                key = str(key)

        elif isinstance(key, Condition):
            return {k:v for k,v in self.find_iter(key, with_value=True, with_date=False)}

        elif isinstance(key, (slice, dt_date, datetime, Pattern)) \
                or callable(key) \
                or hasattr(key, '__iter__'):

            return {k:v for k,v in self.item_iter(key)}

        # str | bytes | int | float | bool
        with self.open(read_only=True) as fp:
            return self.f_read(fp, key, copy=True, default_val=MISSING)

    def __contains__(self, keys:Union[str,Set[str],Condition]) -> bool:
        """
        Check if the current key table is a superset of the provided keys.

        Args:
            keys (str | Set[str] | Condition): A set of keys to check.

        Returns:
            bool: True if all provided keys exist in the database, False otherwise.

        Example:
            >>> jdb = JDb()
            >>> jdb['user_1', 'user_2', 'user_3'] = 0
            >>> {'user_1', 'user_2'} in jdb
            True
            >>> 'user_1' in jdb
            True
            >>> (Query().age > 999) in jdb
            False
        """
        if isinstance(keys, Condition):
            return next(self.find_iter(keys, limit=1), None) is not None

        return self.is_superset(keys)

    def __eq__(self, jdb:Union[set,dict,JDbReader,JDbKey]) -> bool:
        """
        Compare the current keys/dict with another collection or database.

        Args:
            jdb (Union[set, dict, JDbReader, JDbKey]): The target to compare against.
                
                - JDb | dict: compare KEYs and VALs
                - set: compare KEYs only

        Returns:
            bool: True if the keys are identical, False otherwise.

        Example:
            >>> jdb = JDb()
            >>> jdb['user_1', 'user_2'] = 0
            >>> jdb == {'user_1', 'user_2'}
            True    
        """
        if isinstance(jdb, JDbReader):
            if jdb is self:
                return True

            with self.open(read_only=True) as fp:
                with jdb.open(read_only=True) as ref_fp:
                    if jdb.files_obj == self.files_obj: # must after jdb.open()
                        return True

                    if jdb.io.n_records != self.io.n_records:
                        return False

                    io, fp, key_fp = self.f_get_fp(fp)
                    f_read = self.f_read
                    jdb_read = jdb.f_read
                    ref_io, ref_fp, ref_key_fp = jdb.f_get_fp(ref_fp)
                    jdb_key_table = ref_io.key_table
                    for key,row in io.sorted_key_table_items(fp=key_fp):
                        ref_row = jdb_key_table.get(key, -1, fp=ref_key_fp)
                        if ref_row < 0 or f_read(fp, key, row=row, copy=False) != jdb_read(ref_fp, key, row=ref_row, copy=False):
                            return False

        elif isinstance(jdb, JDbKey):
            jdb = jdb.jdb
            if jdb is not self:
                with self.open(read_only=True):
                    with jdb.open(read_only=True):
                        return jdb.io.key_table  == self.io.key_table

        elif isinstance(jdb, dict):
            with self.open(read_only=True) as fp:
                if self.io.n_records != len(jdb):
                    return False

                f_read = self.f_read
                io, fp, key_fp = self.f_get_fp(fp)
                for key,row in io.sorted_key_table_items(fp=key_fp):
                    if key not in jdb or f_read(fp, key, row=row, copy=False) != jdb[key]:
                        return False


        elif isinstance(jdb, set):
            with self.open(read_only=True) as fp:
                io = self.io
                if io.n_records != len(jdb):
                    return False

                io, fp, key_fp = self.f_get_fp(fp)
                key_table = io.key_table
                for key in jdb:
                    key = str(key) if not isinstance(key, str) else key
                    if key_table.get(key, -1, fp=key_fp) < 0:
                        return False

                return True

        else:
            return False

        return True

    def __sub__(self, keys:Set[str]) -> Set[str]:
        """
        Return the difference between current keys and the provided set.

        Args:
            keys (Set[str]): The keys to subtract.

        Returns:
            Set[str]: The resulting difference set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {f'user_{v+1}':v for v in range(3)}
            >>> jdb - {'user_1'}
            {'user_2', 'user_3'}
        """
        return self.difference(keys)

    def __add__(self, keys:Set[str]) -> Set[str]:
        """
        Return the union of current keys and the provided set.

        Args:
            keys (Set[str]): The keys to add.

        Returns:
            Set[str]: The resulting union set.
        
        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb + {'new_user'}
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __or__(self, keys:Set[str]) -> Set[str]:
        """
        Return the union of current keys and the provided set using the bitwise OR operator.

        Args:
            keys (Set[str]): The keys to unify.

        Returns:
            Set[str]: The union set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb | {'new_user'}
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __and__(self, keys:Set[str]) -> Set[str]:
        """
        Return the intersection of current keys and the provided set.

        Args:
            keys (Set[str]): The keys to intersect with.

        Returns:
            Set[str]: The intersection set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb & {'user_1', 'missing_user'}
            {'user_1'}
        """
        return self.intersection(keys)

    def __xor__(self, keys:Set[str]) -> Set[str]:
        """
        Return the symmetric difference between current keys and the provided set.

        Args:
            keys (Set[str]): The keys to compare.

        Returns:
            Set[str]: The symmetric difference set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb ^ {'user_1', 'new_user'}
            {'user_2', 'new_user'}
        """
        return self.non_intersection(keys)

    def __rsub__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side subtraction (difference) operation.

        Args:
            keys (Set[str]): The baseline set.

        Returns:
            Set[str]: Elements in the given set but not in the database.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'user_1', 'new_user'} - jdb
            {'new_user'}
        """
        if isinstance(keys, str):
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif hasattr(keys, '__iter__'):
            if not keys:
                return set()

            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            return keys.difference(self.io.key_table)

    def __radd__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side addition (union) operation.

        Args:
            keys (Set[str]): The set to add.

        Returns:
            Set[str]: The union set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'new_user'} + jdb
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __ror__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side bitwise OR (union) operation.

        Args:
            keys (Set[str]): The set to unify.

        Returns:
            Set[str]: The union set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'new_user'} | jdb
            {'user_1', 'user_2', 'new_user'}
        """
        return self.union(keys)

    def __rand__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side bitwise AND (intersection) operation.

        Args:
            keys (Set[str]): The set to intersect.

        Returns:
            Set[str]: The intersection set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'user_1', 'missing_user'} & jdb
            {'user_1'}
        """
        return self.intersection(keys)

    def __rxor__(self, keys:Set[str]) -> Set[str]:
        """
        Right-side bitwise XOR (symmetric difference) operation.

        Args:
            keys (Set[str]): The set to compare.

        Returns:
            Set[str]: The symmetric difference set.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> {'user_1', 'new_user'} ^ jdb
            {'user_2', 'new_user'}
        """
        return self.symmetric_difference(keys)

    def f_slice(self, fp_dict:dict, key:Union[dt_date,datetime,Condition,slice]) -> tuple:
        """Normalize a slice / date / datetime / Condition filter into row and
        version iteration bounds for :meth:`f_key_iter`.

        A ``date`` becomes a one-day range on the modified date; a
        ``datetime`` becomes a one-day range on the created date; a
        ``Condition`` becomes a full-range slice with the condition as the
        key rule. Slice ``start``/``stop`` may be ints (row ids), floats or
        strs (version bounds), or dates; a str/Condition ``step`` becomes a
        key-matching rule.

        Args:
            fp_dict (dict): The thread's open file-pointer table.
            key (Union[dt_date, datetime, Condition, slice]): The filter.

        Returns:
            tuple: ``(row_slice, max_ver, min_ver, max_date, min_date,
            key_rules, chk_new_date)`` — the row range to scan, version
            bounds, date bounds, an optional key rule, and whether the date
            bounds apply to the modified (``True``) or created (``False``)
            date.
        """
        chk_new_date = True
        if isinstance(key, datetime): # before dt_date
            key = slice(key, key+timedelta(days=1)) # created date
            chk_new_date = False

        elif isinstance(key, dt_date):
            key = slice(key, key+timedelta(days=1)) # modified date

        elif isinstance(key, Condition):
            key = slice(0, self.io.n_records, key)

        if not isinstance(key, slice):
            raise JTypeError

        io = self.io
        n_records = io.n_records
        n_lines = io.n_lines
        key_table = io.key_table
        sync_id = io.sync_id

        _start = key.start
        _stop = key.stop
        _step = key.step
        chk_ver = chk_days = False
        key_rules = None

        min_days = None # THE_1ST_DATE
        max_days = None # dt_date.today() + timedelta(days=1)
        min_ver = 0
        max_ver = sync_id
        if _step is None:
            _step = 1
        else:
            if isinstance(_step, int):
                pass

            elif isinstance(_step, float): # pragma: no cover
                _step = int(_step)

            elif isinstance(_step, str):
                key_rules = {'$re': _step}
                _step = 1
            elif isinstance(_step, Condition):
                key_rules = _step
                _step = 1
            else:
                raise JTypeError(key)

            if _step == 0:
                raise JValueError('step must not be zero')

        if _start is None:
            _start = 0
        else:
            if isinstance(_start, int):
                if _start < 0:
                    _start = max(0, n_records + _start)

                if _start >= n_records:
                    _start = n_records - 1

                _start = max(0, _start)

            elif isinstance(_start, (str, float)):
                chk_ver = True

            elif isinstance(_start, datetime): # before dt_date
                chk_days = True
                chk_new_date = False
                min_days = _start.date()

            elif isinstance(_start, dt_date):
                chk_days = True
                min_days = _start

            else:
                raise JTypeError(key)

        if _stop is None:
            if _step is None or _step > 0:
                _stop = n_records
            else:
                _stop = -1 if n_records > 0 else 0

        else:
            if isinstance(_stop, int):
                if _stop < 0:
                    _stop  = max(0, n_records + _stop)

                _stop = max(0, min(n_records, _stop))

            elif isinstance(_stop, (float, str)):
                chk_ver = True

            elif isinstance(_stop, datetime): # before dt_date
                chk_days = True
                chk_new_date = False
                max_days = _stop.date()

            elif isinstance(_stop, dt_date):
                chk_days = True
                max_days = _stop

            else:
                raise JTypeError(key)

        if chk_ver:
            _start = 0
            _stop  = n_lines

            if key.start is None:
                pass

            elif isinstance(key.start, str):
                io, fp_dict, key_fp = self.f_get_fp(fp_dict)
                _row_id = key_table.get(key.start, -1, fp=key_fp)
                if n_records > _row_id >= 0:
                    _k, _f, _o, _s, _vs, ver, _cd, _md, _tl, _kf = io.read_key(key_fp, _row_id)
                    min_ver = ver
                else:
                    min_ver = 0

            else:
                min_ver = (sync_id + int(key.start)) if key.start < 0 else int(key.start)

            if key.stop is None:
                pass

            elif isinstance(key.stop, str):
                io, fp_dict, key_fp = self.f_get_fp(fp_dict)
                _row_id = key_table.get(key.stop, -1, fp=key_fp)
                if n_records > _row_id >= 0:
                    _k, _f, _o, _s, _vs, ver, _cd, _md, _tl, _kf = io.read_key(key_fp, _row_id)
                    max_ver = ver
                else:
                    max_ver = sync_id

            else:
                max_ver = (sync_id + int(key.stop)) if key.stop < 0 else int(key.stop)


        elif chk_days:
            _start = 0
            _stop  = n_records
            _step = 1

        return slice(_start, _stop, _step), max_ver, min_ver, max_days, min_days, key_rules, chk_new_date

    def f_drop_expired(self, fp_dict:Dict[int,IO], expired_keys:List[Tuple[int,str]]) -> None:
        """Delete the records queued as expired by :meth:`f_read`, then clear the queue.

        Reads cannot delete anything themselves -- they may hold only a
        read-only handle -- so they record the row and leave it to whichever
        exit path runs next. Both :meth:`open` and :meth:`f_close` call this, so
        a record expires exactly once no matter which API opened the database.

        The queued row id is only a hint: it is re-resolved through the key
        table, because a delete earlier in the same batch may have moved the
        row. A record that has already gone is skipped.

        On a :class:`JDbReader` there is nothing to delete with, so the queue is
        simply dropped.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            expired_keys (List[Tuple[int, str]]): The queued ``(row_id, key)`` pairs.
        """
        if hasattr(self, 'f_delete'):
            has_SIGINT = self.file_lock.has_SIGINT
            files_obj = self.files_obj
            io, fp_dict, key_fp, _sync_chg = self.f_get_write_fp(fp_dict)
            expired_keys.sort(reverse=True)
            f_delete = self.f_delete
            key_table = io.key_table
            io.notify_op = 'X' # these deletes are expiries, not a caller's
            try:
                for _row_id, key in expired_keys:
                    if has_SIGINT():
                        break

                    row_id = key_table.get(key, -1, fp=key_fp)
                    if row_id >= 0:
                        try:
                            jdb = f_delete(fp_dict, key, row=row_id, read_value=False, key_flags=KF_UNLOCK)
                            if isinstance(jdb, JDbReader) and files_obj.is_group(jdb.files_obj, key): # pragma: no cover
                                jdb.remove_fast(jdb, key_flags=KF_UNLOCK)

                        except (OSError, KeyError): # pragma: no cover
                            continue
            finally:
                io.notify_op = None

        expired_keys.clear()

    def warm_up(self, block:bool=False, timeout:Optional[float]=None) -> Optional[Thread]:
        """Build the key table on a background thread so the first :meth:`open` does not pay for it.

        The warm-up is a plain read-only :meth:`open`, so the table, the file lock
        and the per-thread file pointers behave exactly as they do today. A
        concurrent :meth:`open` simply blocks on :attr:`lock` until the warm-up
        finishes, so a query can never see a half-filled table.

        This hides latency, it does not remove it: ``load_keys()`` is GIL-bound,
        so the caller only wins while it is waiting on I/O of its own. Tables that
        load lazily (``key_limit='l0'``-``'l5'`` / ``+ve``) have nothing to warm
        and return ``None`` without starting a thread.

        Calling this from inside an open block returns ``None``: the table is
        already loaded, and a ``block=True`` warm-up would deadlock on
        :attr:`lock`, which the caller still holds.

        Args:
            block (bool, optional): Join the thread before returning. Defaults to False.
            timeout (Optional[float], optional): Seconds to wait when ``block``. Defaults to None.

        Returns:
            Optional[Thread]: The warm-up thread, or ``None`` when there is nothing to warm.

        Example:
            >>> db = JDb('data/app.KEY', key_limit='no')
            >>> th = db.warm_up()               # overlap the load with app start-up
            >>> with db.open(read_only=True):   # blocks only for the remainder
            ...     pass
            >>> db = JDb('data/app.KEY', key_limit='no', warm_up=True) # same, at construction
        """
        th = self._warm_th
        if th is not None and th.is_alive(): # pragma: no cover
            if block:
                th.join(timeout)

            return th

        if not isinstance(self.io.key_table, DictKeyTable) or get_ident() in self.th_table:
            return None

        def _warm_run():
            try:
                with self.open(read_only=True):
                    key_table = self.io.key_table
                    for _key in key_table:
                        pass

            except Exception as e: # pragma: no cover
                self._warm_err = e

        self._warm_err = None
        th = self._warm_th = Thread(target=_warm_run, name='jdb-warm', daemon=True)
        th.start()
        if block:
            th.join(timeout)

        return th

    def save_index(self, force:bool=True) -> bool:
        """Write the key-table snapshot now.

        The database writes the snapshot on its own when a close leaves the
        sidecar far enough behind, so this is only for taking control of the
        timing -- typically right after a bulk import.

        Args:
            force (bool, optional): Rewrite even when the sidecar is nearly current. Defaults to True.

        Returns:
            bool: ``True`` when a snapshot was written. ``False`` when ``index_cache``
            is off, the backend refused to store one, the table is not a
            ``DictKeyTable``, or the database holds fewer than :attr:`JIo.min_kix_rows`
            records (16,384 by default).

        Example:
            >>> db = JDb('data/app.KEY', key_limit='no', index_cache=True)
            >>> db.insert(rows)
            >>> db.save_index()
        """
        with self.open(read_only=True):
            return self.io.save_kix(force=force)

    def f_open(self, read_only:bool=True) -> Dict[int,IO]:
        """Manually acquire the file lock and open the KEY file for the current thread.

        This is the non-context-manager counterpart of :meth:`open`; every
        ``f_open()`` call must be paired with a matching :meth:`f_close`.
        Re-entrant calls from the same thread are counted and only the last
        :meth:`f_close` actually closes the files. The key table is reloaded
        from disk if it is out of date.

        Args:
            read_only (bool, optional): If ``True``, acquire a shared read lock;
                otherwise acquire an exclusive write lock. Defaults to ``True``.

        Returns:
            Dict[int, IO]: The thread's file-pointer table. Index ``-1`` maps to
            the KEY file pointer; VAL file pointers are added on demand.
        """
        with self.lock:
            file_lock = self.file_lock
            ident = file_lock.acquire(read_only=read_only) # raise RuntimeError if fail
            key_fp = None
            chg_keys = self.chg_keys
            _cache = self._cache
            files_obj = self.files_obj
            th_table = self.th_table
            io = self.io
            th_table.setdefault(ident, {'cnt':0, 'fp':{-1:None}, 'expired':[]})
            thd = th_table[ident]
            fp_dict = thd['fp']
            try:
                try:
                    if file_lock.get_count(ident) > 1: # pragma: no cover
                        if not read_only:
                            for _id in list(fp_dict):
                                fp = fp_dict[_id]
                                if fp is not None and not fp.writable():
                                    fp.close()
                                    fp_dict.pop(_id, None)

                        key_fp = fp_dict.get(-1, None)
                        thd['cnt'] += 1
                        return fp_dict

                    data_type = io._data_type
                    if read_only:
                        io.update_days()
                        if data_type != 0 and io.is_updated():
                            if files_obj.KEY_size() == io.file_size:
                                self.safe_line = io.n_records
                                chg_keys.clear()
                                thd['cnt'] += 1
                                return fp_dict

                        is_latest = False # pragma: no cover
                    else:
                        io.update_days()
                        is_latest = data_type != 0 and files_obj.KEY_size() == io.file_size

                    key_fp = fp_dict.get(-1, None)
                    if key_fp is not None: # pragma: no cover
                        key_fp.seek(0)
                    else:
                        key_fp = fp_dict[-1] = files_obj.KEY_open('rb+', buffering=KEY_FILE_BUF_SIZE)

                    io.read_header(key_fp)
                    if not io.is_updated() or not is_latest:
                        io.load_keys(key_fp, force=data_type==0)
                        _cache.clear()
                        self.fsize = io.file_size

                except FileNotFoundError:
                    if key_fp is not None:
                        key_fp.close()

                    io, key_fp = self._init_KEY()
                    fp_dict[-1] = key_fp

                self.safe_line = self.io.n_records
                chg_keys.clear()
                thd['cnt'] += 1
                return fp_dict

            except: # pragma: no cover
                io = self.io
                _cache.clear()
                chg_keys.clear()
                self.fsize = io.file_size = 0

                for fp in fp_dict.values():
                    if fp is not None:
                        fp.close()

                file_lock.release()
                fp_dict.clear()
                raise

        return None

    def f_close(self):
        """Release one :meth:`f_open` acquisition for the current thread.

        In write mode, the KEY file header is flushed to disk. When the
        thread's last nested acquisition is released, all of its file
        pointers are closed (with an ``fsync`` first when ``JFlag.FSYNC``
        is set and data was modified) and the file lock is released.
        """
        with self.lock:
            ident = get_ident()
            chg_keys = self.chg_keys
            _cache = self._cache
            file_lock = self.file_lock
            files_obj = self.files_obj
            th_table = self.th_table
            thd = th_table.get(ident, None)
            if thd is None: # pragma: no cover
                return # f_close() without a matching f_open()

            fp_dict = thd['fp']
            if not fp_dict: # pragma: no cover
                th_table.pop(ident, None)
                return

            try:
                expired_keys = thd['expired']
                if expired_keys:
                    self.f_drop_expired(fp_dict, expired_keys)

                io = self.io
                if not io.is_updated():
                    if file_lock.mode == 'w':
                        key_fp = fp_dict.get(-1, None)
                        if key_fp is None: # pragma: no cover
                            try:
                                fp_dict[-1] = key_fp = files_obj.KEY_open('rb+', buffering=KEY_FILE_BUF_SIZE)

                            except FileNotFoundError:
                                io, key_fp = self._init_KEY()
                                fp_dict[-1] = key_fp
                        else:
                            key_fp.seek(0)

                        if _cache: # pragma: no cover
                            if not io.key_table:
                                _cache.clear()
                            else:
                                for kk in set(_cache).difference(io.key_table):
                                    _cache.pop(kk, 0)

                        self.fsize = io.write_header(key_fp)

                    # read mode
                    elif io.file_size == 0 or io.n_records != len(io.key_table): # pragma: no cover
                        _cache.clear()
                        io.key_table.clear()
                        io.file_table.clear()
                        self.fsize = io.n_records = io.n_lines = io._n_records = io._n_lines = io.file_size = 0

            finally:
                thd['cnt'] = cnt = thd['cnt'] - 1
                if cnt <= 0:
                    flags = self.flags
                    if self._notify is not None:
                        # self.io, not io
                        self._notify.collect(self.io, fp_dict.get(-1, None))

                    chg_keys.clear()
                    is_dirty = file_lock.mode == 'w'
                    for fp in fp_dict.values():
                        if fp is not None:
                            if is_dirty and F_FSYNC & flags: # pragma: no cover
                                fp.flush()  # fsync() cannot see what is still buffered
                                files_obj.fsync(fp.fileno())
                            fp.close()

                    fp_dict.clear()
                    if self.io._index_cache: # pragma: no cover
                        self.io.save_kix()
                    th_table.pop(ident, 0)

                file_lock.release()

    @contextmanager
    def open(self, read_only:bool=True, no_raise:bool=False) -> Generator[Dict[int,IO], None, None]:
        """Context manager giving thread-safe read/write access to the
        database files. Nested calls from the same thread are counted; files
        are closed and the lock released when the outermost call exits.

        Only the outermost call reads its arguments. A nested call reuses the
        session the outer one opened, so its ``read_only`` and ``no_raise`` are
        ignored -- except that a nested ``read_only=False`` reopens the file
        pointers in write mode.

        Args:
            read_only (bool, optional): Request a shared read lock instead of
                an exclusive write lock. Defaults to ``True``.
            no_raise (bool, optional): If ``True``, errors are suppressed and,
                on an unexpected error, the KEY file is re-initialized
                (all records discarded) instead of raising.
                Defaults to ``False``.

        Yields:
            Dict[int, IO]: The thread's file-pointer table. Index ``-1`` maps
            to the KEY file pointer; VAL file pointers are added on demand.
        """
        if not self.lock.acquire(): # 70% faster vs with self.lock
            raise RuntimeError

        try:
            file_lock = self.file_lock
            ident = file_lock.acquire(read_only=read_only) # raise RuntimeError if fail
            fsize = sync_id = -1
            key_fp = None
            is_error = False
            chg_keys = self.chg_keys
            _cache = self._cache
            files_obj = self.files_obj
            th_table = self.th_table
            th_table.setdefault(ident, {'cnt':0, 'fp':{-1:None}, 'expired':[]})
            thd = th_table[ident]
            fp_dict = thd['fp']
            io = self.io
            try:
                thd['cnt'] += 1
                try:
                    if file_lock.get_count(ident) > 1:
                        if not read_only:
                            for _id in list(fp_dict):
                                fp = fp_dict[_id]
                                if fp is not None and not fp.writable():
                                    fp.close()
                                    fp_dict.pop(_id, None)

                        key_fp = fp_dict.get(-1, None)
                        sync_id = io.sync_id
                        fsize = io.file_size
                        yield fp_dict
                        return

                    data_type = io._data_type
                    if read_only:
                        if data_type != 0 and io.is_updated():
                            if files_obj.KEY_size() == io.file_size:
                                self.safe_line = io.n_records
                                chg_keys.clear()
                                sync_id = io.sync_id
                                fsize = io.file_size
                                yield fp_dict
                                return

                        is_latest = False
                    else:
                        io.update_days()
                        is_latest = data_type != 0 and files_obj.KEY_size() == io.file_size

                    key_fp = fp_dict.get(-1, None)
                    if key_fp is not None: # pragma: no cover
                        key_fp.seek(0)
                    else:
                        key_fp = fp_dict[-1] = files_obj.KEY_open('rb+', buffering=KEY_FILE_BUF_SIZE)

                    io.read_header(key_fp)
                    if not io.is_updated() or not is_latest:
                        io.load_keys(key_fp, force=data_type==0)
                        _cache.clear()
                        self.fsize = io.file_size

                except FileNotFoundError:
                    if key_fp is not None:
                        key_fp.close()

                    io, key_fp = self._init_KEY()
                    fp_dict[-1] = key_fp

                self.safe_line = io.n_records
                chg_keys.clear()
                sync_id = io.sync_id
                fsize = io.file_size
                if self._notify is not None:
                    self._notify.check_foreign(sync_id)

                yield fp_dict

            except AttributeError as e: # pragma: no cover
                if not no_raise:
                    raise AttributeError(*e.args) from e

            except (JKeyError, JValueError, JTypeError): # pragma: no cover
                if not no_raise:
                    raise

            except JError as e: # pragma: no cover
                if not no_raise:
                    raise RuntimeError from e

            except Exception as e:
                is_error = True
                io = self.io
                if file_lock.mode == 'w':
                    try:
                        key_fp = fp_dict.pop(-1, None)
                        if key_fp is not None:
                            if io.file_size > 0 and io.n_lines > 0: # pragma: no cover
                                self.fsize = io.write_header(key_fp)
                            key_fp.close()

                    except Exception as e1: # pragma: no cover
                        print(e, e1)

                if no_raise or sync_id != io.sync_id or fsize != io.file_size:
                    io.key_table.clear()
                    io.file_table.clear()
                    _cache.clear()
                    chg_keys.clear()
                    self.fsize = io.n_records = io.n_lines = io._n_records = io._n_lines = io.file_size = 0

                for fp in fp_dict.values():
                    if fp is not None:
                        fp.close()

                fp_dict.clear()
                if no_raise:
                    is_error = False
                    print(Style(f'\n{id(self):x}|{hex(id(io))[-5:-1]}|{io.sync_id%10000}|{io._key_limit}|Exception:{e}: try to reset KEY header', yellow=1))
                    io, key_fp = self._init_KEY()
                    fp_dict[-1] = key_fp
                    chg_keys.clear()
                    self.safe_line = io.n_records
                    sync_id = io.sync_id
                    fsize = io.file_size
                    yield fp_dict

                else:
                    raise

            finally:
                try:
                    expired_keys = thd['expired']
                    if expired_keys:
                        self.f_drop_expired(fp_dict, expired_keys)

                    io = self.io
                    if not io.is_updated():
                        if file_lock.mode == 'w':
                            if not is_error:
                                key_fp = fp_dict.get(-1, None)
                                if key_fp is None: # pragma: no cover
                                    fp_dict[-1] = key_fp = files_obj.KEY_open('ab+', buffering=KEY_FILE_BUF_SIZE)

                                if _cache and io.remv_id != io._remv_id:
                                    for kk in set(_cache).difference(io.key_table):
                                        _cache.pop(kk, 0)

                                self.fsize = io.write_header(key_fp)

                        elif files_obj.KEY_size() != io.file_size: # read mode
                            _cache.clear()
                            io.key_table.clear()
                            io.file_table.clear()
                            self.fsize = io.n_records = io.n_lines = io._n_records = io._n_lines = io.file_size = 0

                finally:
                    thd['cnt'] = cnt = thd['cnt'] - 1
                    if cnt <= 0:
                        flags = self.flags
                        if self._notify is not None:
                            self._notify.collect(io, fp_dict.get(-1, None))

                        chg_keys.clear()
                        is_dirty = file_lock.mode == 'w' and (fsize != io.file_size or sync_id != io.sync_id)
                        for fp in fp_dict.values():
                            if fp is not None:
                                if is_dirty and F_FSYNC & flags:
                                    fp.flush()  # fsync() cannot see what is still buffered
                                    files_obj.fsync(fp.fileno())
                                fp.close()

                        fp_dict.clear()
                        if io._index_cache:
                            io.save_kix()
                        th_table.pop(ident, 0)

                    file_lock.release()

        finally:
            self.lock.release()

    def add_notify(self, key:Selector='*', ops:str=DEFAULT_OPS, limit:int=RING_LIMIT) -> int:
        """Subscribe to changes and start recording them.

        Nothing is delivered until the caller asks: :meth:`get_notify` returns
        what this subscription has not seen yet. No thread is started, no
        callback is registered, and the recorder is switched off again when the
        last subscription is removed.

        On a read-only :class:`JDbReader` this is a *resync feed*: the handle
        writes nothing, so it never produces ``C``/``U``/``D``/``X``/``R``/``M``
        of its own -- what it reports is ``Z``, once per change another handle or
        another process made. Which keys those were is not recoverable from
        outside the writer (a delete leaves no live row, and the row it parks can
        be handed to the very next write), so the honest answer is "re-read what
        you care about". Subscribe on the :class:`JDb` that does the writing to
        get per-key events.

        Args:
            key (Selector, optional): ``'*'`` for every key, an exact key, a
                glob (``'user:*'``), a compiled regular expression, or any
                callable taking the key. Defaults to ``'*'``.
            ops (str, optional): Which opcodes to deliver, any of
                :data:`~omni_json_db.jdb_notify.ALL_OPS`. ``'Z'`` (resync) is
                always delivered whether it is listed or not, and a rename is
                delivered as its delete/create pair when ``'R'`` is not listed.
                Defaults to ``'CUDXRM'``.
            limit (int, optional): Events the ring holds for the slowest
                subscription before the oldest are dropped and the consumer
                that fell behind is handed a resync instead. Read once, when
                the first subscription is created. Defaults to 65536.

        Returns:
            int: The subscription token, for :meth:`get_notify`,
            :meth:`set_notify` and :meth:`del_notify`.

        Raises:
            JValueError: If ``ops`` holds a letter that is not an opcode.
            TypeError: If ``key`` is not a string, a compiled regular expression
                or a callable. Nothing is armed when it is refused.

        Note:
            The baseline for foreign changes is taken here, from the KEY header.
            Subscribing before the database file exists therefore leaves no
            baseline to compare against, and the first access that finds a file
            becomes the baseline instead -- nothing was cached by then, so there
            is nothing a resync could invalidate.

        Example:
            >>> tok = jdb.add_notify('user:*', ops='CUD')
            >>> jdb['user:42'] = {'name': 'ada'}
            >>> jdb.get_notify(tok)
            [JEvent(key='user:42', op='C', ver=1, old_key='', flags=0)]
        """
        ops = ''.join(dict.fromkeys(str(ops).upper()))
        bad = set(ops).difference(ALL_OPS)
        if bad:
            raise JValueError(f'invalid notify ops: {"".join(sorted(bad))} (allowed: {ALL_OPS})')

        compile_match(key)              # reject a bad selector before anything is armed
        with self.lock:
            notify = self._notify
            if notify is None:
                notify = self._notify = JNotify(limit)

            token = notify.add(key, ops)
            io = self.io
            if io.notify_sink is None:
                io.notify_sink = {}

            io.notify_want = notify.wanted()
            self._notify_peek(notify)   # baseline now, so the next foreign write is seen
            return token

    def _notify_peek(self, notify:JNotify) -> None:
        """Read the 128-byte KEY header and queue a resync if somebody else moved it.

        The read takes no lock: it is a hint, and a torn header costs at most
        one extra resync. The authoritative comparison happens at the next
        :meth:`open` entry.

        Args:
            notify (JNotify): This handle's event ring.
        """
        key_fp = None
        try:
            key_fp = self.files_obj.KEY_open('rb', buffering=0)
            head = key_fp.read(HEADER_SIZE)
            if len(head) >= HEADER_SIZE:
                notify.check_foreign(self.io.HEAD_loads(head)[0])

        except (OSError, ValueError, IndexError, TypeError): # pragma: no cover
            pass                        # no file yet, or a header we cannot read: nothing to report

        finally:
            if key_fp is not None:
                key_fp.close()

    def get_notify(self, \
            token:Optional[int]=None, \
            peek:bool=False, \
            limit:Optional[int]=None, \
            sync:bool=True) -> List[JEvent]:
        """Collect the changes a subscription has not seen yet.

        Events become visible when the outermost :meth:`open` block that
        produced them exits, so a write made inside a still-open block is
        reported after the block, not during it. A change another handle made is
        noticed either here (``sync=True`` peeks the KEY header) or at this
        handle's next :meth:`open`, whichever comes first, and arrives as ``Z``.

        Args:
            token (Optional[int], optional): The subscription to drain.
                ``None`` drains every subscription, merged and de-duplicated.
                Defaults to None.
            peek (bool, optional): Return the events without advancing the
                cursor, so the next call sees them again. Defaults to False.
            limit (Optional[int], optional): Stop after this many ring entries.
                Defaults to None.
            sync (bool, optional): Peek at the KEY header first, so a change
                another process made while this handle was idle is reported as
                a resync. Costs one 128-byte read. Pass ``False`` for a
                single-process database, or when polling hard. Defaults to True.

        Returns:
            List[JEvent]: Matching events, oldest first. A leading
            ``op='Z'`` event means the key space changed wholesale (``clear``,
            ``recycle``, an index rebuild) or the ring dropped events this
            subscription had not read: re-read what matters instead of
            replaying. An unknown token returns ``[]``.

        Example:
            >>> tok = jdb.add_notify('*')
            >>> jdb['a'] = 1
            >>> del jdb['a']
            >>> [(e.key, e.op) for e in jdb.get_notify(tok)]
            [('a', 'D')]
        """
        with self.lock:
            notify = self._notify
            if notify is None:
                return []

            if sync:
                self._notify_peek(notify)

            return notify.drain(token, peek, limit)

    def set_notify(self, token:int, \
            key:Optional[Selector]=None, \
            ops:Optional[str]=None) -> bool:
        """Retarget a subscription without losing its place in the stream.

        Args:
            token (int): The subscription to change.
            key (Optional[Selector], optional): New selector, ``None`` keeps
                the current one. Defaults to None.
            ops (Optional[str], optional): New opcode filter, ``None`` keeps
                the current one. Defaults to None.

        Returns:
            bool: True if the subscription existed.

        Raises:
            JValueError: If ``ops`` holds a letter that is not an opcode.

        Note:
            A key no subscription matches is never recorded in the first place,
            which is what keeps an exact-key subscription free on a bulk load.
            *Widening* a selector therefore reaches new events only: changes
            that happened while nothing wanted them were never buffered.
            Narrowing takes effect on unread events as well.

        Example:
            >>> jdb.set_notify(tok, key='user:4*', ops='CUD')
            True
        """
        if ops is not None:
            ops = ''.join(dict.fromkeys(str(ops).upper()))
            bad = set(ops).difference(ALL_OPS)
            if bad:
                raise JValueError(f'invalid notify ops: {"".join(sorted(bad))} (allowed: {ALL_OPS})')

        with self.lock:
            notify = self._notify
            if notify is None or not notify.set(token, key, ops):
                return False

            self.io.notify_want = notify.wanted()
            return True

    def del_notify(self, token:Optional[int]=None, key:Optional[Selector]=None) -> int:
        """Remove subscriptions; recording stops when the last one goes.

        Args:
            token (Optional[int], optional): Remove just this one.
            key (Optional[Selector], optional): Remove every subscription
                registered with an equal selector.

        Returns:
            int: How many subscriptions were removed. Passing neither argument
            removes them all.

        Example:
            >>> jdb.del_notify(tok)
            1
            >>> jdb.del_notify()        # whatever is left
            0
        """
        with self.lock:
            notify = self._notify
            if notify is None:
                return 0

            gone = notify.remove(token, key)
            io = self.io
            if notify:
                io.notify_want = notify.wanted()
            else:
                self._notify = None
                io.notify_sink = io.notify_want = None

            return gone

    def notify_stats(self) -> Dict[str,int]:
        """Report how much the notification ring is holding.

        Returns:
            Dict[str, int]: ``subs`` (live subscriptions), ``buffered`` (events
            retained for the slowest one), ``base`` (absolute index of the
            oldest retained event) and ``lost`` (events the ring cap dropped).
            All zero when notification is off.

        Example:
            >>> jdb.notify_stats()['subs']
            1
        """
        with self.lock:
            notify = self._notify
            return {'subs': 0, 'buffered': 0, 'base': 0, 'lost': 0} if notify is None else notify.stats()


    @contextmanager
    def KEY_fopen(self, read_only:bool=True) -> Generator[IO, None, None]:
        """
        Context manager that locks the database and opens the raw KEY file,
        creating a fresh one when it does not exist. Unlike :meth:`open`, it
        does not load the key table.

        Args:
            read_only (bool, optional): Acquire a shared read lock instead of
                an exclusive write lock. Defaults to ``True``.

        Yields:
            IO: The open KEY file pointer.
        """
        if not self.lock.acquire():
            raise RuntimeError

        try:
            file_lock = self.file_lock
            file_lock.acquire(read_only=read_only) # raise RuntimeError if fail
            key_fp = None
            files_obj = self.files_obj
            try:
                key_fp = files_obj.KEY_open('rb+', buffering=KEY_FILE_BUF_SIZE)
                yield key_fp

            except FileNotFoundError:
                _io, key_fp = self._init_KEY()
                yield key_fp

            finally:
                if key_fp is not None:
                    key_fp.close()

                file_lock.release()

        finally:
            self.lock.release()

    @property
    def groups(self) -> Dict[str,Optional[JDbReader]]:
        """Dict[str, Optional[JDbReader]]: Deprecated alias of ``self.io.groups``.

        Child databases used to live in two registries: ``io.groups`` for the ones
        stored inside this database's own group namespace, and ``groups`` for
        foreign ones held only as a live reference. :attr:`JKeyFlag.GROUP` marks every
        group in its KEY row and :meth:`JFilesBase.link_group` makes a foreign
        group's storage resolvable as ``add_group(name)``, so the split is no
        longer needed and both live in ``io.groups``. Prefer ``io.groups``.
        """
        return self.io.groups

    @property
    def dir_name(self) -> str:
        """Get the parent directory path of the primary DB file.

        Returns:
            str: Directory path.
        """
        return self.files_obj.get_folder()

    @property
    def file_name(self) -> str:
        """Get the file name of the primary DB KEY file.

        Returns:
            str: File name.
        """
        return self.files_obj.get_name()

    @property
    def path(self) -> str:
        """
        Get the full system path to the primary DB file.

        Returns:
            str: Absolute or relative file path.
        """
        return self.files_obj.get_path()

    @property
    def key_table(self) -> Dict[str,int]:
        """
        Access the in-memory key table mapping each key to its row id in the
        KEY file (``-1`` for missing keys on tables with a default).

        Returns:
            Dict[str, int]: ``{key: row_id}``.
        """
        return self.io.key_table

    @property
    def file_table(self) -> Dict[int,int]:
        """Get the VAL data file usage table.

        Returns:
            Dict[int, int]: ``{val_file_id: used_bytes}``.
        """
        return self.io.file_table

    @property
    def n_records(self) -> int:
        """Get the count of valid active records currently indexed.

        Returns:
            int: The total number of active keys.
        """
        return self.io.n_records

    @property
    def n_lines(self) -> int:
        """Get the total number of rows in the KEY file, including
        dead/history rows kept for revert support.

        Returns:
            int: Total row count (active + dead).
        """
        return self.io.n_lines

    @property
    def index_size(self) -> int:
        """Get the fixed byte size of one KEY file index row.

        Returns:
            int: Bytes per index row.
        """
        return self.io.index_size

    @property
    def reserved_rate(self) -> float:
        """Get the extra space ratio reserved when writing a value row, so the
        row can grow in place without relocation (e.g. ``0.2`` reserves 20%).

        Returns:
            float: Reserved expansion ratio.
        """
        return self.io.reserved_rate

    @property
    def min_value_size(self) -> int:
        """Get the minimum number of bytes allocated for a stored value row.

        Returns:
            int: Minimum value row size in bytes.
        """
        return self.io.min_value_size

    @property
    def sync_id(self) -> int:
        """Get the write-session counter. It is incremented once per write
        transaction, and each record stores the ``sync_id`` of the session
        that last modified it (its version).

        Returns:
            int: Current write-session counter.
        """
        return self.io.sync_id

    @property
    def swap_id(self) -> int:
        """Get the compaction counter. It is incremented whenever the KEY file
        is rearranged (rows swapped/compacted), letting readers detect that
        row positions may have changed.

        Returns:
            int: Current compaction counter.
        """
        return self.io.swap_id

    @property
    def remv_id(self) -> int:
        """Get the deletion counter, incremented whenever records are deleted.

        Returns:
            int: Current deletion counter.
        """
        return self.io.remv_id

    @property
    def api_ver(self) -> int:
        """Get the on-disk format version of the database file.

        Returns:
            int: File format (API) version.
        """
        return self.io.api_ver

    @property
    def data_type(self) -> str:
        """Get the serialization format code as ``'<KEY>+<VAL>'``
        (e.g. ``'J+S'`` = JSON keys + msgpack values).

        Returns:
            str: Serialization format code.
        """
        return self.io.data_type_str

    @property
    def zip_type(self) -> str:
        """Get the value compression code (e.g. ``'no'``, ``'gz'``, ``'zs'``).

        Returns:
            str: Compression algorithm code.
        """
        return self.io.zip_type_str

    @property
    def key_limit(self) -> str:
        """Get the key-table implementation code (e.g. ``'no'`` = plain dict,
        ``'bt'`` = B-tree, ``'l0'``-``'l5'`` = lite table, integer = partial table).

        Returns:
            str: Key-table type code.
        """
        return self.io.key_limit_str

    @key_limit.setter
    def key_limit(self, value:Union[int,str]):
        """Switch the key-table implementation (thread-safe).

        Args:
            value (Union[int, str]): New key-table type — a code string
                (``'no'``, ``'bt'``, ``'l0'``-``'l5'``) or an integer size
                for a partial key table.
        """
        with self.lock:
            self.io.key_limit = value

    @property
    def cache_limit(self) -> int:
        """
        Get the maximum number of items allowed in the read cache.

        Returns:
            int: The cache limit (0 implies off, -1 implies unlimited).
        """
        return self._cache_limit

    @cache_limit.setter
    def cache_limit(self, value:int):
        """
        Set the maximum read cache limit, flushing the cache if the limit is reduced.

        Args:
            value (int): The new cache limit.
        """
        with self.lock:
            old_value = self._cache_limit
            if value < 0:
                self._cache_limit = -1
            elif value > 0:
                if value < old_value: # pragma: no cover
                    self._cache.clear()
                self._cache_limit = value
            else:  #value == 0
                self._cache.clear()
                self._cache_limit = value

    def len_(self) -> int:
        """Read the active record count directly from the KEY file header,
        without acquiring locks or loading the key table. Returns ``0`` when
        the KEY file does not exist.

        Returns:
            int: Active record count, or ``0`` if the file is missing.
        """
        key_fp = None
        try:
            key_fp = self.files_obj.KEY_open('rb', buffering=KEY_FILE_BUF_SIZE)
            io = self.io.read_header(key_fp)
            return io.n_records

        except FileNotFoundError: # pragma: no cover
            pass

        finally:
            if key_fp is not None:
                key_fp.close()

        return 0

    def create_jdb(self, KEY_file:Union[str,bytearray,JFilesBase,JDbReader,None], \
            ref:Optional[JDbReader]=None) -> JDbReader: # pragma: no cover
        """Create a new instance that reuses this database's configuration
        (data_type, zip_type, key_limit, cache_limit, sizes, etc.) but points
        at a different storage target.

        Args:
            KEY_file (Union[str, bytearray, JFilesBase, JDbReader, None]): Target
                file path, memory buffer, files object, or source database —
                same forms accepted by :meth:`__init__`.
            ref (Optional[JDbReader], optional): Records to seed the new instance
                with. **Ignored here**: a reader cannot write, so only
                :meth:`JDb.create_jdb` acts on it. Defaults to None.

        Returns:
            JDbReader: The new instance.
        """
        _ref = ref
        jio = self.io
        return JDbReader(KEY_file=KEY_file,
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
                    min_safe=self.min_safe,
                    flags=self.flags,
                    val_codec=jio._val_codec,
                    key_codec=jio._key_codec,
                    copy_files_obj=False)

    def can_lock(self) -> bool:
        """Check whether file locking works on the underlying storage
        (some filesystems, e.g. certain network mounts, do not support it).

        Returns:
            bool: ``True`` if file locks can be acquired, ``False`` otherwise.
        """
        if not self.lock.acquire():
            return False

        try:
            return self.file_lock.can_lock()

        except: # pragma: no cover
            return False

        finally:
            self.lock.release()

    def non_joint(self, keys:Set[str]) -> Set[str]:
        """Return the keys from the provided collection that do NOT exist in
        this database.

        Note: this is the reverse of :meth:`difference` — ``non_joint(x)`` is
        ``x - db.keys`` while ``difference(x)`` is ``db.keys - x``.

        Args:
            keys (Set[str]): Keys to check. May also be another
                :class:`JDbReader`/:class:`JDbKey`, a string, or any iterable.

        Returns:
            Set[str]: Keys from ``keys`` that are not present in the database.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.non_joint({'user_1', 'new_user'})
            {'new_user'}
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            if jdb is self:
                return set()

            with self.open(read_only=True):
                with jdb.open(read_only=True):
                    if jdb.files_obj == self.files_obj:
                        return set()

                    keys = set(jdb.io.key_table)
                    if keys:
                        for key in self.io.key_table:
                            if key in keys:
                                keys.remove(key)
                                if not keys:
                                    return keys

                    return keys

        elif hasattr(keys, '__iter__'):
            keys = {key if isinstance(key, str) else str(key) for key in keys}
        else: # pragma: no cover
            keys = {str(keys)}

        if keys:
            with self.open(read_only=True):
                for key in self.io.key_table:
                    if key not in keys: continue
                    keys.remove(key)
                    if not keys:
                        return keys

        return keys

    def joint(self, keys:Set[str]) -> Set[str]:
        """Alias for :meth:`intersection` — keys present in both the database
        and the provided collection.

        Args:
            keys (Set[str]): Keys to intersect with.

        Returns:
            Set[str]: The common keys.
        """
        return self.intersection(keys)

    def union(self, keys:Set[str]) -> Set[str]:
        """Return all database keys combined with the provided collection.

        Args:
            keys (Set[str]): Keys to add. May also be another
                :class:`JDbReader`/:class:`JDbKey`, a string, or any iterable.

        Returns:
            Set[str]: The union of the database keys and ``keys``.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.union({'new_user'})
            {'user_1', 'user_2', 'new_user'}
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            with self.open(read_only=True):
                key_table = set(self.io.key_table)
                if jdb is self or jdb.files_obj == self.files_obj:
                    return key_table

                with jdb.open(read_only=True):
                    return key_table.union(jdb.io.key_table)

        elif hasattr(keys, '__iter__'):
            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            key_table = set(self.io.key_table)
            if not keys:
                return key_table

            return keys.union(key_table)

    def intersection(self, keys:Set[str]) -> Set[str]:
        """Return the keys present in both the database and the provided
        collection.

        Args:
            keys (Set[str]): Keys to intersect with. May also be another
                :class:`JDbReader`/:class:`JDbKey`, a string, or any iterable.

        Returns:
            Set[str]: The common keys.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.intersection({'user_1', 'missing'})
            {'user_1'}
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            with self.open(read_only=True):
                key_table = set(self.io.key_table)
                if jdb is self or not key_table or jdb.files_obj == self.files_obj:
                    return key_table

                with jdb.open(read_only=True):
                    return key_table.intersection(jdb.io.key_table)

        elif hasattr(keys, '__iter__'):
            if not keys:
                return set()

            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            key_table = set(self.io.key_table)
            if not keys or not key_table:
                return set()

            return keys.intersection(key_table)

    def non_intersection(self, keys:Set[str]) -> Set[str]:
        """Return the symmetric difference — keys that exist in either the
        database or the provided collection, but not in both.

        Args:
            keys (Set[str]): Keys to compare. May also be another
                :class:`JDbReader`/:class:`JDbKey`, a string, or any iterable.

        Returns:
            Set[str]: Keys unique to one side.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.non_intersection({'user_1', 'new_user'})
            {'user_2', 'new_user'}
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            with self.open(read_only=True):
                if jdb is self or jdb.files_obj == self.files_obj:
                    return set()

                key_table = set(self.io.key_table)
                with jdb.open(read_only=True):
                    return key_table.symmetric_difference(jdb.io.key_table)

        elif hasattr(keys, '__iter__'): # pragma: no cover
            if not keys:
                with self.open(read_only=True):
                    return set(self.io.key_table)

            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            return keys.symmetric_difference(self.key_table)

    def symmetric_difference(self, keys:Set[str]) -> Set[str]:
        """Alias for :meth:`non_intersection` (matches the :class:`set` API name).

        Args:
            keys (Set[str]): Keys to compare.

        Returns:
            Set[str]: The symmetric difference.
        """
        return self.non_intersection(keys)

    def difference(self, keys:Set[str]) -> Set[str]:
        """Return the database keys that are NOT in the provided collection
        (``db.keys - keys``).

        Args:
            keys (Set[str]): Keys to subtract. May also be another
                :class:`JDbReader`/:class:`JDbKey`, a string, or any iterable.

        Returns:
            Set[str]: Database keys not present in ``keys``.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'user_1':1, 'user_2':2}
            >>> jdb.difference({'user_1'})
            {'user_2'}
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            with self.open(read_only=True):
                if jdb is self or jdb.files_obj == self.files_obj:
                    return set()

                with jdb.open(read_only=True):
                    return set(self.io.key_table).difference(jdb.io.key_table)

        elif hasattr(keys, '__iter__'):
            if not keys:
                with self.open(read_only=True):
                    return set(self.io.key_table)

            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            return set(self.io.key_table).difference(keys)

    def is_superset(self, keys:Set[str]) -> bool:
        """Check whether every key in the provided collection exists in the
        database (the database is a superset of ``keys``).

        Args:
            keys (Set[str]): Keys to check. May also be another
                :class:`JDbReader`/:class:`JDbKey`, a string, or any iterable.

        Returns:
            bool: ``True`` if all of ``keys`` exist in the database.
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            if jdb is self:
                return True

            with self.open(read_only=True):
                with jdb.open(read_only=True):
                    if jdb.files_obj == self.files_obj:
                        return True

                    key_table = self.io.key_table
                    for key in jdb.io.key_table:
                        if key not in key_table:
                            return False

                    return True

        elif hasattr(keys, '__iter__'):
            pass

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            key_table = io.key_table
            n_records = io.n_records
            io_now, io_days = io.live_now - HALF_MIN_DAYS, io.days
            for key in keys:
                key = str(key) if not isinstance(key, str) else key
                row_id, kflags = key_table.get_both(key, fp=key_fp)
                if row_id < 0:
                    return False

                if kflags & KF_EXPIRE and n_records > row_id >= 0:
                    _k, _f, _o, _rs, _vs, _v, _cd, mdays, ttl, _kf = io.read_key(key_fp, row_id)
                    if ttl and (io_days > mdays + ttl if ttl >= 1 else io_now > mdays + ttl):
                        return False

        return True

    def is_subset(self, keys:Set[str]) -> bool:
        """Check whether every database key exists in the provided collection
        (the database is a subset of ``keys``).

        Args:
            keys (Set[str]): The larger collection to check against. May also
                be another :class:`JDbReader`/:class:`JDbKey` or any iterable.

        Returns:
            bool: ``True`` if all database keys exist in ``keys``.
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            if jdb is self:
                return True

            with self.open(read_only=True):
                with jdb.open(read_only=True):
                    if jdb.files_obj == self.files_obj:
                        return True

                    io = self.io
                    if io.n_records > jdb.io.n_records:
                        return False

                    key_table = io.key_table
                    ref_key_table = jdb.io.key_table
                    for key in key_table:
                        if key not in ref_key_table:
                            return False

                    return True

        elif hasattr(keys, '__iter__'):
            pass

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            io = self.io
            key_table = io.key_table
            #n_records = io.n_records
            if io.n_records > len(keys):
                return False

            keys = {key if isinstance(key, str) else str(key) for key in keys}
            for key in key_table:
                if key not in keys:
                    return False

        return True

    def is_disjoint(self, keys:Set[str]) -> bool:
        """Check whether the database and the provided collection share no keys.

        Args:
            keys (Set[str]): Keys to check. May also be another
                :class:`JDbReader`/:class:`JDbKey`, a string, or any iterable.

        Returns:
            bool: ``True`` if no key is shared, ``False`` otherwise.
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            if jdb is self:
                return False

            with self.open(read_only=True):
                with jdb.open(read_only=True):
                    if jdb.files_obj == self.files_obj:
                        return False

                    io = self.io
                    jio = jdb.io
                    min_key_table, max_key_table = (jio.key_table, io.key_table) if io.n_records > jio.n_records \
                                                else (io.key_table, jio.key_table)
                    for key in min_key_table:
                        if key in max_key_table:
                            return False

                    return True

        elif hasattr(keys, '__iter__'):
            pass

        else: # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            io = self.io
            keys = {key if isinstance(key, str) else str(key) for key in keys}
            min_key_table, max_key_table = (keys, io.key_table) if io.n_records > len(keys) \
                                                else (io.key_table, keys)
            for key in min_key_table:
                if key in max_key_table:
                    return False

        return True

    def has(self, key:str) -> bool:
        """
        Check if a specific key exists in the database.

        Args:
            key (str): The key to locate.

        Returns:
            bool: True if the key exists, False otherwise.
        """
        if not self.lock.acquire():
            return False

        if not isinstance(key, str): # pragma: no cover
            key = str(key)

        try:
            io = self.io
            if io.is_updated():
                return key in io.key_table

        finally:
            self.lock.release()

        with self.open(read_only=True):
            return key in self.io.key_table

    def has_(self, key:str) -> bool:
        """Fast key-existence check that prefers the in-memory key table and
        avoids file locks when possible. The result may be slightly stale if
        another process modified the database; use :meth:`has` for an
        up-to-date answer.

        Args:
            key (str): The key to look up.

        Returns:
            bool: ``True`` if the key exists, ``False`` otherwise.
        """
        io = self.io
        if io.key_table:
            return key in io.key_table

        if not self.lock.acquire():
            return False

        try:
            if self.io.is_updated():
                return False

        finally:
            self.lock.release()

        with self.open(read_only=True):
            return key in self.io.key_table

    def has_any(self, keys:Set[str]) -> bool:
        """
        Check if at least one key from the provided set exists in the database.

        Args:
            keys (Set[str]): The keys to search for.

        Returns:
            bool: True if any key matches, False otherwise.
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            if jdb is self:
                return True

            with self.open(read_only=True):
                with jdb.open(read_only=True):
                    if jdb.files_obj == self.files_obj:
                        return True

                    key_table = self.io.key_table
                    for key in jdb.io.key_table:
                        if key in key_table:
                            return True

                return False

        elif hasattr(keys, '__iter__'):
            if not keys:
                return False

            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else:  # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            key_table = self.io.key_table
            return any(key in key_table for key in keys)

    def has_all(self, keys:Set[str]) -> bool:
        """
        Check if all keys from the provided set exist in the database.

        Args:
            keys (Set[str]): The keys to search for.

        Returns:
            bool: True if all keys match, False otherwise.
        """
        if isinstance(keys, str): # pragma: no cover
            keys = {keys}

        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {str(keys)}

        elif isinstance(keys, (JDbReader, JDbKey)):
            jdb = keys.jdb if isinstance(keys, JDbKey) else keys
            if jdb is self:
                return True

            with self.open(read_only=True):
                with jdb.open(read_only=True):
                    if jdb.files_obj == self.files_obj:
                        return True

                    key_table = self.io.key_table
                    for key in jdb.io.key_table:
                        if key not in key_table:
                            return False

                return True

        elif hasattr(keys, '__iter__'):
            if not keys:
                return False

            keys = {key if isinstance(key, str) else str(key) for key in keys}

        else:  # pragma: no cover
            keys = {str(keys)}

        with self.open(read_only=True):
            key_table = self.io.key_table
            return all(key in key_table for key in keys)

    def info(self, prefix:str='', key:str=''):
        """
        Print formatted database statistics and configuration details to the console.

        Args:
            prefix (str, optional): Indentation prefix string for nested groups. Defaults to ''.
            key (str, optional): Title or designated key name representing this branch. Defaults to ''.
        """
        if prefix == key == '':
            with self.open(read_only=True) as fp:
                io = self.io
                files_obj = self.files_obj
                path = files_obj.get_KEY()
                info = f'[KEY] {path}'
                info += f'\n[JFiles] {files_obj}'
                info += f'\n[Config] min_value_size:{io.min_value_size} max_file_size:{io.max_file_size/(2**20):,.1f}MB reserved:{io.reserved_rate*100.:.2f}% max_wsize:{self.max_wsize} min_safe:{self.min_safe}'

                api_ver = io.api_ver
                zip_str = io.zip_type_str
                type_str = io.data_type_str
                limit_str = io.key_limit_str
                size = self.fsize
                data_size = f' k:{size/(2**30):,.1f}GB |' if size >= (2**30) else \
                            f' k:{size/(2**20):,.1f}MB |' if size >= (2**20) else \
                            f' k:{size/1024:,.1f}KB |' if size > 0 else ''

                if io.file_table:
                    size = sum(io.file_table.values())
                    data_size += (f' v:{size/(2**30):,.1f}GB/{len(io.file_table)} |' if size >= (2**30) else \
                                f' v:{size/(2**20):,.1f}MB/{len(io.file_table)} |' if size >= (2**20) else \
                                f' v:{size/1024:,.1f}KB/{len(io.file_table)} |' if size >= 0 else '')
                    if size > 0:
                        info += f'\n[VAL] {",".join(f"<{k}>:{v * 100 / io.max_file_size:5.2f}%" for k,v in io.file_table.items())}'

                info += '\n' + '='*80
                print(info)
                print(f'[{type(files_obj).__name__[1]}|v{api_ver}|{type_str}|{zip_str}|{limit_str}|{io.index_size:3d}|{"H" if self.write_hook else "_"}{"c" if self._cache_limit > 0 else "C" if self._cache_limit < 0 else "_"}{str(self.flags)}] {files_obj.get_name()} | {io.n_records:,}+{io.n_lines-io.n_records:,} |{data_size} s:{io.sync_id}/{io.swap_id}/{io.remv_id}')

                for grp_name in sorted(io.groups):
                    group = self.f_get_group(fp, grp_name)
                    if isinstance(group, JDbReader):
                        group.info(prefix + (SEP_SYM if files_obj.is_group(group.files_obj, grp_name) else  '   '), key=grp_name)
            return

        # prefix != ''
        with self.lock:
            with self.file_lock.rlock():
                with self.KEY_fopen('r') as key_fp:
                    io = self.io.read_header(key_fp)
                    api_ver = io.api_ver
                    zip_str = io.zip_type_str
                    type_str = io.data_type_str
                    limit_str = io.key_limit_str
                    files_obj = self.files_obj
                    size = key_fp.seek(0,2)
                    data_size = f' k:{size/(2**30):,.1f}GB |' if size >= (2**30) else \
                                f' k:{size/(2**20):,.1f}MB |' if size >= (2**20) else \
                                f' k:{size/1024:,.1f}KB |' if size > 0 else ''

                    io.update_file_table()
                    if io.file_table: # pragma: no cover
                        size = sum(list(io.file_table.values()))
                        data_size += (f' v:{size/(2**30):,.1f}GB/{len(io.file_table)} |' if size >= (2**30) else \
                                    f' v:{size/(2**20):,.1f}MB/{len(io.file_table)} |' if size >= (2**20) else \
                                    f' v:{size/1024:,.1f}KB/{len(io.file_table)} |' if size >= 0 else '')

                    print(prefix+f'[{type(files_obj).__name__[1]}|v{api_ver}|{type_str}|{zip_str}|{limit_str}|{io.index_size:3d}|{"H" if self.write_hook else "_"}{"c" if self._cache_limit > 0 else "C" if self._cache_limit < 0 else "_"}{str(self.flags)}] {key} | {files_obj.get_name()} | {io.n_records:,}+{io.n_lines-io.n_records:,} |{data_size} s:{io.sync_id}/{io.swap_id}/{io.remv_id} ')
                    for grp_name,group in sorted(io.groups.items()):
                        if isinstance(group, JDbReader):
                            group.info(prefix + (SEP_SYM if files_obj.is_group(group.files_obj, grp_name) else  '   '), key=grp_name)

    def values(self, with_hidden:bool=True) -> Generator[Any, None, None]:
        """Iterate over all stored values in row order.

        Note: cached values are yielded by reference (no deep copy); do not
        mutate them in place.

        Args:
            with_hidden (bool, optional): Yield records carrying
                :attr:`JKeyFlag.HIDDEN` too. Only the query APIs
                (:meth:`find`, :meth:`show`, :meth:`JDbKey.__call__`) hide them
                by default; pass ``False`` to skip them here as well.
                Defaults to ``True``.

        Yields:
            Any: Each record's deserialized value.
        """
        with self.open(read_only=True) as fp:
            for _key,val in self.f_items(fp, with_hidden=with_hidden):
                yield val

    def items(self, reverse:bool=False, with_hidden:bool=True) -> Generator[Tuple[str,Any], None, None]:
        """Iterate over all ``(key, value)`` pairs in row order.

        Note: cached values are yielded by reference (no deep copy); do not
        mutate them in place.

        Args:
            reverse (bool, optional): Iterate rows in reverse order.
                Defaults to ``False``.
            with_hidden (bool, optional): Yield records carrying
                :attr:`JKeyFlag.HIDDEN` too. Only the query APIs
                (:meth:`find`, :meth:`show`, :meth:`JDbKey.__call__`) hide them
                by default; pass ``False`` to skip them here as well.
                Defaults to ``True``.

        Yields:
            (str, Any): Each record's key and deserialized value.
        """
        with self.open(read_only=True) as fp:
            for key,val in self.f_items(fp, reverse=reverse, with_hidden=with_hidden):
                yield key, val

    def item_iter(self, key:Optional[Any]=None, with_hidden:bool=True) -> Generator[Tuple[str,Any], None, None]:
        """Iterate over ``(key, value)`` pairs matching the given filter.

        Records carrying :attr:`JKeyFlag.HIDDEN` are returned like any other:
        hiding applies to the query APIs (:meth:`find`, :meth:`show`,
        :meth:`JDbKey.__call__`), not to iteration. Pass ``with_hidden=False``
        to skip them here too.

        Args:
            key (Optional[Any], optional): Filter criteria. ``None`` iterates
                all records. Defaults to ``None``. Accepted forms:

                - re.Pattern: keys matching the pattern
                - function(k) | function(k,v): keys/pairs the function accepts
                - str: an exact key (``'group:::key'`` reaches into a group DB)
                - int: a row index (negative counts from the end)
                - float: a write-session id (version); negative is relative
                  to the current ``sync_id``
                - bytes | bytearray | bool: converted to ``str`` and looked up
                - slice | date | datetime | Condition: see :meth:`JDbKey.item_iter`
                - list | tuple | set | dict: multiple keys

            with_hidden (bool, optional): Let scanning forms match records
                carrying :attr:`JKeyFlag.HIDDEN` too. Pass ``False`` to skip
                them, the way :meth:`find` and :meth:`show` do.
                Defaults to ``True``.

        Yields:
            Tuple[str, Any]: The matched key and its deserialized value.
        """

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
            if key is None:
                key = slice(0, None)

        with self.open(read_only=True) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            key_table = io.key_table
            if isinstance(key, str):
                idx = key.find(SEP_SYM)
                if idx < 0:
                    row_id = key_table.get(key, -1, fp=key_fp)
                    if row_id >= 0:
                        val = self.f_read(fp, key, EXPIRED, row=row_id, copy=False)
                        if val is not EXPIRED:
                            yield key, val

                    return

                grp_name, jdb_key = key[:idx], key[idx+SEP_LEN:]
                f_get_group = self.f_get_group
                if not grp_name:
                    for grp_name in io.group_iter(key_fp):
                        _rid, kflags = key_table.get_both(grp_name, key_fp)
                        if kflags >= 0 and (with_hidden or not kflags & KF_HIDDEN):
                            group_jdb = f_get_group(fp, grp_name)
                            if isinstance(group_jdb, JDbReader):
                                for _key,_val in group_jdb.item_iter(jdb_key, with_hidden=with_hidden):
                                    yield grp_name+SEP_SYM+_key, _val
                else:
                    group_jdb = f_get_group(fp, grp_name)
                    if isinstance(group_jdb, JDbReader):
                        _rid, kflags = key_table.get_both(grp_name, key_fp)
                        if kflags >= 0 and (with_hidden or not kflags & KF_HIDDEN):
                            for _key,_val in group_jdb.item_iter(jdb_key, with_hidden=with_hidden):
                                yield grp_name+SEP_SYM+_key, _val

                return

            if isinstance(key, int) and not isinstance(key, bool):
                n_records = io.n_records
                row_id = (n_records + key) if key < 0 else key
                if n_records > row_id >= 0:
                    _key, _file_id, _offset, _size, _vsize, _ver, _cdays, _mdays, _ttl, _kflags = io.read_key(key_fp, row_id)
                    val = self.f_read(fp, _key, EXPIRED, row=row_id, copy=False)
                    if val is not EXPIRED:
                        yield _key, val

                return

            if isinstance(key, float):
                sync_id = int(key)
                sync_id = (io.sync_id + sync_id) if sync_id < 0 else sync_id
                if not (sync_id >= io.sync_id or sync_id < 0):
                    row_id = 0
                    for (_key, _file_id, _offset, _size, _vsize, _ver, _cdays, _mdays, _ttl, _kflags) in io.KEY_iter(key_fp, row_id, io.n_records):
                        if _ver == sync_id and (with_hidden or not _kflags & KF_HIDDEN):
                            val = self.f_read(fp, _key, EXPIRED, row=row_id, copy=False)
                            if val is not EXPIRED:
                                yield _key, val
                        row_id += 1

                return

            if isinstance(key, Condition):
                yield from self.find_iter(key, with_value=True, with_date=False, with_hidden=with_hidden)
                return

            if isinstance(key, (slice, dt_date, datetime)):
                f_decode_value = self.f_decode_value
                n_records = io.n_records
                for _key, (row_id, file_id, offset, size, vsize, _ver, _cdays, _mdays, _ttl, kflags, _mdate, _cdate) in self.f_key_iter(fp, key, with_hidden=with_hidden, with_expired=False):
                    if n_records > row_id >= 0:
                        yield _key, f_decode_value(fp, _key, file_id, offset, size, vsize, kflags, update_cache=False, copy=False)

                return

            if k_arg_cnt > 0:
                f_read = self.f_read
                n_records = io.n_records
                is_visible = (lambda key,row: True) if with_hidden else \
                        (lambda key,row: not (n_records > row >= 0 and key_table.get_both(key, fp=key_fp)[1] & KF_HIDDEN))
                if k_arg_cnt == 2:
                    for _key,row_id in key_table.items():
                        if is_visible(_key, row_id):
                            val = f_read(fp, _key, EXPIRED, row=row_id, copy=False)
                            if val is not EXPIRED and is_matched(_key, val):
                                yield _key, val

                elif k_arg_cnt == 1:
                    for _key,row_id in key_table.items():
                        if is_matched(_key) and is_visible(_key, row_id):
                            val = f_read(fp, _key, EXPIRED, row=row_id, copy=False)
                            if val is not EXPIRED:
                                yield _key, val

                return

            if isinstance(key, (bytes, bytearray)): # pragma: no cover
                key = bytes(key) if isinstance(key, bytearray) else key
                try:
                    key = key.decode('utf8')
                except (UnicodeDecodeError, ValueError):
                    key = str(key)

            elif hasattr(key, '__iter__'):
                done = set()
                f_read = self.f_read
                for _key in key:
                    _key = str(_key)
                    if _key not in done:
                        done.add(_key)

                        row_id = key_table.get(_key, -1, fp=key_fp)
                        if row_id < 0:
                            if _key.find(SEP_SYM) >= 0:
                                for kk,vv in self.item_iter(_key): # pragma: no cover
                                    yield kk,vv

                            continue

                        val = f_read(fp, _key, EXPIRED, row=row_id, copy=False)
                        if val is not EXPIRED:
                            yield _key, val

                return

            # bytes | bytearray | bool
            key = str(key) if not isinstance(key, str) else key
            row_id = key_table.get(key, -1, fp=key_fp)
            if row_id >= 0:
                val = self.f_read(fp, key, EXPIRED, row=row_id, copy=False)
                if val is not EXPIRED:
                    yield key, val

    def find_iter(self, \
            keys:Optional[Any]=None, \
            vals:Optional[Dict[str,Any]]=None, \
            date:Optional[Any]=None, \
            limit:int=0, \
            skip:int=0, \
            with_value:bool=False, \
            with_date:bool=False, \
            stats:Dict[str,float]=None, \
            reverse:bool=False, \
            with_hidden:bool=True, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            **kwargs) -> Generator[Tuple[str,Any], None, None]:
        """
        Iterate over the database records yielding key-value pairs matching complex query criteria.

        Args:
            keys (Optional[Any], optional): Pattern, function, or string key matches.
                
                >>> jdb.find(re.compile(r'Jo(e|hn)')) == jdb.find(r'Jo(e|hn)')
                >>> jdb.find(lambda k: k[-1] == 'n')
                >>> jdb.find({'$sw': 'Jo'})

            vals (Optional[Dict[str, Any]], optional): Dictionary of value constraint operators (e.g., {'$gt': 10}).
                
                >>> jdb.find(GT=12) == dict(jdb.find_iter(vals={'$gt':12})) # value > 12
                >>> jdb.find(GTE=12) == dict(jdb.find_iter(vals={'$gte':12})) # value >= 12
                >>> jdb.find(GE=12) == dict(jdb.find_iter(vals={'$ge':12})) # value >= 12
                >>> jdb.find(LT=12) == dict(jdb.find_iter(vals={'$lt':12})) # value < 12
                >>> jdb.find(LTE=12) == dict(jdb.find_iter(vals={'$lte':12})) # value <= 12
                >>> jdb.find(LE=12) == dict(jdb.find_iter(vals={'$le':12})) # value <= 12
                >>> jdb.find(EQ=12) == dict(jdb.find_iter(vals={'$eq':12})) # value == 12
                >>> jdb.find(NE=12) == dict(jdb.find_iter(vals={'$ne':12})) # value != 12
                >>> jdb.find(NE=12) == dict(jdb.find_iter(vals={'!$eq':12})) # value != 12
                >>> jdb.find(EQ='Joe') == dict(jdb.find_iter(vals={'$eq':'Joe'})) # value == "Joe"
                >>> jdb.find(NE='Joe') == dict(jdb.find_iter(vals={'$ne':'Joe'})) # value != "Joe"
                >>> jdb.find(RE=r'Jo(hn|e)') == dict(jdb.find_iter(vals={'$re':'Jo(hn|e)'})) # re.search(r'Jo(hn|e)', value)
                >>> jdb.find(HAS=12) == dict(jdb.find_iter(vals={'$has':12})) # 12 in value
                >>> jdb.find(IN=[1,2]) == dict(jdb.find_iter(vals={'$in':[1,2]})) # value in [1,2]
                >>> jdb.find(NIN=[1,2]) == dict(jdb.find_iter(vals={'$nin':[1,2]})) # value not in [1,2]
                >>> jdb.find(NIN=[1,2]) == dict(jdb.find_iter(vals={'$!in':[1,2]})) # value not in [1,2]
                >>> jdb.find(FUNC=lambda k,v: v == 1) == dict(jdb.find_iter(vals={'$func':lambda k,v: v == 1}))
                >>> jdb.find(AND=[{'name':'A'}, {'age':{'$gte':20}}]) # value['name'] == 'A' and value['age'] >= 20
                >>> jdb.find(OR=[{'name':'A'}, {'age':{'$ge':20}}]) # value['name'] == 'A' or value['age'] >= 20
                >>> jdb.find(NOR=[{'name':'A'}, {'age':{'$gte':20}}]) # value['name'] != 'A' and value['age'] < 20
                >>> jdb.find(NOT={'name':'A'}) # not (value['name'] == 'A')
                >>> jdb.find(ANY='A')  # any record's value equal to  'A'
                >>> jdb.find(vals={'name.$has': 'ice'})
                >>> jdb.find(vals={'!name.$ihas': 'ice'})
                >>> jdb.find(vals={'tags.0': ['db', 'c++']})
                >>> jdb.find(vals={'country.city': ['US', 'UK']})
                >>> jdb.find(vals={'c*t*y.c*y': ['US', 'UK']})
                
            date (Optional[Any], optional): Timeline constraint for record modifications.

                >>> jdb.find(date={'$ne': date(2011,1)})

            limit (int, optional): Max results to return. 0 means unlimited. Defaults to 0.
            skip (int, optional): skip number of matched records, Defaults to 0.
            with_value (bool, optional): Whether to decode and return the actual value, or just None. Defaults to False.
            with_date (bool, optional): Whether to return the actual value + created date + modified date Defaults to False.
            stats (Dict[str,float], optional): statistic: loops, records, matched, key.filter, date.filter, value.filter, used_s
            reverse (bool, optional): Walk rows from the newest to the oldest.
                This is row order, not a sort: use :meth:`find`'s ``sort`` for
                ordering by key or value. Defaults to False.
            with_hidden (bool, optional): Include records carrying
                :attr:`JKeyFlag.HIDDEN`. The raw iterator returns them; it is
                :meth:`find` and :meth:`show`, which wrap this method, that hide
                them by default. Defaults to ``True``.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Filter on the
                record's :class:`JKeyFlag` bits. A ``chmod``-style string puts each
                flag in one of three states: ``'+r'`` requires it, ``'-r'`` forbids
                it, and a flag you don't name keeps this method's default. 
                So ``'+0-r'`` means "tagged USER0 and not read-only". 
                An ``int``/:class:`JKeyFlag` requires every bit it names. 
                ``h`` is the only flag with a non-neutral default. Defaults to None.
            **kwargs: Extra filter configurations (e.g., regex flags).

        Yields:
            (str, Any): Matching key and its associated value (or None if `with_value` is False).

        Example:

            >>> jdb.find_iter(vals={'$eq': "value"})
            >>> jdb.find_iter(EQ="value")
            >>> jdb.find_iter(vals={'$in': ["value1", "value2"]})
            >>> jdb.find_iter(IN=["value1", "value2"])
            >>> jdb.find_iter(NIN=["value1", "value2"])
            >>> jdb.find_iter(vals={'$func': lambda value:value == "any"})
            >>> jdb.find_iter(FUNC=lambda value:value == "any")
            >>> jdb.find_iter(FUNC=lambda key,val:val == "any")
            >>> jdb.find_iter(r'^[Rr].*[Nn]$', IN=[8,27])
            >>> jdb.find_iter(r'^[Rr].*[Nn]$', NIN=[8,27])
            >>> jdb.find_iter(keys=[r'^[Rr]', r'[Nn]$'], vals={'$in' : [8, 27]})
            >>> jdb.find_iter(keys=[r'^[Rr]', r'[Nn]$'], vals={'$gt' : 8, '$lt' : 100})
            >>> jdb.find_iter(keys=[r'^[Rr]', r'[Nn]$'], vals={'$or' : {'$eq' : 8, '$lt' : 50}})
            >>> jdb.find_iter(vals={'name' : r'Jo(e|hn)'})
            >>> jdb.find_iter(ANY='name')
            >>> jdb.find_iter(vals={'$any' : r'name'})
            >>> jdb.find_iter(vals={'$any' : {'$re' : r'name'}})
            >>> jdb.find_iter(vals={'$or': [{'name1':{'$eq':'value1'}}, {'name2':{'$eq':'value2'}}]})
            >>> jdb.find_iter(OR=[{'name1':{'$eq':'value1'}}, {'name2':{'$eq':'value2'}}])
            >>> jdb.find_iter(NOR=[{'name1':{'$eq':'value1'}}, {'name2':{'$eq':'value2'}}])
            >>> jdb.find_iter(vals={'$and': [{'age':{'$gt':0}}, {'age':{'$lte':100}}]})
            >>> jdb.find_iter(AND=[{'age':{'$gt':0}}, {'age':{'$lte':100}}]) # 100 >= age >= 0
            >>> jdb.find_iter(vals={'$not': {'$eq':'value1'}})
            >>> jdb.find_iter(NOT={'$eq':'value1'}) # find_iter(NE='value1')
            >>> jdb.find_iter(EXISTS='role')
            >>> jdb.find_iter(vals={'name.$has': 'ice'})      # $has as query operator
            >>> jdb.find_iter(vals={'name. $has': 'ice'})     # ' $has' as a literal dict key
        """
        need_flags, deny_flags = conv_to_key_flags(key_flags) if isinstance(key_flags, str) else (max(int(key_flags or 0), 0), 0) if key_flags is not None else (0, 0)
        if (need_flags | deny_flags) & TRANSIENT_FLAG_MASK:
            raise JValueError('transient key_flags are call-scoped and cannot be queried')

        need_flags &= KEY_FLAG_MASK
        deny_flags &= KEY_FLAG_MASK
        if not with_hidden and not (need_flags | deny_flags) & KF_HIDDEN:
            deny_flags |= KF_HIDDEN

        has_flag_rule = bool(need_flags or deny_flags)
        st_time = perf_counter()
        if vals is None:
            vals = {}
        elif isinstance(vals, Condition):
            vals = dict(vals)
        elif isinstance(vals, dict):
            pass
        elif callable(vals):
            vals = {'$func': vals}
        elif isinstance(vals, (str, int, float, bool, bytes, dt_date, datetime)):
            vals = {'$eq': vals}
        elif isinstance(vals, Pattern):
            vals = {'$re': vals}
        elif isinstance(vals, (list, set, tuple)):
            vals = {'$in': vals}
        elif isinstance(vals, (frozenset, range)):
            vals = {'$in': set(vals)}
        else:
            raise TypeError('invalid VAL type')

        for key,val in kwargs.items():
            if key in QUERY_OPS:
                vals[f'${key.lower()}'] = val
            else:
                raise TypeError(f'invalid query command {key}')

        if isinstance(keys, Condition):
            vals.update(keys)
            keys = {}

        if not keys and '_id' in vals:
            keys = vals.pop('_id', keys)

        if keys is None:
            keys = {}
        elif isinstance(keys, dict):
            pass
        elif callable(keys):
            keys = {'$func': keys}
        elif isinstance(keys, Pattern):
            keys = {'$re': keys}
        elif isinstance(keys, str):
            idx = keys.find(SEP_SYM)
            if idx >= 0:
                # 'jdb_name:::jdb_key'
                key_rule = keys[:idx]
                key_rule = re_compile(key_rule) if key_rule else None
                next_keys = keys[idx+SEP_LEN:]
                next_idx = next_keys.find(SEP_SYM) if next_keys else -1

                if next_idx < 0 and not next_keys: # pragma: no cover
                    next_keys = None

                with self.open(read_only=True) as fp:
                    io, fp, key_fp = self.f_get_fp(fp)
                    key_table = io.key_table
                    f_get_group = self.f_get_group
                    for grp_name in io.group_iter(key_fp):
                        _rid, kflags = key_table.get_both(grp_name, fp=key_fp)
                        if not (kflags & deny_flags & KF_HIDDEN) and not (key_rule and not key_rule.search(grp_name)):
                            group_jdb = f_get_group(fp, grp_name)
                            if isinstance(group_jdb, JDbReader):
                                for _key,_val in group_jdb.find_iter(next_keys, vals=vals, date=date, limit=limit, skip=skip, with_value=with_value, with_date=with_date, stats=stats, reverse=reverse, with_hidden=with_hidden, key_flags=key_flags):
                                    yield f'{grp_name}{SEP_SYM}{_key}', _val
                return

            keys = {'$re': re_compile(keys)}
        elif isinstance(keys, (bytes, bytearray)): # pragma: no cover
            keys = bytes(keys) if isinstance(keys, bytearray) else keys
            try:
                keys = {'$eq': keys.decode('utf8')}
            except (UnicodeDecodeError, ValueError):
                keys = {'$eq': str(keys)}
        elif isinstance(keys, (int, float, bool, dt_date, datetime)):
            keys = {'$eq': str(keys)}
        elif hasattr(keys, '__iter__'):
            keys = {'$in': {key if isinstance(key, str) else str(key) for key in keys}}
        else:
            raise TypeError('invalid KEY type')

        if not date and '_date' in vals:
            date = vals.pop('_date', date)

        if date is None:
            date = {}
        elif isinstance(date, Condition):
            date = dict(date)
        elif isinstance(date, dict):
            pass
        elif callable(date):
            date = {'$func': date}
        elif isinstance(date, (dt_date, datetime)):
            date = {'$eq': date}
        elif isinstance(date, Pattern):
            date = {'$re': date}
        elif isinstance(date, (set, list, tuple)):
            date = {'$anyin': date}
        elif isinstance(date, (frozenset, range)):
            date = {'$anyin': set(date)}
        elif isinstance(date, str):
            date = {'$has': date}
        elif isinstance(date, (int, float, bool)):
            today = dt_date.today() if isinstance(date, int) else datetime.now()
            days = int(date)
            date = {'$eq': today} if date == 0 else \
                    {'$between': (today, today + timedelta(days=days))} if date > 0 else \
                    {'$between': (today - timedelta(days=-days), today)}
        else:
            raise TypeError('invalid DATE type')

        old_with_value = with_value
        if vals and not old_with_value:
            with_value = True

        n_loops = k_filter = d_filter = v_filter = m_count = 0
        with self.open(read_only=True) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            count = skipped = 0
            n_records = io.n_records
            io_read_key = io.read_key
            data_type = io.data_type_str
            _j_type = data_type.endswith('J')
            _val_conds = []
            for cmd, rules in vals.items():
                cmd_l = cmd[1:].lower() if cmd.startswith('!') else cmd.lower()
                if cmd_l not in ('$key', '$date'):
                    use_bytes = isinstance(rules, bytes) if cmd_l in ('$eq', '$ne') else \
                            (isinstance(rules, bytes) or (isinstance(rules, str) and _j_type)) \
                                if cmd_l in ('$has', '$nhas', '$ihas') else \
                            _j_type if cmd_l in ('$re', '$re2', '$regex', '$match') else False
                    _val_conds.append(({cmd:rules}, use_bytes))

            cache = self._cache
            key_table = io.key_table
            io_now, io_days = io.live_now - HALF_MIN_DAYS, io.days
            for key,row_id in io.sorted_key_table_items(reverse=reverse, fp=key_fp):
                n_loops += 1
                if count >= limit > 0:
                    break

                is_matched = not keys or match_KEY_rules(key, keys)
                if not is_matched:
                    k_filter += 1
                    continue

                key_fp = fp[-1]
                _row_id, kflags = key_table.get_both(key, fp=key_fp)
                if has_flag_rule:
                    if (kflags & need_flags) != need_flags or (kflags & deny_flags):
                        k_filter += 1
                        continue

                mod_id = cdate = mdate = None
                expire_flag = kflags & KF_EXPIRE
                if expire_flag or date:
                    _k, _f, _o, _rs, _vs, mod_id, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                    if expire_flag and (io_days > mdays + ttl if ttl >= 1 else io_now > mdays + ttl):
                        k_filter += 1
                        continue

                    cdate = THE_1ST_DATE + timedelta(days=cdays)
                    mdate = THE_1ST_DATE + timedelta(days=mdays)
                    if date and not match_DATE_rules(cdate, mdate, date):
                        d_filter += 1
                        continue

                if not with_value:
                    m_count += 1
                    if skipped < skip:
                        skipped += 1
                        continue

                    if with_date:
                        if cdate is None:
                            _k, _fi, _of, _rs, _vs, mod_id, cdays, mdays, _ttl, kflags = io_read_key(key_fp, row_id)
                            cdate = THE_1ST_DATE + timedelta(days=cdays)
                            mdate = THE_1ST_DATE + timedelta(days=mdays)
                        yield key, (None, cdate, mdate, mod_id)
                    else:
                        yield key, None

                    count += 1
                    continue

                if key not in cache:
                    move_to_end = 0
                    value, value_b = self.f_read_with_bytes(fp, key)
                else:
                    move_to_end = 1
                    value_b = None
                    value = cache.get(key, MISSING)
                    if value is MISSING: # pragma: no cover
                        value, value_b = self.f_read_with_bytes(fp, key)
                    else:
                        move_to_end += 1

                if vals and isinstance(value, JDbReader):
                    group_jdb = value
                    if '$key' in vals or '$date' in vals:
                        _vals = dict(vals)
                        _keys = _vals.pop('$key', None)
                        _date = _vals.pop('$date', date)
                    else:
                        _vals, _keys, _date = vals, None, date

                    group_limit = (limit-count) if limit > 0 else 0
                    for _key,_val in group_jdb.find_iter(keys=_keys, vals=_vals, date=_date, limit=group_limit, with_value=old_with_value, with_date=with_date, reverse=reverse, with_hidden=with_hidden, key_flags=key_flags):
                        if skipped < skip:
                            skipped += 1
                            continue

                        yield f'{key}{SEP_SYM}{_key}', _val

                        count += 1
                        if count >= limit > 0: # pragma: no cover
                            break

                    continue

                if cdate is None:
                    _k, _fi, _of, _rs, _vs, mod_id, cdays, mdays, _ttl, kflags = io_read_key(key_fp, row_id)
                    cdate = THE_1ST_DATE + timedelta(days=cdays)
                    mdate = THE_1ST_DATE + timedelta(days=mdays)

                for rules,use_bytes in _val_conds:
                    if use_bytes:
                        if value_b is None:
                            try:
                                value_b = io.VAL_dumps(value)
                            except ValueError: # pragma: no cover
                                value, value_b = self.f_read_with_bytes(fp, key)

                        _value = value_b
                    else:
                        _value = value

                    if not match_VAL_rules(key, _value, rules, cdate, mdate):
                        v_filter += 1
                        is_matched = False
                        break

                if is_matched:
                    m_count += 1
                    if skipped < skip:
                        skipped += 1
                        continue

                    if move_to_end > 1:
                        cache.move_to_end(key)
                        value = deepcopy(value)

                    if with_date:
                        yield key, (value, cdate, mdate, mod_id)
                    else:
                        yield key, value

                    count += 1

        ed_time = perf_counter()
        if isinstance(stats, dict):
            stats.update({'loops': n_loops, 'records':n_records, 'matched':m_count, \
                    'key.filter':k_filter, 'date.filter':d_filter, 'value.filter':v_filter, 'used_s':ed_time-st_time})

    def map(self, map_func:Callable[[str,Any],Any], \
            keys:Optional[Any]=None, \
            vals:Optional[Any]=None, \
            date:Optional[Any]=None, \
            with_hidden:bool=False, \
            **kwargs) -> List[Any]:
        """
        Apply a mapping function to the results of a query and return a list.

        This is a query surface, so like :meth:`find` and :meth:`show` it skips
        records carrying :attr:`JKeyFlag.HIDDEN` unless ``with_hidden=True``.

        Args:
            map_func (Callable[[str, Any], Any]): The lambda or function to process (key, value) pairs.
            keys (Any, optional): Condition for key filtering.
            vals (Any, optional): Condition for value filtering using operators.
            date (Any, optional): Date filters.
            with_hidden (bool, optional): Also visit records carrying
                :attr:`JKeyFlag.HIDDEN`. Defaults to False.
            **kwargs: Extra find arguments.

        Returns:
            List[Any]: Transformed list of objects returned by map_func.

        Example:
            >>> jdb.map(lambda k, v: v['age'], vals=Query().age > 18)
            [25, 31]
        """
        if not callable(map_func):
            raise TypeError('not callable')

        matched_list = []
        for key,val in self.find_iter(keys=keys, vals=vals, date=date, with_value=True, with_date=False, with_hidden=with_hidden, **kwargs):
            matched_list.append(map_func(key, val))

        return matched_list

    def find(self, \
            keys:Optional[Any]=None, \
            vals:Optional[Any]=None, \
            date:Optional[Any]=None, \
            limit:int=0, \
            skip:int=0, \
            with_value:Optional[bool]=None, \
            stats:Dict[str,float]=None, \
            sort:Optional[Any]=None, \
            reverse:Optional[bool]=None, \
            group_by:Optional[Any]=None, \
            with_hidden:bool=False, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            **kwargs) -> Dict[str,Any]:
        """
        Find and return a dictionary of records matching complex query criteria.

        Args:
            keys (Any, optional): Condition for key filtering.
            vals (Any, optional): Condition for value filtering using operators.
            date (Any, optional): Date filters.
            limit (int, optional): Maximum item cap. Defaults to 0.
            skip (int, optional): skip number of matched records, Defaults to 0.
            with_value (Optional[bool], optional): Whether to read the key's value. Defaults to False.
            stats (Dict[str,float], optional): statistic: loops, records, matched, key.filter, date.filter, value.filter, used_s
            sort (Any, optional): Sorting specification. One of:

                * ``int`` – legacy mode: ``0`` = unsorted, ``1`` = ascending,
                  ``-1`` = descending. Sorts by value when every matched value
                  is a simple orderable scalar, otherwise falls back to
                  sorting by key. Preserved for backward compatibility.
                * ``str`` – a dot-notation field path, e.g. ``'name'``,
                  ``'name.$lower'``, ``'_id'``, ``'_date'``.
                * :class:`Query` – built via attribute/item access, e.g.
                  ``Query()._id``, ``Query().address.city``.
                * ``list[str | Query]`` – multiple fields; sorts by the first,
                  breaking ties with the second, and so on (like SQL
                  ``ORDER BY a, b``).

                Records where a specified field cannot be resolved (missing
                key, or a non-orderable type such as ``dict``/``list``) are
                placed after all sortable records ("nulls last"), regardless
                of ``reverse``.

                >>> jdb.find(sort=Query()._id)                       # key ascending
                >>> jdb.find(sort='_id', reverse=True)               # key descending
                >>> jdb.find(sort=Query()._date)                     # by (created, modified) date
                >>> jdb.find(sort=['_id', '_date'])                  # key, then date as tie-break
                >>> jdb.find(sort=['_id.$first', '_date'])           # key's first char, then date
                >>> jdb.find(sort=['name', '_date'])                 # value['name'], then date

            reverse (bool, optional): Reverse the sort order. Defaults to
                ``False`` for the new spec-based modes; for the legacy ``int``
                mode, defaults to ``sort < 0`` when not explicitly given.
            group_by (Any, optional): Group the matched records; the resolved
                group value becomes the new ``_id`` (record key) and every
                grouped field is aggregated. Defaults to ``None`` (no
                grouping). Grouping happens **after** ``limit``/``skip``
                (which act on raw records) and **before** ``sort`` (which
                acts on the grouped rows). All ``TRANSFORM_OPS`` are accepted
                as aggregation operators; when an operator cannot process a
                group's collected list, that field becomes ``None``.
                Supported spec forms:

                * ``str`` / :class:`Query` — group by this field, collect all
                  other top-level fields as **lists**. A *trailing*
                  ``TRANSFORM_OPS`` segment is the aggregation operator
                  applied to every collected list; earlier ops transform the
                  group key itself.

                  >>> jdb.find(group_by='category')             # fields -> lists
                  >>> jdb.find(group_by='category.$avg')        # fields -> averages
                  >>> jdb.find(group_by='name.$lower.$avg')     # key=lower(name), fields -> averages
                  >>> jdb.find(group_by='category.$list')       # explicit list mode (== 'category')

                * ``list`` / ``tuple`` — composite key; the new ``_id`` is a
                  ``tuple`` of the resolved components. Ops inside an element
                  (including trailing ones) transform *that key component*;
                  a standalone op element sets the aggregation operator.

                  >>> jdb.find(group_by=['category', 'role'])           # _id=(category, role)
                  >>> jdb.find(group_by=['category', 'role', '$sum'])   # + fields -> sums
                  >>> jdb.find(group_by=['name.$lower'])                # key=lower(name), fields -> lists

                * ``dict`` — exactly one ``{key_spec: field_specs}`` pair;
                  only the listed fields appear in the output, each with its
                  own optional trailing aggregation op (default: list).
                  ``'_id'`` yields the original record keys; a ``tuple``
                  key_spec builds a composite key.

                  >>> jdb.find(group_by={'category': ['price.$max', 'qty.$sum', '_id']})
                  >>> jdb.find(group_by={('category','role'): ['qty.$avg', '_id.$len']})

                A spec without any group-key field (e.g. ``'$avg'`` or
                ``['$sum']``) raises ``ValueError``; an unsupported spec type
                raises ``TypeError``. Records whose group-key path cannot be
                resolved fall into the ``None`` group; unhashable group
                values are stringified.
                Non-``dict`` record values are collected under the pseudo
                field ``'_val'`` (unwrapped to a bare list/aggregate when the
                whole group is non-``dict``). Besides value fields, the
                special roots ``'_id'`` (record key) and ``'_date'`` (the
                ``(created, modified)`` date tuple) can be used anywhere a
                path is accepted — as group key, key component, or output
                field:

                >>> jdb.find(group_by='_date')                 # _id=(cdate, mdate)
                >>> jdb.find(group_by=['_date.$first'])        # _id=created date only
                >>> jdb.find(group_by=['category', '_date.$last']) # _id=(category, modified)
                >>> jdb.find(group_by={'_date': ['_id', 'qty.$sum']})

            with_hidden (bool, optional): Include records carrying
                :attr:`JKeyFlag.HIDDEN`. Hiding applies only to the query APIs
                (:meth:`find`, :meth:`show`, :meth:`JDbKey.__call__`): every
                iterator (:meth:`items`, :meth:`values`, :meth:`item_iter`,
                ``iter()``, ``len()``, ``==``) returns hidden records normally,
                and naming one directly always works. Defaults to ``False``.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Filter on the
                record's :class:`JKeyFlag` bits. A ``chmod``-style string puts each
                flag in one of three states: ``'+r'`` requires it, ``'-r'`` forbids
                it, ``'*r'`` explicitly leaves it unconstrained, and a flag you
                don't name keeps this method's default. So ``'+0-r'`` means "tagged
                USER0 and not read-only". An ``int``/:class:`JKeyFlag` requires
                every bit it names. ``h`` is the only flag with a non-neutral
                default. Defaults to None.
            **kwargs: Additional filtering arguments, forwarded to
                :meth:`find_iter`.

        Returns:
            Dict[str, Any]: The subset of matched data, or — when *group_by*
            is given — ``{group_value: aggregated_fields}``.

        Example:
            >>> jdb += {'apple':  {'category':'fruit', 'price':10, 'qty':10},
            ...         'banana': {'category':'fruit', 'price':20, 'qty':20},
            ...         'carrot': {'category':'veg',   'price':30, 'qty':30}}
            >>> jdb.find(group_by='category')
            {'fruit': {'price': [10, 20], 'qty': [10, 20]}, 'veg': {'price': [30], 'qty': [30]}}
            >>> jdb.find(group_by='category.$avg')
            {'fruit': {'price': 15.0, 'qty': 15.0}, 'veg': {'price': 30.0, 'qty': 30.0}}
            >>> jdb.find(group_by={'category': ['price.$max', 'qty.$sum', '_id']})
            {'fruit': {'price': 20, 'qty': 30, '_id': ['apple', 'banana']}, 'veg': {'price': 30, 'qty': 30, '_id': ['carrot']}}
        """
        if group_by is not None:
            with_value = True
            key_parts_list, default_op, field_specs = parse_group_by(group_by)
        else:
            with_value = not (not vals and not kwargs and sort is None) if with_value is None else with_value
            key_parts_list = default_op = field_specs = None

        data_rows = []
        for key,val in self.find_iter(keys=keys, vals=vals, date=date, limit=limit, skip=skip, with_value=with_value, with_date=True, stats=stats, with_hidden=with_hidden, key_flags=key_flags, **kwargs):
            data_rows.append((key, val))

        data_rows = grouped_by_rules(data_rows, key_parts_list, default_op, field_specs)
        data_rows = sorted_by_rules(data_rows, sort, reverse)

        return {k:v[0] for k,v in data_rows}

    def show(self, \
            keys:Optional[Any]=None, \
            vals:Optional[Any]=None, \
            date:Optional[Any]=None, \
            limit:int=50, \
            skip:int=0, \
            with_date:bool=False, \
            sort:Optional[Any]=None, \
            reverse:Optional[bool]=None, \
            group_by:Optional[Any]=None, \
            with_hidden:bool=False, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None, \
            **kwargs) -> Dict[str,Any]:
        """
        Print the matched records as a formatted console table and return them.

        Args:
            keys (Any, optional): Condition for key filtering.
            vals (Any, optional): Condition for value filtering using operators.
            date (Any, optional): Date filters.
            limit (int, optional): Maximum rows to display. ``0`` shows all
                matched items. Defaults to ``50``.
            skip (int, optional): Number of matched records to skip before
                collecting rows for display. Defaults to ``0``.
            with_date (bool, optional): Whether to include a ``_date`` column
                showing each record's created/modified dates. Defaults to
                ``False``. Sorting by ``'_date'`` still works even when this is
                ``False`` — dates are always fetched internally for ordering
                purposes, and are only omitted from the printed table.
            sort (Any, optional): Sorting specification — see :meth:`find` for
                the full ``int`` / ``str`` / ``Query`` / ``list`` spec format.
            reverse (bool, optional): Reverse the sort order. Defaults to
                ``False``.
            group_by (Any, optional): Group the matched records before
                display — see :meth:`find` for the full ``str`` / ``list`` /
                ``dict`` spec format. The group value is shown in the ``_id``
                column; when the spec requests the original record keys via
                ``'_id'`` (dict form), they are displayed in an ``_ids``
                column to avoid clashing with the group ``_id``. With
                ``with_date=True`` the ``_date`` column shows each group's
                ``min(created)``/``max(modified)`` dates. Defaults to ``None``.
            with_hidden (bool, optional): Include records carrying
                :attr:`JKeyFlag.HIDDEN`. Hiding applies only to the query APIs:
                every iterator (:meth:`items`, :meth:`values`,
                :meth:`item_iter`, ``iter()``, ``len()``, ``==``) returns hidden
                records normally, and naming one directly always works. Defaults to ``False``.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Filter on the
                record's :class:`JKeyFlag` bits. A ``chmod``-style string puts each
                flag in one of three states: ``'+r'`` requires it, ``'-r'`` forbids
                it, ``'*r'`` explicitly leaves it unconstrained, and a flag you
                don't name keeps this method's default. So ``'+0-r'`` means "tagged
                USER0 and not read-only". An ``int``/:class:`JKeyFlag` requires
                every bit it names. ``h`` is the only flag with a non-neutral
                default. Defaults to None.
            **kwargs: Additional filtering arguments, forwarded to
                :meth:`find_iter`.

        Returns:
            Dict[str, Any]: The subset of matched data, or — when *group_by*
            is given — ``{group_value: aggregated_fields}``.

        Example:
            >>> jdb = JDb()
            >>> jdb += {'apple': {'color':'red', 'qty':10}, 'banana':{'color':'yellow', 'qty':100, 'from':'Japan'}}
            >>> matches = jdb.show(limit=0) # show all records
                +--------+--------+-----+-------+
                | _id    | color  | qty | from  |
                +--------+--------+-----+-------+
                | apple  | red    | 10  |       |
                | banana | yellow | 100 | Japan |
                +--------+--------+-----+-------+
            >>> matches = jdb.show(limit=1)
                +--------+--------+-----+-------+
                | _id    | color  | qty | from  |
                +--------+--------+-----+-------+
                | apple  | red    | 10  |       |
                +--------+--------+-----+-------+
            >>> matches = jdb.show(vals={'qty': {'$gt': 50}})
                +--------+--------+-----+-------+
                | _id    | color  | qty | from  |
                +--------+--------+-----+-------+
                | banana | yellow | 100 | Japan |
                +--------+--------+-----+-------+
        """
        key_parts_list, default_op, field_specs = parse_group_by(group_by) if group_by is not None else (None, None, None)
        stats = {}
        data_rows = []
        for key,val in self.find_iter(keys=keys, vals=vals, date=date, limit=limit, skip=skip, with_value=True, with_date=True, stats=stats, with_hidden=with_hidden, key_flags=key_flags, **kwargs):
            data_rows.append((key,val))

        data_rows = grouped_by_rules(data_rows, key_parts_list, default_op, field_specs)
        data_rows = sorted_by_rules(data_rows, sort, reverse)
        grouped = group_by is not None
        fields = ['_id']
        patterns = {'_id'}
        if with_date:
            fields.append('_date')
            patterns.add('_date')

        for _key,(val,cdate,mdate,_mod_id) in data_rows:
            if isinstance(val, dict):
                kk = '|'.join(val)
                if kk not in patterns:
                    patterns.add(kk)
                    for kk in val:
                        if grouped and kk == '_id':
                            kk = '_ids' # keep the group value in the _id column
                        if kk not in fields:
                            fields.append(kk)

            elif isinstance(val, (str, bytes, bytearray, int, float, bool)) or val is None:
                kk = '__1__'
                if kk not in patterns:
                    patterns.add(kk)
                    fields.insert(1, kk)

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

        def _format_cell(val:Any) -> str:
            """Render one value as display text (colored scalars, short lists,
            or an underlined ``<type:len>`` placeholder)."""
            if val is None:
                return ""

            if isinstance(val, str):
                return val

            if isinstance(val, (int, float, bool, bytes, bytearray)):
                # with yellow color
                return f"\x1b[93m{val}\x1b[0m"

            if grouped and isinstance(val, (list, tuple)):
                # grouped lists are usually the payload -> show contents when short
                vv_s = str(val)
                if len(vv_s) <= 48:
                    return vv_s

            try:
                # with underscore
                return f"\x1b[4m<{type(val).__name__}:{len(val)}>\x1b[0m"
            except TypeError: # pragma: no cover
                # with underscore
                return f"\x1b[4m'<{type(val).__name__}>\x1b[0m"

        col_widths = {field: get_display_width(field) for field in fields}
        matrix = []
        for key,(val,cdate,mdate,_mod_id) in data_rows:
            row_data = {field:'' for field in fields}
            if with_date:
                row_data['_date'] = _date = f'{cdate} {mdate}'
                col_widths['_date'] = max(col_widths['_date'], get_display_width(_date))

            row_data['_id'] = key_s = key if isinstance(key, str) else str(key)
            col_widths['_id'] = max(col_widths['_id'], get_display_width(key_s))
            if isinstance(val, dict):
                for field,vv in val.items():
                    if grouped and field == '_id':
                        field = '_ids' # keep the group value in the _id column
                    row_data[field] = vv_s = _format_cell(vv)
                    col_widths[field] = max(col_widths[field], get_display_width(vv_s))

            elif isinstance(val, (str, bytes, bytearray, int, float, bool)) or val is None:
                field = '__1__'
                row_data[field] = vv_s = _format_cell(val)
                col_widths[field] = max(col_widths[field], get_display_width(vv_s))

            elif hasattr(val, '__iter__'):
                for ii, vv in enumerate(val):
                    field = f'__V{ii+1}__'
                    row_data[field] = vv_s = _format_cell(vv)
                    col_widths[field] = max(col_widths[field], get_display_width(vv_s))

            matrix.append(row_data)

        _used_s = stats.get('used_s', 0.)
        n_loops = stats.get('loops', 0)
        n_records = stats.get('records', 0)
        ops = n_loops / max(_used_s, 1e-9)
        ops, o_unit = (ops / 1_000_000, 'M') if ops >= 1_000_000 else \
                        (ops / 1_000, 'K') if ops >= 1_000 else (ops, '')
        progress = 100. if n_loops >= n_records else (n_loops / n_records) * 100.
        used_s, unit = (_used_s, 's') if _used_s * 10 > 1. else \
                        (_used_s * 1_000, 'ms') if _used_s * 10_000 > 1. else \
                        (_used_s * 1_000_000, 'us')
        print_table(fields, matrix, f"\x1b[2mUsed:{used_s:.3f}{unit} | {ops:.3f}{o_unit}/s | {n_loops:,}/{n_records:,}({progress:.2f}%) -> #{len(data_rows):,}\x1b[0m")
        return {k:v[0] for k,v in data_rows}

    def sync(self, force:bool=False, with_group:bool=False) -> JDbReader:
        """Reload the in-memory key table from disk so it reflects changes
        made by other processes.

        Args:
            force (bool, optional): Drop all in-memory state first
                (see :meth:`unsync`) to force a full reload. Defaults to ``False``.
            with_group (bool, optional): Also sync every group database.
                Defaults to ``False``.

        Returns:
            JDbReader: ``self``, for call chaining.
        """
        with self.open(read_only=True) as fp:
            if force:
                self.unsync()

            io = self.io
            if len(self.key_table) != io.n_records: # pragma: no cover
                self.f_load_keys(fp)

            if with_group:
                io, fp, key_fp = self.f_get_fp(fp)
                for grp_name in io.group_iter(key_fp):
                    group_jdb = self.f_get_group(fp, grp_name)
                    if isinstance(group_jdb, JDbReader):
                        group_jdb.sync(force=force, with_group=True)

        return self

    def unsync(self, with_group:bool=False) -> JDbReader:
        """Drop the in-memory key table, file table, and value cache so the
        next access reloads everything from disk. No file content is changed.

        Args:
            with_group (bool, optional): Also unsync every group database.
                Defaults to ``False``.

        Returns:
            JDbReader: ``self``, for call chaining.
        """
        if not self.lock.acquire():
            raise RuntimeError

        try:
            io = self.io
            if with_group:
                with self.open(read_only=True) as fp:
                    io, fp, key_fp = self.f_get_fp(fp)
                    for grp_name in io.group_iter(key_fp):
                        group_jdb = self.f_get_group(fp, grp_name)
                        if isinstance(group_jdb, JDbReader):
                            group_jdb.unsync(with_group=True)

            self._cache.clear()
            io.key_table.clear()
            io.file_table.clear()
            io._n_records = io._n_lines = io.file_size = 0

        finally:
            self.lock.release()

        return self

    def load_table(self, force:bool=False) -> Tuple[Dict[str,int],Dict[int,int]]:
        """Load the key table and file table from disk (skipped when the
        in-memory copy is already up to date) and return both.

        Args:
            force (bool, optional): Rebuild the tables even if they appear
                up to date. Defaults to ``False``.

        Returns:
            Tuple[Dict[str, int], Dict[int, int]]: ``(key_table, file_table)`` —
            key -> row id, and VAL file id -> used size.
        """
        with self.open(read_only=True) as fp:
            self.f_load_keys(fp, force=force)
            return self.io.key_table, self.io.file_table

    def get_link(self, key:str, default_val:Any=None) -> Any:
        """Return the target name of a :attr:`JKeyFlag.LINK` record, unresolved.

        Use this to inspect a link instead of following it -- ``jdb[key]``
        always reads through to the target. A dangling link still reports its
        target here, which is how you tell "points nowhere" apart from
        "is not a link".

        Args:
            key (str): The record key. May be a ``'grp:::name'`` path, which is
                routed to that group the same way :meth:`JDb.set_link` routes it.
            default_val (Any, optional): Returned when ``key`` is missing or is
                not a link. Defaults to ``None``.

        Returns:
            Any: The target path -- a record name, a group name, or a
            ``'grp:::name'`` path relative to the database owning the link --
            or ``default_val``.

        Example:
            >>> jdb.set_link('latest', 'report/2026-08')
            True
            >>> jdb.get_link('latest')
            'report/2026-08'
            >>> jdb.get_link('report/2026-08', '-')       # not a link
            '-'
            >>> jdb.set_link('archive:::newest', '2026-08')
            True
            >>> jdb.get_link('archive:::newest')
            '2026-08'
        """
        key = str(key) if not isinstance(key, str) else key
        with self.open(read_only=True) as fp:
            idx = key.find(SEP_SYM)
            if idx >= 0:
                # the link lives inside the group, so ask the group
                grp_name = key[:idx]
                group_jdb = self.f_get_group(fp, grp_name)
                return group_jdb.get_link(key[idx+SEP_LEN:], default_val) if isinstance(group_jdb, JDbReader) else default_val

            io, fp, key_fp = self.f_get_fp(fp)
            key_table = io.key_table
            row = key_table.get(key, -1, fp=key_fp)
            if not io.n_records > row >= 0:
                return default_val

            _key, file_id, offset, row_size, val_size, _ver, _cdays, _mdays, _ttl, kflags = io.read_key(key_fp, row)
            if _key != key or not kflags & KF_LINK:
                return default_val

            return self._f_decode_value(fp, key, file_id, offset, row_size, val_size)

    def get_key_flags(self, key:Union[str,Any]=None) -> Dict[str,Tuple[int,Union[int,float]]]:
        """Read the :class:`JKeyFlag` bits stored on every record matching ``key``.

        Read-only and cheap: only KEY index rows are touched, values are never
        decoded. Records carrying :attr:`JKeyFlag.HIDDEN` are reported like any
        other -- hiding only affects the query APIs.

        Note the return shape differs from ``jdb.keys['name']``: this always
        yields a dict, even for a single key name, so one call site can handle
        every selector. Values are plain ints rather than :class:`JKeyFlag`, to
        stay comparable with the raw ``kflags`` field of a metadata tuple; wrap
        them yourself to test individual bits.

        Args:
            key (Union[str, Any], optional): Selector accepted by
                :meth:`JDbKey.item_iter` -- key name, ``'grp:::name'``, row
                index, version, slice, date, ``Condition``, ``re.Pattern``,
                callable or iterable. ``None`` matches every record.
                Defaults to None.

        Returns:
            Dict[str, Tuple[int, Union[int, float]]]: ``{key: (flags, ttl)}`` for
            every matched record. ``ttl`` counts days -- an ``int`` for a whole-day
            TTL, a ``float`` below ``1.0`` for a minute one -- and is ``0`` for a
            record without one.

        Example:
            >>> jdb.get_key_flags('audit/2026-08')
            {'audit/2026-08': (20, 0)}
            >>> JKeyFlag(jdb.get_key_flags('audit/2026-08')['audit/2026-08'][0])
            <JKeyFlag.APPEND_ONLY|NO_REVERT: 20>
        """
        has_SIGINT = self.file_lock.has_SIGINT
        matched_keys = {}
        for _key,(_row_id, _file_id, _offset, _row_size, _val_size, _ver, _cdays, _mdays, old_ttl, old_kflags, _mdate, _cdate) in self.keys.item_iter(key):
            if has_SIGINT():
                break

            matched_keys[_key] = (old_kflags,old_ttl)

        return matched_keys

    def get(self, key:str, \
            default_val:Any=None, \
            copy:bool=True, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> Any:
        """Safely fetch a value for a specific key, returning a default if not found.

        Args:
            key (str): The target key.
            default_val (Any, optional): Value to return upon missing key. Defaults to ``None``.
            copy (bool, optional): Retrieve a deep copy to prevent mutation. Defaults to ``True``.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Only
                :attr:`JKeyFlag.NO_FOLLOW` (``'n'``) is meaningful for a read: a
                :attr:`JKeyFlag.LINK` record then reads as the target path it
                stores instead of being followed. Unlike :meth:`get_link`, a
                record that is *not* a link still reads normally, which is the
                difference between ``O_NO_FOLLOW`` and ``readlink``. Defaults to None.

        Returns:
            Any: The stored value or the default value.

        Example:
            >>> jdb.set_link('latest', 'report/2026-08')
            True
            >>> jdb.get('latest')
            {'rows': 120}
            >>> jdb.get('latest', key_flags='n')
            'report/2026-08'
            >>> jdb.get('report/2026-08', key_flags='n')
            {'rows': 120}
        """
        with self.open(read_only=True) as fp:
            io = self.io
            key_table = io.key_table
            key_fp = fp[-1]
            row, kflags = key_table.get_both(key, fp=key_fp)
            if row < 0:
                return default_val

            try:
                transient, _key_flags = pop_transient_flags(key_flags)
                _cache = self._cache
                val = _cache.get(key, MISSING)
                if val is not MISSING and not kflags & KF_EXPIRE and not transient & KF_NO_FOLLOW:
                    _cache.move_to_end(key, last=True)
                    return deepcopy(val) if copy else val

                # f_read also answers "missing" for a record whose TTL has run out
                return self.f_read(fp, key, default_val, copy=copy, row=row, key_flags=transient)

            except KeyError: # pragma: no cover
                return default_val

    def get_cache(self, key:str, default_val:Any=None, copy:bool=False) -> Any:
        """
        Retrieve a value, checking the in-memory cache first to avoid disk
        I/O. A cache hit is returned without verifying against the file, so
        the value may be stale if another process modified the database -- and,
        for the same reason, a cached value is returned without checking the
        record's TTL. Use :meth:`get` when expiry has to be honoured.

        Args:
            key (str): The target key.
            default_val (Any, optional): Returned when the key is missing.
                Defaults to ``None``.
            copy (bool, optional): Return a deep copy of a cached value.
                Defaults to ``False``.

        Returns:
            Any: The value, or ``default_val``.
        """
        val = self._cache.get(key, MISSING)
        if val is not MISSING:
            return deepcopy(val) if copy else val

        io = self.io
        key_table = io.key_table
        if key not in key_table:
            n_records = io.n_records
            if not (n_records == 0 or n_records != len(key_table)):
                return default_val

        return self.get(key, default_val, copy=copy)

    def get_n(self, *records:str) -> Dict[str,Any]:
        """
        Retrieve multiple keys at once and pack them into a dictionary.
        Missing keys are silently skipped; calling with no arguments returns
        the whole database (see :meth:`get_all`).

        Args:
            *records (str): Keys to fetch. Each argument may be a string, any
                hashable (converted with ``str``), or an iterable of keys.

        Returns:
            Dict[str, Any]: A mapping of the found keys to their values.
        """
        keys = set()
        for key in records: # pragma: no cover
            if isinstance(key, str):
                keys.add(key)
            elif key.__hash__:
                keys.add(str(key))
            else:
                for kk in key:
                    keys.add(kk if isinstance(kk, str) else str(kk))

        if not keys:
            return self.get_all()

        data = {}
        with self.open(read_only=True) as fp:
            io = self.io
            f_read = self.f_read
            keys = set(keys).intersection(io.key_table)
            for key in keys:
                data[key] = f_read(fp, key, copy=False)

        return data

    def get_all(self, cache_only:bool=False) -> Dict[str,Any]:
        """
        Retrieve the entire database content into a single dictionary.

        Args:
            cache_only (bool, optional): If ``True``, records are read only to
                warm the in-memory cache (up to ``cache_limit``) and an
                **empty** dict is returned. Defaults to ``False``.

        Returns:
            Dict[str, Any]: A full ``{key: value}`` snapshot, or ``{}`` when
            ``cache_only=True``.
        """
        data = {}
        with self.open(read_only=True) as fp:
            io, fp, key_fp = self.f_get_fp(fp)
            f_read = self.f_read
            if cache_only:
                cache_limit = self._cache_limit
                _cache = self._cache
                for key,row in io.sorted_key_table_items(fp=key_fp):
                    if len(_cache) >= cache_limit >= 0:
                        break

                    f_read(fp, key, row=row, copy=False)
            else:
                for key,row in io.sorted_key_table_items(fp=key_fp):
                    data[key] = f_read(fp, key, row=row, copy=False)

            return data

    def get_dc(self, key:Any, data:Any, key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> bool:
        """Public wrapper around :meth:`f_read_dc` that opens the database itself.

        Args:
            key (Any): The record key, or a dataclass instance whose ``id`` is used.
            data (Any): The dataclass instance to fill.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Passed to
                :meth:`f_read_dc`. Defaults to None.

        Returns:
            bool: True if the record existed and ``data`` was filled.

        Example:
            >>> user = User(id='', name='')
            >>> jdb.get_dc('u1', user)
            True
            >>> jdb.get_dc(user, user) # refresh in place from its own id
            True
        """
        if not is_dc(data):
            raise TypeError(f'expected a dataclass instance, got {type(data).__name__}')

        if is_dc(key):
            key = str(getattr(key, 'id'))

        with self.open(read_only=True) as fp:
            return self.f_read_dc(fp, key if isinstance(key, str) else str(key), data, key_flags=key_flags)

    def check_version(self, version:int, max_version:Optional[int]=None, with_value:bool=False) -> dict:
        """Return the rows whose version (write-session id) falls within
        ``version <= ver <= max_version``, including dead/history rows.

        Args:
            version (int): Lowest version to include (clamped to 0).
            max_version (Optional[int], optional): Highest version to include.
                ``None`` means no upper bound. Defaults to ``None``.
            with_value (bool, optional): Also decode and append each row's
                value. Defaults to ``False``.

        Returns:
            dict: ``{row_id: [key, file_id, offset, row_size, val_size, ver,
            cdays, mdays, ttl, kflags, is_active(, value)]}`` — see :meth:`f_read_version`.
        """
        with self.open(read_only=True) as fp:
            return self.f_read_version(fp, version=version, max_version=max_version, with_value=with_value)

    def check_row(self, row_id:int=0, with_value:bool=False) -> Optional[tuple]:
        """Read one row's stored metadata (and optionally its value) by row
        index, including dead/history rows.

        Args:
            row_id (int, optional): Row index; negative counts from the end of
                the active records. Defaults to ``0``.
            with_value (bool, optional): Also decode and append the row's
                value. Defaults to ``False``.

        Returns:
            Optional[tuple]: ``(key, file_id, offset, row_size, val_size, ver,
            cdays, mdays, ttl, kflags, is_active(, value))``, or ``None`` if
            ``row_id`` is out of range.
        """
        with self.open(read_only=True) as fp:
            return self.f_read_row(fp, row_id, with_value)

    def history(self, key:str, limit:int=0, with_value:bool=False, show:bool=False) -> List[dict]:
        """Return every stored version of ``key``, newest first.

        The live record comes first (when the key still exists), followed by
        each superseded version still parked in the index's dead region. A
        version survives only while :attr:`JFlag.REVERT` is active and the row
        has not been reclaimed by :meth:`JDb.recycle` or by a later write
        needing its space, so this is a *best-effort* audit trail, not a
        write-ahead log: treat a missing version as expected, never as
        corruption.

        With the default ``min_safe=0`` a write to *any* key can reclaim the row
        holding another key's previous version, so on a busy database this often
        returns the live record alone. Construct the database with
        ``min_safe=N`` to hold N index rows back from reuse and keep that many
        versions reachable.

        Args:
            key (str): The record key. Non-``str`` keys are stringified, as
                everywhere else in the API.
            limit (int, optional): Keep only the ``limit`` newest versions.
                ``0`` (the default) returns all of them.
            with_value (bool, optional): Also decode each version's stored
                value into the ``'value'`` field. The read bypasses the LRU
                cache -- a history row must never be served the current value
                -- and never follows a :attr:`JKeyFlag.LINK`, so a link's
                history shows the target paths it pointed at. A row that can no
                longer be decoded yields the :data:`MISSING` sentinel instead of
                raising. Defaults to ``False``.
            show (bool, optional): Also print the versions as a console table.
                The columns are ``ver``, ``row``, ``live``, ``created``,
                ``modified``, ``flags``, ``TTL`` and ``size`` -- plus ``value``
                (truncated to 32 characters) when ``with_value`` is set.
                ``created``/``modified`` are rendered from ``cdays``/``mdays``,
                and ``size`` shows ``file_id@offset+val_size/row_size`` for a
                VAL-file row, or just ``val_size`` for one packed inline.
                Defaults to ``False``.

        Returns:
            List[dict]: One dict per version, newest first, each holding
            ``row``, ``key``, ``file_id``, ``offset``, ``row_size``,
            ``val_size``, ``ver``, ``cdays``, ``mdays``, ``ttl``,
            ``key_flags`` and ``live`` -- plus ``value`` when ``with_value``
            is set. An unknown or empty key returns ``[]``.

            ``ver`` is what :meth:`JDb.revert`, :meth:`JDb.unmodify` and
            :meth:`JDb.unremove` accept as ``version=``, so a row listed here
            can be restored by name.

            ``live`` is True for the record ``jdb[key]`` reads today and False
            for every parked version. A deleted key therefore has *no* live
            entry: its newest version is the value it held when it was removed,
            but nothing in the index marks that row as the deletion, so a key
            that was deleted and later written again reports the old deletion
            row like any other past version.

        Example:
            >>> jdb = JDb('fruit.jdb') # JFlag.REVERT is what parks the old row
            >>> jdb['apple'] = 'red'
            >>> jdb['apple'] = 'green'
            >>> jdb['apple'] = 'blue'
            >>> versions = jdb.history('apple', with_value=True, show=True)
                history[apple]
                ╔═════╤═════╤══════╤════════════╤════════════╤═══════╤═════╤══════╤═══════╗
                ║ ver │ row │ live │ created    │ modified   │ flags │ TTL │ size │ value ║
                ╟─────┼─────┼──────┼────────────┼────────────┼───────┼─────┼──────┼───────╢
                ║ 2   │ 0   │ YES  │ 2026-08-20 │ 2026-08-20 │       │     │ 5    │ blue  ║
                ║ 2   │ 1   │ NO   │ 2026-08-20 │ 2026-08-20 │       │     │ 6    │ green ║
                ╚═════╧═════╧══════╧════════════╧════════════╧═══════╧═════╧══════╧═══════╝
            >>> [(v['live'], v['value']) for v in versions]
            [(True, 'blue'), (False, 'green')]

            Only two versions come back: ``'red'``'s row was already reclaimed
            to make room for a later write, which is the best-effort rule above
            in action rather than a fault.
        """
        key = key if isinstance(key, str) else str(key)
        with self.open(read_only=True) as fp:
            rows = self.f_history(fp, key, limit=limit, with_value=with_value)

        if show:
            fields = ['ver', 'row', 'live', 'created', 'modified', 'flags', 'TTL', 'size']
            if with_value:
                fields.append('value')

            max_width = 32
            matrix = []
            for item in rows:
                is_live = item['live']
                ttl = item['ttl']
                row_size = item["row_size"]
                val_size = item["val_size"]
                key_flags = item['key_flags']
                row_data = {
                    'ver':      f'\x1b[93m{item["ver"]}\x1b[0m',
                    'row':      f'\x1b[93m{item["row"]}\x1b[0m',
                    'live':    '\x1b[92mYES\x1b[0m' if is_live else '\x1b[91mNO\x1b[0m',
                    'created':  str(THE_1ST_DATE + timedelta(days=item['cdays'])),
                    'modified': str(THE_1ST_DATE + timedelta(days=item['mdays'])),
                    'flags':    str(JKeyFlag(item['key_flags'])) if key_flags > 0 else '',
                    'TTL':      '' if ttl <= 0 else f'\x1b[93m{ttl}\x1b[0m',
                    'size':     f'{item["file_id"]}@{item["offset"]:,}+{val_size:,}/{row_size:,}' if row_size > 0 else f'{val_size:,}'
                }

                if with_value:
                    val = item['value']
                    if val is MISSING: # pragma: no cover
                        text = '\x1b[91m<unreadable>\x1b[0m'
                    elif isinstance(val, JDbBase): # pragma: no cover
                        # a group: never render the child database inline
                        text = f'\x1b[4m<{type(val).__name__}:{len(val)}>\x1b[0m'
                    else:
                        text = val if isinstance(val, str) else repr(val)
                        text = text.replace('\n', ' ').replace('\r', ' ')
                        text = text if len(text) <= max_width else f'{text[:max_width-3]}...'
                    row_data['value'] = text
                matrix.append(row_data)

            title = f'\x1b[1m\x1b[96mhistory[{key}]\x1b[0m'
            print_table(fields, matrix, f'\x1b[2m-> #{len(rows):,} version(s)\x1b[0m', title=title)

        return rows

    def get_bytes(self, key:str) -> bytes:
        """Return a value's serialized (and, when compression is enabled,
        compressed) bytes without deserializing. Small values packed inline in
        the KEY row are re-serialized on the fly.

        Args:
            key (str): The record key.

        Returns:
            bytes: The stored payload, or ``b''`` if the key is not found.
        """
        with self.open(read_only=True) as fp:
            return self.f_read_bytes(fp, key)

    def check_status(self, keys:dict) -> Dict[str,Tuple[str,int]]:
        """Compare keys against known versions and report what changed.

        Args:
            keys (dict): ``{key: last_known_version}``. A ``None`` version just
                fetches the current status/version. The special key ``''``
                reports every active record whose version is >= the given
                version as ``('+', ver)`` (new or modified).

        Returns:
            Dict[str, Tuple[str, int]]: ``{key: (status, version)}`` where
            status is ``''`` = unchanged (or current version when the input
            version was ``None``), ``'!'`` = changed, ``'-'`` = deleted,
            ``'x'`` = does not exist, ``'+'`` = new/modified (only from the
            ``''`` query).
        """
        status = {}
        with self.open(read_only=True) as fp_dict:
            io, fp_dict, key_fp = self.f_get_fp(fp_dict)
            f_read_status = self.f_read_status

            for key,ver in keys.items():
                if key == '':
                    if ver is None: # pragma: no cover
                        ver = io._sync_id

                    max_ver = io.sync_id
                    for (_key, _f, _o, _r, _v, _ver, _cd, _md, _tl, _kf) in io.KEY_iter(key_fp, 0, io.n_records):
                        if max_ver >= _ver >= ver:
                            if _key not in status:
                                status[_key] = ('+', _ver)
                else:
                    status[key] = f_read_status(fp_dict, key, ver)

        return status

    def is_latest(self) -> bool:
        """Check whether the in-memory state matches the file on disk (same
        header counters and file size), i.e. no other process has modified
        the database since it was last loaded.

        Returns:
            bool: ``True`` if the in-memory state is current.
        """
        with self.KEY_fopen():
            if self.io.is_updated():
                fsize = self.files_obj.KEY_size()
                return fsize == self.io.file_size

        return False

    def get_group(self, name:str) -> Optional[JDbReader]:
        """Get the group database registered under ``name``. A group is either
        a group (see :meth:`get_group`) or an external database whose KEY file
        path is stored as the record's value.

        Args:
            name (str): Group name (a key of this database).

        Returns:
            Optional[JDbReader]: The group database, or ``None`` if ``name``
            is not a group or its file no longer exists.
        """
        with self.open(read_only=True) as fp:
            return self.f_get_group(fp, name)

    def f_get_group(self, fp_dict:Dict[int,IO], key:str) -> Optional[JDbReader]:
        """Internal :meth:`get_group` — resolve a group database using an
        already-open file-pointer table (must be called inside :meth:`open`).
        The resolved instance is cached in ``io.groups``.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table
                (or a raw KEY file pointer).
            key (str): Group name.

        Returns:
            Optional[JDbReader]: The group database, or ``None`` if ``key`` is
            not a group.
        """
        io = self.io
        group = io.groups.get(key, None)
        if isinstance(group, JDbReader):
            return group

        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        key_table = io.key_table
        row = key_table.get(key, -1, fp=key_fp)
        if io.n_records > row >= 0:
            _key, file_id, offset, row_size, val_size, _ver, _cdays, _mdays, _ttl, kflags = io.read_key(key_fp, row)
            if _key == key and kflags & KF_GROUP:
                group = self.f_decode_value(fp_dict, key, file_id, offset, row_size, val_size, kflags, update_cache=False, copy=False)
                if isinstance(group, JDbReader):
                    return group

        return None

    def f_link_step(self, fp_dict:Dict[int,IO], key:str, target:str) -> tuple:
        """Internal: resolve ONE component of a link target path.

        A target is resolved relative to the database that owns the link, and
        may name a plain record, a group, or a record inside a group
        (``'grp:::name'``, nested to any depth).

        Args:
            fp_dict (Dict[int, IO]): Open file handles of *this* database.
            key (str): The link's own key, for error messages.
            target (str): The remaining target path.

        Returns:
            tuple: One of

            * ``('value', name, row_info)`` -- the leaf lives here; ``row_info``
              is the raw ``read_key`` tuple.
            * ``('group', group_jdb, None)`` -- the target names a group, i.e.
              this is a link to a folder.
            * ``('descend', group_jdb, rest)`` -- continue resolving ``rest``
              inside ``group_jdb``.

        Raises:
            JKeyError: If the component does not exist (a dangling link).
            JTypeError: If the component is itself a link (links never nest), or
                a non-final component is not a group.
        """
        if not isinstance(target, str):
            raise JTypeError(f'link[{key}] does not store a target name')

        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        key_table = io.key_table
        idx = target.find(SEP_SYM)
        name = target if idx < 0 else target[:idx]
        row = key_table.get(name, -1, fp=key_fp)
        if not io.n_records > row >= 0:
            raise JKeyError(f'link[{key}] is dangling: target[{target}] does not exist')

        _key, _file_id, _offset, _size, _vsize, _ver, _cdays, _mdays, _ttl, kflags = row_info = io.read_key(key_fp, row)
        if kflags & KF_LINK:
            # links never nest
            raise JTypeError(f'link[{key}] points at another link[{name}]')

        if kflags & KF_GROUP:
            group_jdb = self.f_get_group(fp_dict, name)
            if not isinstance(group_jdb, JDbReader): # pragma: no cover
                raise JTypeError(f'link[{key}] target[{name}] is an invalid group')

            return ('group', group_jdb, None) if idx < 0 else ('descend', group_jdb, target[idx+SEP_LEN:])

        if idx >= 0:
            raise JTypeError(f'link[{key}] target[{name}] is not a group')

        return 'value', name, row_info

    def f_link_read(self, fp_dict:Dict[int,IO], key:str, target:str, copy:bool=False) -> Any:
        """Internal: read the value a link points at.

        Args:
            fp_dict (Dict[int, IO]): Open file handles of *this* database.
            key (str): The link's own key, for error messages.
            target (str): The target path, relative to this database.
            copy (bool, optional): Return a deep copy. Defaults to ``False``.

        Returns:
            Any: The target's value, the group :class:`JDbReader` when the link
            points at a folder, or ``None`` when the link is dangling.
        """
        try:
            kind, group, rest = self.f_link_step(fp_dict, key, target)
        except JKeyError:
            # dangling: the target was removed. The link itself is still a valid
            # record, so it reads as None rather than raising -- use get_link()
            # to tell "points nowhere" apart from "stores None".
            return None

        if kind == 'group':
            return group

        if kind == 'descend':
            with group.open(read_only=True) as grp_fp:
                return group.f_link_read(grp_fp, key, rest, copy=copy)

        _key, file_id, offset, row_size, val_size, _ver, _cdays, _mdays, _ttl, kflags = rest
        return self.f_decode_value(fp_dict, group, file_id, offset, row_size, val_size, kflags, update_cache=True, copy=copy, follow_link=False)

    def f_link_read_with_bytes(self, fp_dict:Dict[int,IO], key:str, target:str) -> Tuple[Any, bytes]:
        """Internal: :meth:`f_read_with_bytes` through a link.

        Args:
            fp_dict (Dict[int, IO]): Open file handles of *this* database.
            key (str): The link's own key, for error messages.
            target (str): The target path, relative to this database.

        Returns:
            Tuple[Any, bytes]: ``(value, serialized_bytes)``; the bytes are
            ``None`` when the link points at a folder, and both are ``None``
            when the link is dangling.
        """
        try:
            kind, group, rest = self.f_link_step(fp_dict, key, target)
        except JKeyError:
            # dangling: reads as None, so queries see it as a None-valued record
            return None, None

        if kind == 'group':
            return group, None

        if kind == 'descend':
            with group.open(read_only=True) as grp_fp:
                return group.f_link_read_with_bytes(grp_fp, key, rest)

        return self.f_read_with_bytes(fp_dict, group)

    def _f_decode_value(self, fp_dict:Dict[int,IO], key:str, \
            file_id:int, offset:int, row_size:int, val_size:int) -> Any:
        """Internal: read the target path stored in a :attr:`JKeyFlag.LINK` row.

        Does not resolve the target or check that it still exists -- a dangling
        link still reports the path it points at.

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The link's own key, used for decoding.
            file_id (int): The row's file id (or type id for a header row).
            offset (int): The row's VAL offset (or packed value for a header row).
            row_size (int): The row's VAL size; ``0`` for a header row.
            val_size (int): The decoded value size.

        Returns:
            str: The target path, e.g. ``'report'``, ``'archive'`` (a group) or
            ``'archive:::2026-08'``.

        Raises:
            JTypeError: If the stored value is not a string, which means the
                row's LINK bit disagrees with its value.
        """
        if row_size == 0:
            return self._decode_row(file_id, offset, key, val_size)

        val_fp, __i, __o = self.f_get_val_fp(fp_dict, file_id)
        return self.io.read_value(val_fp, offset, row_size, val_size)

    def f_decode_value(self, fp_dict:Dict[int,IO], key:str, \
                file_id:int, offset:int, row_size:int, val_size:int, key_flags:int, \
                update_cache:bool=True, \
                copy:bool=False, \
                follow_link:bool=True) -> Any:
        """Turn a located KEY row into the value it stands for, through the read cache.

        This is the one place a stored row becomes a Python object, so every
        value-shaped :class:`JKeyFlag` is honoured here rather than at the call
        sites:

        * :attr:`JKeyFlag.LINK` -- the stored target path is resolved through
          :meth:`f_link_read` and the *target's* value is returned. With
          ``follow_link=False`` the path itself is returned instead, and it is
          evicted from the cache and never stored under the link's own key, so a
          NO_FOLLOW read can never be served to a later following read.
        * :attr:`JKeyFlag.GROUP` -- the child :class:`JDbReader` is returned,
          opened and attached on first touch. Groups live in ``io.groups``, not
          in the value cache.
        * :attr:`JKeyFlag.NO_CACHE` -- the record is evicted and the read
          bypasses the cache in both directions.

        Where the bytes come from is decided by ``row_size``: ``0`` means the
        value is packed into the KEY row itself, anything else means it lives in
        the VAL file named by ``file_id``.

        Args:
            fp_dict (Dict[int, IO]): Open file handles.
            key (str): The record's key, used for decoding, cache lookup and
                link resolution.
            file_id (int): The row's file id (or type id for a header row).
            offset (int): The row's VAL offset (or packed value for a header row).
            row_size (int): The row's VAL size; ``0`` for a header row.
            val_size (int): The decoded value size.
            key_flags (int): The row's stored :class:`JKeyFlag` bits.
            update_cache (bool, optional): Store a freshly decoded value and move
                a cache hit to the MRU end. ``False`` reads without disturbing the
                eviction order, which is what a bulk sweep wants. Defaults to True.
            copy (bool, optional): Return a deep copy instead of the cached
                object, so a caller may mutate it freely. Ignored when the value
                did not come from the cache -- nothing else holds a reference to
                a freshly decoded object. Defaults to False.
            follow_link (bool, optional): Resolve a :attr:`JKeyFlag.LINK` to its
                target. Defaults to True.

        Returns:
            Any: The decoded value; a :class:`JDbReader` for a group, or the
            target path for a link read with ``follow_link=False``.

        Raises:
            JTypeError: If the row cannot be decoded, or a ``GROUP`` row does not
                resolve to a child database.
        """
        if (key_flags & KF_LINK) and follow_link:
            if row_size == 0:
                target = self._decode_row(file_id, offset, key, val_size)
            else:
                val_fp, __i, __o = self.f_get_val_fp(fp_dict, file_id)
                target = self.io.read_value(val_fp, offset, row_size, val_size)

            return self.f_link_read(fp_dict, key, target, copy=copy)

        # NO_FOLLOW yields the target path, which must never be cached under the link's key
        if (key_flags & KF_LINK) and not follow_link:
            self._cache.pop(key, None)
            key_flags |= KF_NO_CACHE

        if key_flags & KF_NO_CACHE:
            self._cache.pop(key, None)
            with_cache = update_cache = False
        else:
            with_cache = self._cache_limit != 0

        val = self._cache.get(key, MISSING) if with_cache else MISSING
        if val is MISSING:
            io = self.io
            try:
                if key_flags & KF_GROUP:
                    groups = io.groups
                    group_jdb = groups.get(key, None)
                    if not isinstance(group_jdb, JDbReader):
                        if row_size == 0 or isinstance(self.files_obj, JNetFiles):
                            group_jdb = self.create_jdb(KEY_file=self.files_obj.add_group(key))
                        else:
                            val_fp, __i, __o = self.f_get_val_fp(fp_dict, file_id)
                            path = io.read_value(val_fp, offset, row_size, val_size)
                            if isinstance(path, str):
                                group_jdb = self.create_jdb(KEY_file=path)

                        if not isinstance(group_jdb, JDbReader):
                            raise JTypeError(f'invalid group {key}')

                        group_jdb = self._set_group(key, group_jdb)

                    return group_jdb

                if row_size == 0:
                    val = self._decode_row(file_id, offset, key, val_size)
                else:
                    val_fp, __i, __o = self.f_get_val_fp(fp_dict, file_id)
                    val = io.read_value(val_fp, offset, row_size, val_size)

                if update_cache and with_cache:
                    self._update_cache(key, val, copy=False, key_flags=key_flags)

            except Exception as e:
                raise JTypeError from e

        elif update_cache:
            self._cache.move_to_end(key, last=True)

        return deepcopy(val) if copy and with_cache else val

    def f_read_row(self, fp_dict:Dict[int,IO], row_id:int, with_value:bool=False) -> Optional[tuple]:
        """Internal :meth:`check_row` — read one row's stored metadata (and
        optionally its value) by row index, including dead/history rows.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            row_id (int): Row index; negative counts from the end of the
                active records.
            with_value (bool, optional): Also decode and append the row's
                value. Defaults to ``False``.

        Returns:
            Optional[tuple]: ``(key, file_id, offset, row_size, val_size, ver,
            cdays, mdays, ttl, kflags, is_active(, value))`` where ``is_active`` is ``True`` for a
            live record and ``False`` for a dead/history row, or ``None`` if
            ``row_id`` is out of range.
        """
        io, fp_dict, key_fp = self.f_get_fp(fp_dict)

        # [Case A] -------------------------------------
        if row_id < 0:
            row_id = io.n_records + row_id

        if io.n_lines > row_id >= 0:
            # [Case B] -------------------------------------
            key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags = io.read_key(key_fp, row_id)
            is_active = row_id < io.n_records
            if with_value:
                # a dead row holds an OLD value
                val = self.f_decode_value(fp_dict, key, file_id, offset, row_size, val_size, kflags, update_cache=True, copy=False) \
                        if is_active else self.f_row_value(fp_dict, key, file_id, offset, row_size, val_size)
                return key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, is_active, val

            return key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, is_active

        # [Case C] -------------------------------------
        return None

    def f_read_version(self, fp_dict:Dict[int,IO], version:int, \
            max_version:Optional[int]=None, \
            with_value:bool=False) -> Dict[str,list]:
        """Internal :meth:`check_version` — return every row (active and
        dead/history) whose version satisfies ``version <= ver <= max_version``.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            version (int): Lowest version to include (clamped to 0).
            max_version (Optional[int], optional): Highest version to include.
                ``None`` means no upper bound. Defaults to ``None``.
            with_value (bool, optional): Also decode and append each row's
                value. Defaults to ``False``.

        Returns:
            Dict[int, list]: ``{row_id: [key, file_id, offset, row_size,
            val_size, ver, cdays, mdays, ttl, kflags, is_active(, value)]}``.
        """
        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        if max_version is None:
            max_version = io.n_lines

        version = max(version, 0)
        matched_list = {}
        f_decode_value = self.f_decode_value
        f_row_value = self.f_row_value
        n_records = io.n_records
        row_id = 0
        for (key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags) in io.KEY_iter(key_fp, row_id, io.n_lines):
            if max_version >= ver >= version:
                is_active = row_id < n_records
                data = [key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, is_active]
                if with_value:
                    # see f_read_row(): only the live row may go through the cache
                    val = f_decode_value(fp_dict, key, file_id, offset, row_size, val_size, kflags, update_cache=True, copy=False) \
                            if is_active else f_row_value(fp_dict, key, file_id, offset, row_size, val_size)
                    data.append(val)

                matched_list[row_id] = data
            row_id += 1

        return matched_list

    def f_row_value(self, fp_dict:Dict[int,IO], key:str, file_id:int, offset:int, row_size:int, val_size:int) -> Any:
        """Decode one KEY row's stored value straight from the index/VAL bytes.

        Unlike :meth:`f_decode_value` this never consults or fills the LRU
        cache and never follows a :attr:`JKeyFlag.LINK`. Both matter for a
        history row: the cache is keyed by ``key``, so a cached *current*
        value would otherwise be handed back in place of the older one.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            key (str): The record key (only used to resolve an inline group row).
            file_id (int): The VAL file id, or the inline type id when ``row_size`` is 0.
            offset (int): The value's offset in the VAL file, or the inline payload.
            row_size (int): The reserved byte length; ``0`` means the value is
                packed inside the KEY row.
            val_size (int): The value's serialized byte length.

        Returns:
            Any: The decoded value, or the :data:`MISSING` sentinel when the
            row can no longer be decoded (a reclaimed or truncated history row).
        """
        try:
            if row_size == 0:
                return self._decode_row(file_id, offset, key, val_size)

            val_fp, __i, __o = self.f_get_val_fp(fp_dict, file_id)
            return self.io.read_value(val_fp, offset, row_size, val_size)

        except Exception: # pylint: disable=broad-except # pragma: no cover
            return MISSING

    def f_history(self, fp_dict:Dict[int,IO], key:str, limit:int=0, with_value:bool=False) -> List[dict]:
        """Internal :meth:`history` — collect every stored version of ``key``, newest first.

        The live row is fetched through the key table in O(1); the parked
        versions cost one scan of the dead region ``[n_records, n_lines)``.
        Rows are ordered by ``ver`` descending, with the live row winning the
        tie it shares with the version it just superseded.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            key (str): The record key.
            limit (int, optional): Keep only the ``limit`` newest versions.
                ``0`` means all. Defaults to ``0``.
            with_value (bool, optional): Also decode each version's value via
                :meth:`f_row_value`. Defaults to ``False``.

        Returns:
            List[dict]: The version records — see :meth:`history` for the
            field list. An unknown or empty key returns ``[]``.
        """
        key = key if isinstance(key, str) else str(key)
        if not key:
            return []

        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        n_records = io.n_records
        live_row = io.key_table.get(key, -1, fp=key_fp)
        live_row = live_row if n_records > live_row >= 0 else -1
        rows = [(live_row, io.read_key(key_fp, live_row))] if live_row >= 0 else []
        row_id = n_records
        for info in io.KEY_iter(key_fp, n_records, io.n_lines):
            if info[0] == key:
                rows.append((row_id, info))

            row_id += 1

        rows.sort(key=lambda item: (live_row != item[0], -item[1][5], item[0]))
        if rows and limit > 0:
            del rows[limit:]

        history = []
        f_row_value = self.f_row_value
        for _idx,(row_id, info) in enumerate(rows):
            _key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags = info
            is_live = row_id == live_row
            item = {
                'row':       row_id,
                'key':       key,
                'file_id':   file_id,
                'offset':    offset,
                'row_size':  row_size,
                'val_size':  val_size,
                'ver':       ver,
                'cdays':     cdays,
                'mdays':     mdays,
                'ttl':       ttl,
                'key_flags': kflags,
                'live':      is_live,
            }
            if with_value:
                item['value'] = f_row_value(fp_dict, key, file_id, offset, row_size, val_size)

            history.append(item)

        return history

    def f_read_bytes(self, fp_dict:Dict[int,IO], key:str) -> bytes:
        """Internal :meth:`get_bytes` — return a value's serialized (and, when
        compression is enabled, compressed) bytes without deserializing.
        Values packed inline in the KEY row are re-serialized on the fly.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            key (str): The record key.

        Returns:
            bytes: The stored payload, or ``b''`` if the key does not exist.
        """
        if not isinstance(key, str): # pragma: no cover
            key = str(key)

        io = self.io
        key_fp = fp_dict[-1]
        key_table = io.key_table
        row = key_table.get(key, -1, fp=key_fp)
        if not io.n_records > row >= 0:
            return b''

        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        _key, file_id, offset, row_size, val_size, _ver, _cdays, _mdays, _ttl, _kflags = io.read_key(key_fp, row)
        if _kflags & KF_GROUP: # pragma: no cover
            io.groups.setdefault(_key, None)

        if row_size == 0:
            val = self._decode_row(file_id, offset, key, val_size)
            return io.dumps_with_zip(val)

        val_fp, __i, __o  = self.f_get_val_fp(fp_dict, file_id)
        return io.read_bytes(val_fp, offset, row_size, val_size)

    def f_read_with_bytes(self, fp_dict:Dict[int,IO], key:str) -> Tuple[Any, bytes]:
        """Read a value together with its serialized (decompressed) bytes,
        so callers can match byte-level rules without re-serializing.

        Args:
            fp_dict (Optional[Dict[int, IO]]): The thread's open file-pointer
                table; ``None`` looks up the current thread's table.
            key (str): The record key. Raises ``JKeyError`` when missing.

        Returns:
            Tuple[Any, bytes]: ``(value, serialized_bytes)``. For a group
            record the bytes are ``None`` and the value is the group
            :class:`JDbReader`.
        """
        if not isinstance(key, str): # pragma: no cover
            key = str(key)

        io = self.io
        key_fp = fp_dict[-1]
        key_table = io.key_table
        row = key_table.get(key, -1, fp=key_fp)
        if not io.n_records > row >= 0: # pragma: no cover
            raise JKeyError(key)

        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        _key, file_id, offset, row_size, val_size, _ver, _cdays, _mdays, _ttl, kflags = io.read_key(key_fp, row)
        if kflags & KF_GROUP:
            group = self.f_get_group(fp_dict, _key)
            return group, None

        if kflags & KF_LINK:
            target = self._f_decode_value(fp_dict, _key, file_id, offset, row_size, val_size)
            return self.f_link_read_with_bytes(fp_dict, _key, target)

        if row_size == 0:
            val = self._decode_row(file_id, offset, key, val_size)
            val_bytes = io.VAL_dumps(val) # without zip
            return val, val_bytes

        val_fp, __i, __o  = self.f_get_val_fp(fp_dict, file_id)
        val_fp.seek(offset)
        val_bytes, zip_type = (val_fp.read(val_size), -(io.zip_type+1)) if val_size > 0 else \
                            (val_fp.read(row_size), io.zip_type)

        if not val_bytes: # pragma: no cover
            raise ValueError

        val_bytes = io.unzip(val_bytes, zip_type=zip_type)
        val = io.VAL_loads(val_bytes)
        return val, val_bytes

    def f_read_dc(self, fp_dict:Dict[int,IO], key:str, data:Any, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> bool:
        """Read one record and populate every member of an existing dataclass instance.

        The stored value is a plain ``dict`` (as written by :meth:`JDb.f_write_dc`);
        each field is rebuilt according to the dataclass' type annotations, and
        ``key`` is written back to the ``id`` field. ``data`` is filled *in place*
        via ``object.__setattr__``, so ``frozen=True`` dataclasses work and one
        instance can be reused as a read buffer across a loop -- no allocation
        per record.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            key (str): The record key (the value of the dataclass' ``id`` field).
            data (Any): The dataclass instance to fill.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Passed
                through to :meth:`f_read`; only :attr:`JKeyFlag.NO_FOLLOW` is
                meaningful. Defaults to None.

        Returns:
            bool: True if the record existed and ``data`` was filled; False if the
            key is missing or expired.

        Raises:
            JTypeError: If ``data`` is not a dataclass instance.
            JValueError: If the stored record is not a ``dict``, or a field cannot
                be coerced into its annotated type.

        Example:
            >>> user = User(id='', name='')
            >>> with jdb.open() as fp:
            ...     jdb.f_read_dc(fp, 'u1', user)
            True
        """
        if not is_dc(data):
            raise JTypeError(f'expected a dataclass instance, got {type(data).__name__}')

        doc = self.f_read(fp_dict, key, default_val=None, copy=False, key_flags=key_flags)
        if doc is None:
            return False

        dc_fill(data, doc, key=key)
        return True

    def f_read(self, fp_dict:Dict[int,IO], key:Optional[str], \
            default_val:Optional[Any]=None, \
            row:Optional[int]=None, \
            copy:bool=True, \
            key_flags:Optional[Union[str,int,JKeyFlag]]=None) -> Any:
        """Low-level read of a single record, preferring the in-memory cache
        over disk (must be called inside :meth:`open`).

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            key (Optional[str]): The record key (non-strings are converted).
            default_val (Optional[Any], optional): Returned when the key is
                missing; pass the internal ``MISSING`` sentinel to raise
                ``JKeyError`` instead. Defaults to ``None``.
            row (Optional[int], optional): The key's known row id, to skip the
                key-table lookup. Defaults to ``None``.
            copy (bool, optional): Return a deep copy when the value comes
                from (or enters) the cache. Defaults to ``True``.
            key_flags (Optional[Union[str, int, JKeyFlag]], optional): Only
                :attr:`JKeyFlag.NO_FOLLOW` (``'n'``) is meaningful here: a
                :attr:`JKeyFlag.LINK` record then reads as its own target path
                instead of being followed, and neither the path nor the target
                enters the cache. Every other bit is ignored, since a read
                stores nothing. Defaults to None.

        Returns:
            Any: The deserialized value, or ``default_val``.

        Note:
            An expired record (:attr:`JKeyFlag.EXPIRE` set and its TTL run out)
            reads as missing. Nothing is deleted *here* -- a read may hold only
            a read-only handle -- but the row is queued on the calling thread
            and :meth:`open` drops it on the way out, if the database is
            writable. On a :class:`JDbReader` the queue is simply discarded.
        """
        key = str(key) if not isinstance(key, str) else key
        transient, _key_flags = pop_transient_flags(key_flags)
        io = self.io
        key_table = io.key_table
        key_fp = fp_dict[-1] if fp_dict is not None else None
        _cache = self._cache
        _row, kflags = key_table.get_both(key, fp=key_fp) if (_cache or row is None) else (-1, 0)
        # Priority: cache > file
        val = _cache.get(key, MISSING)
        if val is not MISSING and not kflags & KF_EXPIRE and not transient & KF_NO_FOLLOW:
            if row is None or _row == row:
                _cache.move_to_end(key, last=True)
                return deepcopy(val) if copy else val

        if row is None:
            row = _row
            if row < 0:
                if default_val is not MISSING:
                    return default_val
                raise JKeyError(key)

        if row >= io.n_records: # pragma: no cover
            key_table.pop(key, fp=key_fp)
            if default_val is not MISSING:
                return default_val

            raise JKeyError(key)

        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        _key, file_id, offset, row_size, val_size, _ver, _cdays, mdays, ttl, kflags = io.read_key(key_fp, row)
        if ttl and (io.days > mdays + ttl if ttl >= 1 else io.live_now - HALF_MIN_DAYS > mdays + ttl):
            thd = self.th_table.get(get_ident(), None) # absent only outside open()
            if thd is not None:
                thd['expired'].append((row, _key))

            _cache.pop(key, None) # a stale value must not outlive the record
            if default_val is not MISSING:
                return default_val

            raise JKeyError(key)

        # on a record that is not a link NO_FOLLOW is a no-op, cache included
        can_follow = not (transient & KF_NO_FOLLOW and kflags & KF_LINK)
        return self.f_decode_value(fp_dict, _key, file_id, offset, row_size, val_size, kflags, update_cache=can_follow, copy=copy, follow_link=can_follow)

    def f_load_keys(self, fp_dict:Dict[int,IO], force:bool=False):
        """Load the key table from the KEY file into memory, opening the file
        (or creating a fresh one) if needed. The load is skipped when the
        in-memory copy is already up to date, unless ``force`` is set.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            force (bool, optional): Reload even if the in-memory copy appears
                up to date. Defaults to ``False``.
        """
        key_fp = fp_dict.get(-1, None)
        if key_fp is None:
            files_obj = self.files_obj
            try:
                key_fp = fp_dict[-1] = files_obj.KEY_open('rb+', buffering=KEY_FILE_BUF_SIZE)

            except FileNotFoundError: # pragma: no cover
                io, key_fp = self._init_KEY()
                fp_dict[-1] = key_fp
        else:
            key_fp.seek(0)

        io = self.io.read_header(key_fp)
        if force or not io.is_updated():
            io.load_keys(key_fp, force=force)
            self._cache.clear()
            self.fsize = io.file_size

    def f_find_keys(self, fp_dict:Dict[int,IO], pattern:Union[str,Pattern], **kwargs) -> Set[str]:
        """Return every key matching a regular expression (``re.search``).

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            pattern (Union[str, Pattern]): A compiled pattern, or a pattern
                string compiled with ``**kwargs`` (e.g. ``flags=re.I``).
            **kwargs: Passed to :func:`re.compile` when ``pattern`` is a string.

        Returns:
            Set[str]: The matching keys.
        """
        if isinstance(pattern, Pattern):
            pass
        elif isinstance(pattern, str):
            pattern = re_compile(pattern, **kwargs)
        else:
            raise JTypeError(pattern)

        io, fp_dict, _key_fp = self.f_get_fp(fp_dict)
        matches = set()
        for key in io.key_table:
            if pattern.search(key):
                matches.add(key)

        return matches

    def f_read_status(self, fp_dict:Dict[int,IO], key:str, ver:int) -> Tuple[str,int]:
        """Report a key's change status relative to a known version.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            key (str): The key to check.
            ver (int): The last version known to the caller, or ``None`` to
                just fetch the current version.

        Returns:
            Tuple[str, int]: ``(status, version)`` where status is
            ``''`` = unchanged (or current version when ``ver`` is ``None``),
            ``'!'`` = changed, ``'-'`` = deleted (version of the deletion),
            ``'x'`` = does not exist.
        """
        if not isinstance(key, str): # pragma: no cover
            key = str(key)

        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        key_table = io.key_table
        row = key_table.get(key, -1, fp=key_fp)
        if row < 0:
            for (_key, _f, _o, _r, _v, _ver, _cd, _md, _tl, _kf) in io.KEY_iter(key_fp, io.n_records, io.n_lines):
                if _key == key:
                    return ('-', _ver) # deleted

            return ('x', io._sync_id) # Not exist

        if row >= io.n_records: #  pragma: no cover
            key_table.pop(key, fp=key_fp)
            return ('x', io._sync_id) # Not exist

        _key, _f, _o, _r, _v, _ver, _cd, _md, _tl, _kf = io.read_key(key_fp, row)
        if ver is None:
            return ('', _ver) # get status and current version

        if ver == _ver:
            return ('', ver) # No change

        return ('!', _ver) # changed

    def f_get_fp(self, fp_dict:Optional[Dict[int,IO]]) -> Tuple[JIo,Dict[int,IO],IO]:
        """Ensure the KEY file is open for the current thread and return the
        working handles. If the KEY file was not open yet it is opened (or
        created) and the key table is reloaded when out of date.

        Args:
            fp_dict (Optional[Dict[int, IO]]): The thread's file-pointer
                table; ``None`` looks up the current thread's table.

        Returns:
            Tuple[JIo, Dict[int, IO], IO]: ``(io, fp_dict, key_fp)`` — the IO
            engine, the file-pointer table, and the open KEY file pointer.
        """
        if fp_dict is None:
            thd = self.th_table.get(get_ident(), None)
            fp_dict = thd['fp'] if thd is not None else {-1: None}

        io = self.io
        key_fp = fp_dict.get(-1, None)
        if key_fp is None:
            files_obj = self.files_obj
            try:
                io.update_days()
                is_latest = files_obj.KEY_size() == io.file_size
                key_fp = fp_dict[-1] = files_obj.KEY_open('rb+', buffering=KEY_FILE_BUF_SIZE)
                data_type = io._data_type
                io.read_header(key_fp)
                if not is_latest or not io.is_updated():
                    io.load_keys(key_fp, force=data_type == 0)
                    self._cache.clear()
                    self.fsize = io.file_size

            except FileNotFoundError:
                io, key_fp = self._init_KEY()
                fp_dict[-1] = key_fp

        return io, fp_dict, key_fp

    def f_get_val_fp(self, fp_dict:Dict[int,IO], \
            file_id:Optional[int]=None, \
            req_size:Optional[int]=None, \
            vfile_args:Optional[list]=None, \
            max_fp:int=32) -> Tuple[IO,int,int]:
        """Open (or reuse) the VAL data file identified by ``file_id`` for the
        current thread. When ``file_id`` is ``None``, pick a VAL file with at
        least ``req_size`` free bytes, creating a new one when all existing
        files are full. Excess VAL file pointers beyond ``max_fp`` are closed
        first (the KEY pointer is never closed).

        The handle is buffered (``VAL_FILE_BUF_SIZE``) in both read and write mode,
        so a ``write()`` never stops short of the bytes it was given, and a run of
        appends to consecutive offsets costs one syscall per buffer rather than one
        per record. Bytes therefore reach the operating system only when the handle
        is read from, seeked, flushed or closed. Anything that reaches the same VAL
        file through a *different* handle -- a second :meth:`JFilesBase.VAL_open`, an
        ``fsync``, another process -- must therefore go through this handle instead,
        or push it out first.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            file_id (Optional[int], optional): VAL file id to open, or ``None``
                to pick one with enough free space. Defaults to ``None``.
            req_size (Optional[int], optional): Bytes required when picking a
                file. Defaults to ``io.min_value_size``.
            vfile_args (Optional[list], optional): The caller's ``[val_fp, file_id,
                offset]`` allocation cursor (see :meth:`JDb.f_write`), mutated in
                place. A cursor whose file pointer is still open and whose next
                ``req_size`` still fits ``max_file_size`` is handed straight back,
                skipping the free-space search; otherwise a file is picked as
                usual and the cursor refilled. ``None`` always searches, which is
                the unbatched behaviour. Defaults to None.
            max_fp (int, optional): Maximum number of VAL file pointers kept
                open per thread. Defaults to ``32``.

        Returns:
            Tuple[IO, int, int]: ``(val_fp, file_id, offset)`` — the open VAL
            file pointer, its file id, and the file's current used size.
        """
        io = self.io
        if req_size is None:
            req_size = io.min_value_size

        max_file_size = io.max_file_size
        file_table = io.file_table
        if vfile_args:
            cur_fp, cur_id, cur_offset = vfile_args
            if cur_fp is not None and fp_dict.get(cur_id, MISSING) is cur_fp \
                    and cur_offset+req_size <= max_file_size \
                    and cur_offset >= file_table.get(cur_id, 0):
                vfile_args[2] = cur_offset+req_size
                return cur_fp, cur_id, cur_offset

        if file_id is None:
            num_files = len(file_table)
            step = max(1, num_files//4)
            file_id = max(0, num_files-1)
            while True:
                offset = file_table.get(file_id, 0)
                if offset+req_size <= max_file_size:
                    break

                file_id -= step
                if file_id < 0:
                    # new VAL file, start from 0
                    file_id = num_files
                    offset = 0
                    break
        else:
            offset = file_table.get(file_id, 0)

        val_fp = fp_dict.get(file_id, None)
        if val_fp is None:
            file_lock = self.file_lock
            files_obj = self.files_obj
            num_fp = len(fp_dict) - max_fp
            if num_fp > 0:
                min_value_size = io.min_value_size
                fp_list = sorted([(fp is None, file_table.get(_id, 0), _id, fp) for _id,fp in fp_dict.items() if _id >= 0], reverse=True)
                for is_closed, used, _id, fp in fp_list:
                    if not is_closed and num_fp <= 0 and used+min_value_size <= max_file_size:
                        break

                    if fp is not None:
                        io.max_vfiles = max(io.max_vfiles, _id+1)
                        file_table[_id] = max(file_table.get(_id, 0), fp.seek(0,2))
                        fp.close()

                    fp_dict.pop(_id, None)
                    num_fp -= 1

            file_size = files_obj.VAL_size(file_id)
            if file_size >= offset:
                file_table[file_id] = offset = file_size

            try:
                val_fp = fp_dict[file_id] = files_obj.VAL_open(file_id, 'wb+' if file_size < 0 else 'rb' if file_lock.mode != 'w' else 'rb+', buffering=VAL_FILE_BUF_SIZE)

            except FileNotFoundError: # pragma: no cover
                self._init_VAL(file_id)
                val_fp = fp_dict[file_id] = files_obj.VAL_open(file_id, 'rb' if file_lock.mode != 'w' else 'rb+', buffering=VAL_FILE_BUF_SIZE)

        if vfile_args:
            vfile_args[:] = [val_fp, file_id, offset+req_size]

        return val_fp, file_id, offset

    def f_key_iter(self, fp_dict:Dict[int,IO], slice_obj:Union[slice, dt_date, datetime, Condition], \
            with_hidden:bool=True, \
            with_expired:bool=True) -> Generator[Tuple[str,tuple], None, None]:
        """Iterate over keys and their stored metadata for a slice / date /
        Condition filter (resolved by :meth:`f_slice`).

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            slice_obj (Union[slice, dt_date, datetime, Condition]): The filter;
                see :meth:`JDbKey.item_iter` for the accepted slice forms.
            with_hidden (bool, optional): Yield records carrying
                :attr:`JKeyFlag.HIDDEN` too. Only the query APIs
                (:meth:`find`, :meth:`show`, :meth:`JDbKey.__call__`) hide them
                by default; pass ``False`` to skip them here as well.
                Defaults to ``True``.
            with_expired (bool, optional): Yield records whose TTL has run out.
                See :meth:`JDbKey.item_iter`. Defaults to ``True``.

        Yields:
            (str, tuple): ``key, (row_id, file_id, offset, row_size, val_size,
            version, cdays, mdays, ttl, kflags, modified_date, created_date)``.
            When a version
            (float) slice includes dead/history rows, their keys are yielded
            decorated as ``'|<key>|~~<ver>~\t\t'`` so they cannot collide with
            live keys.
        """
        io, fp_dict, key_fp = self.f_get_fp(fp_dict)
        n_records = io.n_records
        io_read_key = io.read_key
        io_now, io_days = io.live_now - HALF_MIN_DAYS, io.days
        HIDDEN_FLAG = KF_HIDDEN
        skip = (lambda _mdays, _ttl, _kflags: False) if with_hidden and with_expired else \
                (lambda _mdays, _ttl, _kflags: _ttl and (io_days > _mdays + _ttl if _ttl >= 1 else io_now > _mdays + _ttl)) if with_hidden else \
                (lambda _mdays, _ttl, _kflags: _kflags & HIDDEN_FLAG) if with_expired else \
                (lambda _mdays, _ttl, _kflags: _kflags & HIDDEN_FLAG or _ttl and (io_days > _mdays + _ttl if _ttl >= 1 else io_now > _mdays + _ttl))
        new_slice, max_ver, min_ver, max_date, min_date, key_rules, chk_date = self.f_slice(fp_dict, slice_obj)
        start, stop, step = new_slice.start, new_slice.stop, new_slice.step
        if key_rules:
            for _key,row_id in io.sorted_key_table_items(start_row=start, stop_row=stop, fp=key_fp):
                if not match_KEY_rules(_key, key_rules):
                    continue

                key_fp = fp_dict[-1]
                __key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                if not max_ver > ver >= min_ver or skip(mdays, ttl, kflags):
                    continue

                cdate = THE_1ST_DATE + timedelta(days=cdays)
                mdate = THE_1ST_DATE + timedelta(days=mdays)

                if chk_date and (min_date and mdate < min_date or max_date and mdate >= max_date) or \
                        not chk_date and (min_date and cdate < min_date or max_date and cdate >= max_date): # pragma: no cover
                    continue

                yield __key, (row_id, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

        else:
            for row_id in range(start, stop, step):
                key_fp = fp_dict[-1]
                _key, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags = io_read_key(key_fp, row_id)
                if not max_ver > ver >= min_ver or skip(mdays, ttl, kflags):
                    continue

                cdate = THE_1ST_DATE + timedelta(days=cdays)
                mdate = THE_1ST_DATE + timedelta(days=mdays)
                if chk_date and (min_date and mdate < min_date or max_date and mdate >= max_date) or \
                        not chk_date and (min_date and cdate < min_date or max_date and cdate >= max_date):
                    continue

                if row_id >= n_records:
                    _key = f'|{_key}|~~{ver}~\t\t'

                yield _key, (row_id, file_id, offset, row_size, val_size, ver, cdays, mdays, ttl, kflags, str(mdate), str(cdate))

    def f_items(self, fp_dict:Dict[int,IO], \
            with_value:bool=True, \
            reverse:bool=False, \
            with_hidden:bool=True, \
            with_expired:bool=False) -> Generator[Tuple[str,Any], None, None]:
        """Iterate over all active ``(key, value)`` pairs in row order, reading
        the KEY file in large blocks for speed.

        Note: cached values are yielded by reference (no deep copy); do not
        mutate them in place.

        Args:
            fp_dict (Dict[int, IO]): The thread's open file-pointer table.
            with_value (bool, optional): Decode each row's value; when
                ``False`` the value is ``None``. Defaults to ``True``.
            reverse (bool, optional): Iterate rows in reverse order.
                Defaults to ``False``.
            with_hidden (bool, optional): Yield records carrying
                :attr:`JKeyFlag.HIDDEN` too. Only the query APIs
                (:meth:`find`, :meth:`show`, :meth:`JDbKey.__call__`) hide them
                by default; pass ``False`` to skip them here as well.
                Defaults to ``True``.
            with_expired (bool, optional): Yield records whose TTL has run out.
                Defaults to ``False``: an expired record no longer answers
                :meth:`get`, so keeping it out of here is what makes
                ``dict(jdb.items())`` agree with reading the keys one by one.

        Yields:
            (str, Any): Each record's key and value (or ``None``).
        """
        n_records = self.io.n_records
        if n_records > 0:
            io, fp_dict, key_fp = self.f_get_fp(fp_dict)
            io_now, io_days = io.live_now - HALF_MIN_DAYS, io.days
            f_decode_value = self.f_decode_value
            HIDDEN_FLAG = KF_HIDDEN
            skip = (lambda _mdays, _ttl, _kflags: False) if with_hidden and with_expired else \
                (lambda _mdays, _ttl, _kflags: _ttl and (io_days > _mdays + _ttl if _ttl >= 1 else io_now > _mdays + _ttl)) if with_hidden else \
                (lambda _mdays, _ttl, _kflags: _kflags & HIDDEN_FLAG) if with_expired else \
                (lambda _mdays, _ttl, _kflags: _kflags & HIDDEN_FLAG or _ttl and (io_days > _mdays + _ttl if _ttl >= 1 else io_now > _mdays + _ttl))

            for (key, file_id, offset, row_size, val_size, _ver, _cdays, mdays, ttl, kflags) in io.KEY_iter(key_fp, 0, n_records, reverse=reverse):
                if not skip(mdays, ttl, kflags):
                    yield key, f_decode_value(fp_dict, key, file_id, offset, row_size, val_size, kflags, update_cache=False, copy=False) if with_value else None

    def _update_cache(self, key:str, val:Any, copy:bool=True, key_flags:int=0):
        """Store a value in the in-memory read cache with LRU eviction: when
        the cache is full the least-recently-used entry is evicted, and the
        stored key is moved to the most-recently-used position. Does nothing
        when ``cache_limit == 0``.

        Args:
            key (str): The record key.
            val (Any): The deserialized value to cache.
            copy (bool, optional): Store a deep copy instead of the object
                itself. Defaults to ``True``.
            key_flags (int, optional): The record's :class:`JKeyFlag` bits. When
                :attr:`JKeyFlag.NO_CACHE` is set the value is not stored and any
                stale entry for ``key`` is evicted, so turning the flag on for a
                record that is already cached takes effect immediately.
                Defaults to ``0``.
        """
        if key_flags & KF_NO_CACHE:
            self._cache.pop(key, None)
            return

        cache_limit = self._cache_limit
        if cache_limit != 0:
            _cache = self._cache
            if cache_limit < 0:
                # infinity cache
                pass
            else:
                _size = len(_cache)
                if _size > 0 and cache_limit <= _size and key not in _cache:
                    _cache.popitem(last=False)

            _cache[key] = deepcopy(val) if copy else val
            _cache.move_to_end(key, last=True)

    def _init_KEY(self) -> Tuple[JIo,IO]:
        """Create (or truncate) the KEY file, reset the IO state and cache,
        and write a fresh header. All existing records are discarded.

        Returns:
            Tuple[JIo, IO]: ``(io, key_fp)`` — the reset IO engine and the
            newly opened KEY file pointer (positioned at 0).
        """
        io = self.io
        key_fp = self.files_obj.KEY_open('wb+', buffering=KEY_FILE_BUF_SIZE)
        io.reset()
        self._cache.clear()
        self.fsize = io.write_header(key_fp)
        key_fp.seek(0)
        return io, key_fp

    def _init_VAL(self, file_id:int): # pragma: no cover
        """Create an empty VAL data file for the given file id.

        Args:
            file_id (int): The VAL file id to create.
        """
        val_fp = None
        try:
            val_fp = self.files_obj.VAL_open(file_id, 'wb', buffering=0)

        finally:
            if val_fp is not None:
                io = self.io
                file_table = io.file_table
                file_table[file_id] = max(file_table[file_id], val_fp.seek(0,2))
                io.max_vfiles = max(io.max_vfiles, file_id+1)
                val_fp.close()

    def _set_group(self, name:str, group_jdb:JDbReader) -> JDbReader:
        """Attach ``group_jdb`` as this database's group ``name``.

        A group's storage falls into one of four relationships, and the whole
        point of this method is to pick the right one:

        ``owned``
            The storage belongs to this database: it was created by
            :meth:`JFilesBase.add_group`            
        ``shared``
            The very same :class:`JFilesBase` object is used, with no copy, so
            both databases read and write one store.
        ``linked``
            A remote view of storage that some server owns or shares.
        ``cloned``
            The server creates its own storage of the same kind and the records
            are copied into it; the assigned database keeps its own storage and
            is *not* modified.

        Which one applies:

        ==================================== ================ ================ ================ ================
        Action                               Local(JNetFiles) Remote(JMemFiles) Remote(JDiskFiles) Remote(JNetFiles)
        ==================================== ================ ================ ================ ================
        ``Local.add_group('g')``             linked JNetFiles owned JMemFiles  owned JDiskFiles linked JNetFiles
        ``Local['g'] = JDb(JMemFiles())``    cloned JNetFiles owned JMemFiles  owned JMemFiles  linked JNetFiles
        ``Local['g'] = JDb(JDiskFiles())``   cloned JNetFiles owned JDiskFiles owned JDiskFiles linked JNetFiles
        ``Remote.add_group('g')``            linked JNetFiles owned JMemFiles  owned JDiskFiles linked JNetFiles
        ``Remote['g'] = JDb(JMemFiles())``   linked JNetFiles shared JMemFiles shared JMemFiles cloned JNetFiles
        ``Remote['g'] = JDb(JDiskFiles())``  linked JNetFiles shared JDiskFiles shared JDiskFiles cloned JNetFiles
        ==================================== ================ ================ ================ ================

        In standalone mode assignment always *shares*: ``add_group`` gives an
        owned store, and assigning a database reuses its storage object as-is.

        Note that assignment never mutates ``group_jdb``. A network parent
        clones the records to the server and keeps its own client for the group;
        the caller's object still points at the storage it always did, so
        assigning one database to two parents yields two independent groups.

        Args:
            name (str): The group name (a key of this database).
            group_jdb (JDbReader): The database being attached as that group.
        """
        jio = self.io
        files_obj = self.files_obj
        group_files = group_jdb.files_obj

        if files_obj.is_group(group_files, name):
            # already this database's own group storage: nothing to attach
            jio.groups[name] = group_jdb
            return group_jdb

        if not isinstance(files_obj, JNetFiles):
            # standalone: share the storage object itself, no copy
            try:
                files_obj.link_group(name, group_files)
            except (NotImplementedError, TypeError, KeyError): # pragma: no cover
                pass

            jio.groups[name] = group_jdb
            return group_jdb

        # Network parent.
        group_KEY = group_files.get_KEY()
        jio.groups[name] = remote_jdb = self.create_jdb(files_obj.add_group(name, kind='mem' if group_KEY.startswith('<MEM') else 'disk', KEY=group_KEY), ref=group_jdb)
        return remote_jdb

    def _decode_row(self, file_id:int, offset:int, key:str, val_size:int=0) -> Any:
        """
        Decode a value that was packed inline into the KEY row's metadata
        fields (``row_size == 0``) instead of the VAL file — the reverse of
        :meth:`_encode_row`. See that method's table for the type-id layout.

        Args:
            file_id (int): Inline type id (``0x00`` = empties/None,
                ``0x01`` = bool, ``0x02``/``0x03`` = int, ``0x04`` = float,
                ``0x08``/``0x09`` = serialized bytes <= 8, high-bit ids =
                serialized bytes <= 15, ``0x10`` = group JDb, ``0x18`` = date,
                ``0x19`` = datetime).
            offset (int): The packed payload (interpreted per ``file_id``).
            key (str): The record key (used to resolve group databases).
            val_size (int, optional): Serialized byte length for the
                bytes-payload type ids. Defaults to ``0``.

        Returns:
            Any: The decoded Python object.

        Raises:
            ValueError: If ``file_id`` is not a known inline type id.
        """
        if offset < 0: # pragma: no cover
            # BUG fixed: offset must be uint64
            offset, = _UInt64_unpack(_Int64_pack(offset))

        if file_id == 0: # None type
            if offset == 0:     return None
            if offset == 0x01:  return []
            if offset == 0x02:  return {}
            if offset == 0x04:  return set()
            if offset == 0x08:  return tuple()
            if offset == 0x10:  return ''
            if offset == 0x20:  return b''
            if offset == 0x40:  return bytearray() # pragma: no cover
            if offset == 0x100: return False # pragma: no cover
            if offset == 0x200: return 0 # pragma: no cover
            if offset == 0x400: return 0. # pragma: no cover

        if file_id == 0x01: # bool type
            return offset > 0

        if file_id == 0x02: # int type
            val, = _Int64_unpack(_UInt64_pack(offset))
            return val

        if file_id == 0x03: # uint type
            return offset

        if file_id == 0x04: # float type
            val, = _Float64_unpack(_UInt64_pack(offset))
            return val

        if 0x09 >= file_id >= 0x08: # ANY type(8 bytes)
            _bytes = _UInt64_pack(offset)
            if val_size > 0:
                return self.io.loads_with_unzip(_bytes[:val_size], zip_type=-1)

            return self.io.loads_with_unzip(_bytes, zip_type=0)

        if file_id & 0x01_000000_00000000: #ANY type(15 bytes)
            _bytes = _UInt64_x2_pack(offset, file_id)
            if val_size > 0:
                return self.io.loads_with_unzip(_bytes[:val_size], zip_type=-1)

            return self.io.loads_with_unzip(_bytes[:-1], zip_type=0)

        if file_id == 0x10: # pragma: no cover
            # NEVER: filter by f_decode_value
            io = self.io
            return io.groups.get(key, None)

        if file_id == 0x18: # dt.date
            return dt_date.fromordinal(offset)

        if file_id == 0x19: # dt.datetime
            val, = _Float64_unpack(_UInt64_pack(offset))
            return datetime.fromtimestamp(val)

        raise ValueError

    def _encode_row(self, key:str, val:Any) -> Tuple[int,Union[int,bytes],int]:
        """
        Choose how to store a value: pack it inline into the KEY row's 8-byte
        metadata fields when possible (see the type-id table below), or
        serialize (and optionally compress) it for the VAL file.
        +---------------------------+----------------------------------+
        | type_id = file_id (uint64)| type_val = offset (uint64)       |
        +===========================+==================================+
        | 0x0000                    | None                             |  [0x00]
        +===========================+==================================+
        | 0x0001                    | bool                             |  [0x01]
        +===========================+==================================+
        |                           | int  (sign+63bit)                |  [0x02] -2**63 <= i <= 2**63-1
        | 0x0002 ~ 0x0003  (1)      +----------------------------------+
        |                           | uint (64bit)                     |  [0x03] 2**64-1
        +===========================+==================================+
        |                           | float                            |  [0x04] -1.7976931348623157e+308 <= f <= 1.7976931348623157e+308
        | 0x0004 ~ 0x0007  (2)      +----------------------------------+
        |                           | RESERVED                         |  [0x05 ~ 0x07]
        +===========================+==================================+
        |                           | bytes J,M,P,S for VAL (n<=8)     |  [0x08, 0x09]
        | 0x0008 ~ 0x000f  (3)      +----------------------------------+
        |                           | object RESERVED                  |  [0x0a ~ 0x0f]
        +===========================+==================================+
        |                           | object JDb                       |  [0x10]
        |                           +----------------------------------+
        |                           | object RESERVED                  |  [0x11 ~ 0x17]
        | 0x0010 ~ 0x001f  (4)      +----------------------------------+
        |                           | object date                      |  [0x18]
        |                           +----------------------------------+
        |                           | object datetime                  |  [0x19]
        |                           +----------------------------------+
        |                           | object RESERVED                  |  [0x1a ~ 0x1f]
        +===========================+==================================+
        | 0x01000000_00000000       |                                  |
        | 0x01ffffff_ffffffff (56)  | bytes J,M,P,S for VAL (n<=15)    |
        +---------------------------+----------------------------------+
    
        Args:
            key (str): The record key (used to register group databases).
            val (Any): The value to encode.

        Returns:
            Tuple[int, Union[int, bytes], int]: ``(type_id, payload, n_bytes)``.
            For inline values: the type id, the packed integer payload, and
            the serialized length (``0`` for primitives). For VAL-file values:
            ``-1``, the serialized (possibly compressed) ``bytes``, and the
            uncompressed length.
        """
        is_jdb = isinstance(val, JDbReader)
        if not is_jdb and not val:
            if val is None:         return (0, 0, 0)

            _type = type(val)
            if _type is list:       return (0, 0x01, 0)
            if _type is dict:       return (0, 0x02, 0)
            if _type is set:        return (0, 0x04, 0)
            if _type is tuple:      return (0, 0x08, 0)
            if _type is str:        return (0, 0x10, 0)
            if _type is bytes:      return (0, 0x20, 0)
            if _type is bytearray:  return (0, 0x40, 0)
            # if _type is bool:     return (0, 0x100, 0)
            # if _type is int:      return (0, 0x200, 0)
            # if _type is float:    return (0, 0x400, 0)
        else:
            # 0x10 ~ 0x1f
            if is_jdb:
                io = self.io
                grp_files_obj = val.files_obj
                if isinstance(grp_files_obj, JMemFiles) or self.files_obj.is_group(grp_files_obj, key):
                    return (0x10, 0, 0)

                _bytes = io.dumps_with_zip(grp_files_obj.get_KEY(), zip_type=0)
                n_bytes = len(_bytes)
                zip_type = io._zip_type
                return (-1, _bytes if zip_type == 0 else io.zip(_bytes, zip_type=zip_type), n_bytes)

            _type = type(val)

        if _type is bool:
            return (0x01, 1 if val else 0, 0)

        # 0x02 ~ 0x03
        if _type is int:
            if val < 0:
                type_val, = _UInt64_unpack(_Int64_pack(val))
                return (0x02, type_val, 0)

            return (0x03, val, 0)

        # 0x04 ~ 0x07
        if _type is float:
            type_val, = _UInt64_unpack(_Float64_pack(val))
            return (0x04, type_val, 0)

        # 0x18, 0x19
        if _type is dt_date:
            return (0x18, val.toordinal(), 0)

        if _type is datetime:
            type_val, = _UInt64_unpack(_Float64_pack(val.timestamp()))
            return (0x19, type_val, 0)

        io = self.io
        _bytes = io.dumps_with_zip(val, zip_type=0)
        n_bytes = len(_bytes)

        # 0x08 ~ 0x0f
        if io.row_bytes >= 0 and n_bytes <= 15:
            if n_bytes <= 8:
                _bytes = io.pad(_bytes, max_size=8, no_zip=True)
                type_val, = _UInt64_unpack(_bytes)
                return (0x08, type_val, n_bytes)

            _bytes = io.pad(_bytes, max_size=15, no_zip=True) + b'\x01'
            type_val, type_id = _UInt64_x2_unpack(_bytes)
            return (type_id, type_val, n_bytes)

        zip_type = io._zip_type
        return (-1, _bytes if zip_type == 0 else io.zip(_bytes, zip_type=zip_type), n_bytes)

#
