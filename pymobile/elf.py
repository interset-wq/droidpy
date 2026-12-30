"""Minimal ELF64 little-endian inspector used by ``pymobile wheel verify``.

Only the fields needed to validate Android Python wheels are parsed: machine
type, load-segment alignment (16 KB page support), dynamic dependencies and
exported ``PyInit_*`` symbols.  No third-party tools are required.
"""

from __future__ import annotations

import struct
from dataclasses import dataclass, field

ELF_MACHINE = {
    "x86_64": 62,
    "arm64-v8a": 183,
}
MACHINE_NAMES = {value: key for key, value in ELF_MACHINE.items()}
ET_DYN = 3
PT_LOAD = 1
PT_DYNAMIC = 2
DT_NULL = 0
DT_NEEDED = 1
DT_STRTAB = 5
DT_STRSZ = 10
SHT_DYNSYM = 11
SHN_UNDEF = 0
STB_GLOBAL = 1
STB_WEAK = 2


class ElfError(ValueError):
    """Raised when the data is not a supported ELF64 little-endian file."""


@dataclass
class ElfInfo:
    machine: int
    e_type: int
    load_aligns: list[int] = field(default_factory=list)
    needed: list[str] = field(default_factory=list)
    pyinit_symbols: list[str] = field(default_factory=list)
    has_dynamic: bool = False

    @property
    def align_16kb(self) -> bool:
        return bool(self.load_aligns) and all(align >= 0x4000 for align in self.load_aligns)

    @property
    def machine_name(self) -> str:
        return MACHINE_NAMES.get(self.machine, f"machine-{self.machine}")


def _cstring(blob: bytes, offset: int) -> str:
    if offset < 0 or offset >= len(blob):
        raise ElfError("string table offset out of range")
    end = blob.find(b"\x00", offset)
    if end < 0:
        end = len(blob)
    return blob[offset:end].decode("utf-8", errors="replace")


def inspect_elf(data: bytes) -> ElfInfo:
    if len(data) < 64 or data[:4] != b"\x7fELF":
        raise ElfError("not an ELF file")
    if data[4] != 2:
        raise ElfError("only 64-bit ELF files are supported")
    if data[5] != 1:
        raise ElfError("only little-endian ELF files are supported")
    e_type = struct.unpack_from("<H", data, 16)[0]
    e_machine = struct.unpack_from("<H", data, 18)[0]
    e_phoff = struct.unpack_from("<Q", data, 32)[0]
    e_shoff = struct.unpack_from("<Q", data, 40)[0]
    e_phentsize = struct.unpack_from("<H", data, 54)[0]
    e_phnum = struct.unpack_from("<H", data, 56)[0]
    e_shentsize = struct.unpack_from("<H", data, 58)[0]
    e_shnum = struct.unpack_from("<H", data, 60)[0]

    info = ElfInfo(machine=e_machine, e_type=e_type)
    loads: list[tuple[int, int, int, int]] = []  # offset, vaddr, filesz, align
    dynamic: tuple[int, int] | None = None
    for index in range(e_phnum):
        base = e_phoff + index * e_phentsize
        if base + 56 > len(data):
            raise ElfError("program header table is truncated")
        p_type, _flags, p_offset, p_vaddr, _paddr, p_filesz, _mem, p_align = struct.unpack_from(
            "<IIQQQQQQ", data, base
        )
        if p_type == PT_LOAD:
            info.load_aligns.append(p_align)
            loads.append((p_offset, p_vaddr, p_filesz, p_align))
        elif p_type == PT_DYNAMIC:
            dynamic = (p_offset, p_filesz)
    info.has_dynamic = dynamic is not None

    def vaddr_to_offset(vaddr: int) -> int | None:
        for offset, base_vaddr, filesz, _align in loads:
            if base_vaddr <= vaddr < base_vaddr + filesz:
                return offset + (vaddr - base_vaddr)
        return None

    if dynamic is not None:
        dyn_offset, dyn_size = dynamic
        needed_offsets: list[int] = []
        strtab_vaddr: int | None = None
        strsz: int | None = None
        for pos in range(dyn_offset, dyn_offset + dyn_size, 16):
            if pos + 16 > len(data):
                break
            tag, value = struct.unpack_from("<qQ", data, pos)
            if tag == DT_NULL:
                break
            if tag == DT_NEEDED:
                needed_offsets.append(value)
            elif tag == DT_STRTAB:
                strtab_vaddr = value
            elif tag == DT_STRSZ:
                strsz = value
        if strtab_vaddr is not None:
            strtab_offset = vaddr_to_offset(strtab_vaddr)
            if strtab_offset is not None:
                strtab = data[strtab_offset : strtab_offset + (strsz or 1 << 20)]
                info.needed = [_cstring(strtab, offset) for offset in needed_offsets]

    if e_shoff and e_shnum:
        sections: list[tuple[int, int, int, int, int, int]] = []
        for index in range(e_shnum):
            base = e_shoff + index * e_shentsize
            if base + 64 > len(data):
                raise ElfError("section header table is truncated")
            (
                _sh_name,
                sh_type,
                _sh_flags,
                _sh_addr,
                sh_offset,
                sh_size,
                sh_link,
                _sh_info,
                _sh_addralign,
                sh_entsize,
            ) = struct.unpack_from("<IIQQQQIIQQ", data, base)
            sections.append((sh_type, sh_offset, sh_size, sh_link, sh_entsize, index))
        for sh_type, sh_offset, sh_size, sh_link, sh_entsize, _index in sections:
            if sh_type != SHT_DYNSYM or not sh_entsize:
                continue
            if sh_link >= len(sections):
                continue
            _t, str_offset, str_size, _l, _e, _i = sections[sh_link]
            strtab = data[str_offset : str_offset + str_size]
            count = sh_size // sh_entsize
            for symbol_index in range(count):
                pos = sh_offset + symbol_index * sh_entsize
                if pos + 24 > len(data):
                    break
                st_name, st_info, _other, st_shndx, _value, _size = struct.unpack_from(
                    "<IBBHQQ", data, pos
                )
                name = _cstring(strtab, st_name)
                binding = st_info >> 4
                if (
                    name.startswith("PyInit_")
                    and st_shndx != SHN_UNDEF
                    and binding in (STB_GLOBAL, STB_WEAK)
                    and name not in info.pyinit_symbols
                ):
                    info.pyinit_symbols.append(name)
    return info
